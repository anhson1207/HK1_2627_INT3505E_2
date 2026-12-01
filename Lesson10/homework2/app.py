
import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import bcrypt
from flask import Flask, jsonify, request
from flask_jwt_extended import (
    JWTManager, create_access_token, create_refresh_token, decode_token,
    get_jwt, get_jwt_identity, jwt_required,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman

BASE = Path(__file__).resolve().parent
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def error(code, message, status):
    return jsonify(error=code, message=message), status


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY", ""),
        JWT_SECRET_KEY=os.environ.get("JWT_SECRET_KEY", ""),
        JWT_ALGORITHM="HS256",
        JWT_ACCESS_TOKEN_EXPIRES=900,
        JWT_REFRESH_TOKEN_EXPIRES=2592000,
        JWT_ENCODE_ISSUER=os.environ.get("JWT_ISSUER", "soa-social-api"),
        JWT_DECODE_ISSUER=os.environ.get("JWT_ISSUER", "soa-social-api"),
        JWT_ENCODE_AUDIENCE=os.environ.get("JWT_AUDIENCE", "soa-social-client"),
        JWT_DECODE_AUDIENCE=os.environ.get("JWT_AUDIENCE", "soa-social-client"),
        DATABASE_PATH=os.environ.get("DATABASE_PATH", "data/social.db"),
        FORCE_HTTPS=os.environ.get("FORCE_HTTPS", "true").lower() == "true",
        RATELIMIT_STORAGE_URI=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
        DEMO_USER_EMAIL=os.environ.get("DEMO_USER_EMAIL", ""),
        DEMO_USER_PASSWORD=os.environ.get("DEMO_USER_PASSWORD", ""),
        DEMO_SECOND_EMAIL=os.environ.get("DEMO_SECOND_EMAIL", ""),
        DEMO_SECOND_PASSWORD=os.environ.get("DEMO_SECOND_PASSWORD", ""),
        TESTING=False,
    )
    if test_config:
        app.config.update(test_config)
    if len(app.config["JWT_SECRET_KEY"]) < 32 or len(app.config["SECRET_KEY"]) < 32:
        raise RuntimeError("Configure FLASK_SECRET_KEY and JWT_SECRET_KEY (>=32 chars) via environment")

    path = Path(app.config["DATABASE_PATH"])
    if not path.is_absolute():
        path = BASE / path
    path.parent.mkdir(parents=True, exist_ok=True)

    def connect():
        conn = sqlite3.connect(path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    with closing(connect()) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              email TEXT UNIQUE NOT NULL,
              pwd_hash TEXT NOT NULL,
              scopes TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS posts (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              author_id INTEGER NOT NULL REFERENCES users(id),
              content TEXT NOT NULL,
              visibility TEXT NOT NULL CHECK (visibility IN ('public', 'private')),
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS token_sessions (
              sid TEXT PRIMARY KEY,
              user_id INTEGER NOT NULL REFERENCES users(id),
              revoked INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS refresh_tokens (
              jti TEXT PRIMARY KEY,
              sid TEXT NOT NULL REFERENCES token_sessions(sid),
              used INTEGER NOT NULL DEFAULT 0
            );
        """)
        # Local-only seeded accounts; password hashes, not plaintext, are stored in DB.
        for key, pwkey, scopes in (
            ("DEMO_USER_EMAIL", "DEMO_USER_PASSWORD", "posts:read,posts:write"),
            ("DEMO_SECOND_EMAIL", "DEMO_SECOND_PASSWORD", "posts:read"),
        ):
            email = app.config[key].strip().lower()
            password = app.config[pwkey]
            if email and password:
                if not EMAIL_RE.fullmatch(email) or len(password) < 8:
                    raise RuntimeError(f"Invalid demo identity config for {key}")
                db.execute(
                    "INSERT OR IGNORE INTO users(email,pwd_hash,scopes) VALUES(?,?,?)",
                    (email, bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode(), scopes),
                )
        db.commit()

    Talisman(
        app,
        force_https=app.config["FORCE_HTTPS"],
        strict_transport_security=app.config["FORCE_HTTPS"],
        content_security_policy={"default-src": "'none'"},
        frame_options="DENY",
    )
    jwt = JWTManager(app)
    limiter = Limiter(
        key_func=get_remote_address,
        app=app,
        storage_uri=app.config["RATELIMIT_STORAGE_URI"],
        headers_enabled=True,
        default_limits=[],
    )

    @app.after_request
    def no_sensitive_cache(response):
        if request.path.startswith(("/auth/", "/posts", "/v1/auth/", "/v1/posts")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(429)
    def rate_limited(_exc):
        return error("rate_limited", "Too many requests.", 429)

    @app.errorhandler(415)
    def media_type_error(_exc):
        return error("invalid_request", "Content-Type must be application/json.", 400)

    @app.errorhandler(404)
    def not_found(_exc):
        return error("not_found", "Endpoint not found.", 404)

    @app.errorhandler(405)
    def method_not_allowed(_exc):
        return error("method_not_allowed", "Method not allowed.", 405)

    # JWT-specific errors never echo token content.
    @jwt.unauthorized_loader
    def missing_token(_reason):
        return error("unauthorized", "Authentication required.", 401)

    @jwt.invalid_token_loader
    def invalid_token(_reason):
        return error("unauthorized", "Authentication required.", 401)

    @jwt.expired_token_loader
    def expired_token(_header, _payload):
        return error("unauthorized", "Authentication required.", 401)

    @jwt.revoked_token_loader
    def revoked_token(_header, _payload):
        return error("unauthorized", "Authentication required.", 401)

    @jwt.needs_fresh_token_loader
    def needs_fresh(_header, _payload):
        return error("unauthorized", "Authentication required.", 401)

    @jwt.token_in_blocklist_loader
    def check_revoked(_header, payload):
        sid = payload.get("sid")
        with closing(connect()) as db:
            session = db.execute("SELECT revoked FROM token_sessions WHERE sid=?", (sid,)).fetchone()
            if session is None or session["revoked"]:
                return True
            if payload.get("type") == "refresh":
                item = db.execute("SELECT used FROM refresh_tokens WHERE jti=? AND sid=?",
                                  (payload.get("jti"), sid)).fetchone()
                return item is None or bool(item["used"])
        return False

    def load_scopes(user_id):
        with closing(connect()) as db:
            u = db.execute("SELECT scopes FROM users WHERE id=?", (int(user_id),)).fetchone()
        return u["scopes"].split(",") if u else []

    def issue_pair(user_id, sid):
        scopes = load_scopes(user_id)
        access = create_access_token(identity=str(user_id), additional_claims={"sid": sid, "scopes": scopes})
        refresh = create_refresh_token(identity=str(user_id), additional_claims={"sid": sid})
        return {
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_in": 900,
        }

    def require_scope(scope):
        if scope not in get_jwt().get("scopes", []):
            return error("insufficient_scope", "Permission denied.", 403)
        return None

    def json_object(allowed, required):
        body = request.get_json(silent=True)
        if not request.is_json or not isinstance(body, dict):
            return None
        if not set(required).issubset(body) or set(body) - set(allowed):
            return None
        return body

    def validated_post(body, is_create):
        if body is None or (not body and not is_create):
            return None
        if "content" in body:
            if not isinstance(body["content"], str) or not 1 <= len(body["content"].strip()) <= 1000:
                return None
        elif is_create:
            return None
        if "visibility" in body and body["visibility"] not in ("public", "private"):
            return None
        return body

    def post_response(row):
        # DTO: only the fields specified by the Lesson6 Post schema.
        return {
            "id": row["id"],
            "author_id": str(row["author_id"]),  # Lesson6 Post schema requires string.
            "content": row["content"],
            "visibility": row["visibility"],
            "created_at": row["created_at"],
        }

    def get_post_record(post_id):
        with closing(connect()) as db:
            return db.execute("SELECT * FROM posts WHERE id=?", (post_id,)).fetchone()

    @app.get("/healthz")
    def healthz():
        return jsonify(status="ok"), 200

    @app.post("/v1/auth/login")
    @app.post("/auth/login")
    @limiter.limit("5/minute", key_func=get_remote_address)
    def login():
        body = json_object({"email", "password"}, {"email", "password"})
        if (body is None or not isinstance(body["email"], str)
            or not EMAIL_RE.fullmatch(body["email"]) or len(body["email"]) > 254
            or not isinstance(body["password"], str) or not body["password"]):
            return error("invalid_request", "Invalid request body.", 400)
        with closing(connect()) as db:
            user = db.execute("SELECT * FROM users WHERE email=?", (body["email"].lower(),)).fetchone()
        # Hash comparison for the known user. Generic error for both invalid email/password.
        if not user or not bcrypt.checkpw(body["password"].encode(), user["pwd_hash"].encode()):
            return error("invalid_credentials", "Invalid credentials.", 401)
        sid = secrets.token_urlsafe(24)
        pair = issue_pair(user["id"], sid)
        with closing(connect()) as db:
            db.execute("INSERT INTO token_sessions(sid,user_id) VALUES(?,?)", (sid, user["id"]))
            db.execute("INSERT INTO refresh_tokens(jti,sid) VALUES(?,?)",
                       (decode_token(pair["refresh_token"])["jti"], sid))
            db.commit()
        return jsonify(pair), 200

    @app.post("/v1/auth/refresh")
    @app.post("/auth/refresh")
    @limiter.limit("30/hour", key_func=get_remote_address)
    @jwt_required(refresh=True, skip_revocation_check=True)
    def refresh():
        claims = get_jwt()
        sid, old_jti = claims.get("sid"), claims.get("jti")
        with closing(connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            session = db.execute("SELECT user_id,revoked FROM token_sessions WHERE sid=?", (sid,)).fetchone()
            if not session or session["revoked"]:
                db.rollback()
                return error("invalid_refresh_token", "Authentication required.", 401)
            previous = db.execute("SELECT used FROM refresh_tokens WHERE jti=? AND sid=?", (old_jti,sid)).fetchone()
            if previous is None or previous["used"]:
                # A reused/unknown token revokes its entire session (including access tokens).
                db.execute("UPDATE token_sessions SET revoked=1 WHERE sid=?", (sid,))
                db.commit()
                return error("invalid_refresh_token", "Authentication required.", 401)
            db.execute("UPDATE refresh_tokens SET used=1 WHERE jti=?", (old_jti,))
            pair = issue_pair(session["user_id"], sid)
            db.execute("INSERT INTO refresh_tokens(jti,sid) VALUES(?,?)",
                       (decode_token(pair["refresh_token"])["jti"], sid))
            db.commit()
        return jsonify(pair), 200

    @app.get("/v1/posts/<int:post_id>")
    @app.get("/posts/<int:post_id>")
    @jwt_required()
    def get_post(post_id):
        if post_id < 1:
            return error("invalid_post_id", "Invalid post ID.", 400)
        denied = require_scope("posts:read")
        if denied:
            return denied
        post = get_post_record(post_id)
        if post is None:
            return error("post_not_found", "Post not found.", 404)
        if post["visibility"] == "private" and str(post["author_id"]) != get_jwt_identity():
            return error("forbidden", "Permission denied.", 403)
        return jsonify(post_response(post)), 200

    # Added for Buoi 10: CRUD extension of the Lesson6 post resource.
    @app.post("/v1/posts")
    @app.post("/posts")
    @jwt_required()
    @limiter.limit("10/minute", key_func=lambda: f"user:{get_jwt_identity()}")
    def create_post():
        denied = require_scope("posts:write")
        if denied:
            return denied
        body = validated_post(json_object({"content", "visibility"}, {"content"}), True)
        if body is None:
            return error("invalid_request", "Invalid post body.", 400)
        author_id = int(get_jwt_identity())
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        with closing(connect()) as db:
            cur = db.execute(
                "INSERT INTO posts(author_id,content,visibility,created_at) VALUES(?,?,?,?)",
                (author_id, body["content"].strip(), body.get("visibility", "public"), now),
            )
            db.commit()
            post_id = cur.lastrowid
        return jsonify(post_response(get_post_record(post_id))), 201

    @app.patch("/v1/posts/<int:post_id>")
    @app.patch("/posts/<int:post_id>")
    @jwt_required()
    def patch_post(post_id):
        denied = require_scope("posts:write")
        if denied:
            return denied
        body = validated_post(json_object({"content", "visibility"}, set()), False)
        if body is None:
            return error("invalid_request", "Invalid post body.", 400)
        post = get_post_record(post_id)
        if post is None:
            return error("post_not_found", "Post not found.", 404)
        if str(post["author_id"]) != get_jwt_identity():
            return error("forbidden", "Permission denied.", 403)
        content = body.get("content", post["content"])
        db_visibility = body.get("visibility", post["visibility"])
        with closing(connect()) as db:
            db.execute("UPDATE posts SET content=?,visibility=? WHERE id=? AND author_id=?",
                       (content.strip(), db_visibility, post_id, int(get_jwt_identity())))
            db.commit()
        return jsonify(post_response(get_post_record(post_id))), 200

    @app.delete("/v1/posts/<int:post_id>")
    @app.delete("/posts/<int:post_id>")
    @jwt_required()
    def delete_post(post_id):
        denied = require_scope("posts:write")
        if denied:
            return denied
        post = get_post_record(post_id)
        if post is None:
            return error("post_not_found", "Post not found.", 404)
        if str(post["author_id"]) != get_jwt_identity():
            return error("forbidden", "Permission denied.", 403)
        with closing(connect()) as db:
            db.execute("DELETE FROM posts WHERE id=? AND author_id=?", (post_id, int(get_jwt_identity())))
            db.commit()
        return "", 204

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5001, debug=False)

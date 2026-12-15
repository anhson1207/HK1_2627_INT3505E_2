import hashlib
import hmac
import os
import re
import sqlite3
import time
from pathlib import Path
from flask import Flask, g, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.getenv('STOCK_DATABASE', str(Path(__file__).with_name('stock.db'))),
        API_KEYS={'store-a': os.getenv('STOCK_API_KEY'), 'store-b': os.getenv('STOCK_API_KEY_B')},
        ADMIN_KEY=os.getenv('STOCK_ADMIN_KEY'),
        RATE_LIMIT=os.getenv('STOCK_RATE_LIMIT', '60/minute'),
        RATELIMIT_STORAGE_URI=os.getenv('STOCK_RATE_STORAGE', 'memory://'),
        MAX_CONTENT_LENGTH=16 * 1024,
    )
    if config:
        app.config.update(config)
    keys = app.config['API_KEYS']
    admin_key = app.config['ADMIN_KEY']
    active = {name: key for name, key in keys.items() if key}
    if not active or not admin_key or any(len(k) < 16 for k in [*active.values(), admin_key]):
        raise RuntimeError('Set STOCK_API_KEY and STOCK_ADMIN_KEY (at least 16 characters).')
    if len(set([*active.values(), admin_key])) != len(active) + 1:
        raise RuntimeError('API keys and admin key must be different.')
    key_hashes = {name: hashlib.sha256(k.encode()).digest() for name, k in active.items()}
    admin_hash = hashlib.sha256(admin_key.encode()).digest()

    def db():
        if 'db' not in g:
            g.db = sqlite3.connect(app.config['DATABASE'], timeout=5)
            g.db.row_factory = sqlite3.Row
        return g.db

    with app.app_context():
        db().executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY, tenant TEXT NOT NULL,
                sku TEXT NOT NULL, name TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity >= 0),
                UNIQUE(tenant, sku));
            CREATE TABLE IF NOT EXISTS api_events (
                id INTEGER PRIMARY KEY, customer_id TEXT NOT NULL,
                endpoint TEXT NOT NULL, method TEXT NOT NULL,
                status INTEGER NOT NULL, latency_ms REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
            CREATE INDEX IF NOT EXISTS event_time ON api_events(created_at);
        ''')
        db().commit()
        g.pop('db').close()

    @app.teardown_appcontext
    def close_db(_error):
        connection = g.pop('db', None)
        if connection is not None:
            connection.close()

    def error(code, message, status):
        return jsonify(error={'code': code, 'message': message}), status

    @app.before_request
    def authenticate():
        g.started = time.perf_counter()
        g.customer = None
        if request.path == '/healthz':
            return None
        raw = request.headers.get('X-API-Key', '')
        digest = hashlib.sha256(raw.encode()).digest()
        if request.path == '/api/v1/admin/metrics':
            if hmac.compare_digest(digest, admin_hash):
                g.customer = 'admin'
                return None
            return error('unauthorized', 'Valid admin API key required.', 401)
        for customer, stored in key_hashes.items():
            if hmac.compare_digest(digest, stored):
                g.customer = customer
                return None
        return error('unauthorized', 'Valid X-API-Key required.', 401)

    # Auth is registered first: only verified identities become rate-limit keys.
    limiter = Limiter(key_func=lambda: g.get('customer') or get_remote_address(),
                      app=app, default_limits=[app.config['RATE_LIMIT']],
                      headers_enabled=True, storage_uri=app.config['RATELIMIT_STORAGE_URI'])

    @app.errorhandler(429)
    def too_many(_):
        return error('rate_limited', 'Too many requests. Respect Retry-After.', 429)

    @app.errorhandler(413)
    def too_large(_):
        return error('payload_too_large', 'Body exceeds 16 KiB.', 413)

    @app.after_request
    def analytics(response):
        if request.path not in ('/healthz', '/api/v1/admin/metrics'):
            elapsed = (time.perf_counter() - g.started) * 1000
            try:
                connection = db()
                connection.execute('''INSERT INTO api_events
                    (customer_id, endpoint, method, status, latency_ms)
                    VALUES (?, ?, ?, ?, ?)''',
                    (g.get('customer') or 'anon', request.url_rule.rule if request.url_rule else 'unknown',
                     request.method, response.status_code, elapsed))
                connection.commit()
            except sqlite3.Error:
                db().rollback()
                app.logger.exception('Analytics write failed')
        response.headers['Cache-Control'] = 'no-store'
        return response

    def serialize(row):
        return {k: row[k] for k in ('id', 'sku', 'name', 'quantity')}

    @app.get('/healthz')
    @limiter.exempt
    def health():
        return jsonify(status='ok')

    @app.get('/api/v1/products')
    def list_products():
        try:
            limit = int(request.args.get('limit', '50'))
            after = int(request.args.get('after', '0'))
        except ValueError:
            return error('invalid_query', 'limit and after must be integers.', 400)
        if not 1 <= limit <= 100 or not 0 <= after <= 9223372036854775807:
            return error('invalid_query', 'limit: 1-100; after: nonnegative SQLite integer.', 400)
        rows = db().execute('SELECT * FROM products WHERE tenant=? AND id>? ORDER BY id LIMIT ?',
                            (g.customer, after, limit + 1)).fetchall()
        items = [serialize(r) for r in rows[:limit]]
        return jsonify(items=items, next_after=items[-1]['id'] if len(rows) > limit else None)

    @app.post('/api/v1/products')
    def create_product():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or set(body) != {'sku', 'name', 'quantity'}:
            return error('invalid_input', 'Provide sku, name and quantity only.', 400)
        sku, name, quantity = body['sku'], body['name'], body['quantity']
        if (not isinstance(sku, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', sku)
                or not isinstance(name, str) or not 1 <= len(name.strip()) <= 120
                or type(quantity) is not int or not 0 <= quantity <= 1000000):
            return error('invalid_input', 'Invalid sku, name or quantity.', 400)
        connection = db()
        try:
            cur = connection.execute('INSERT INTO products(tenant,sku,name,quantity) VALUES(?,?,?,?)',
                                     (g.customer, sku, name.strip(), quantity))
            connection.commit()
        except sqlite3.IntegrityError:
            connection.rollback()
            return error('duplicate_sku', 'SKU already exists in this store.', 409)
        product_id = cur.lastrowid
        return jsonify(id=product_id, sku=sku, name=name.strip(), quantity=quantity), 201, {
            'Location': f'/api/v1/products/{product_id}'}

    @app.get('/api/v1/products/<int:product_id>')
    def get_product(product_id):
        row = db().execute('SELECT * FROM products WHERE id=? AND tenant=?',
                           (product_id, g.customer)).fetchone() if product_id <= 9223372036854775807 else None
        return jsonify(serialize(row)) if row else error('not_found', 'Product not found.', 404)

    @app.patch('/api/v1/products/<int:product_id>')
    def update_product(product_id):
        body = request.get_json(silent=True)
        if (not isinstance(body, dict) or set(body) != {'quantity'} or
                type(body['quantity']) is not int or not 0 <= body['quantity'] <= 1000000):
            return error('invalid_input', 'Provide only quantity as integer 0-1000000.', 400)
        if product_id > 9223372036854775807:
            return error('not_found', 'Product not found.', 404)
        connection = db()
        cur = connection.execute('UPDATE products SET quantity=? WHERE id=? AND tenant=?',
                                 (body['quantity'], product_id, g.customer))
        if not cur.rowcount:
            connection.rollback()
            return error('not_found', 'Product not found.', 404)
        row = connection.execute('SELECT * FROM products WHERE id=? AND tenant=?',
                                 (product_id, g.customer)).fetchone()
        connection.commit()
        return jsonify(serialize(row))

    @app.get('/api/v1/admin/metrics')
    def metrics():
        connection = db()
        today = connection.execute("SELECT COUNT(*) FROM api_events WHERE created_at >= strftime('%Y-%m-%dT00:00:00.000Z','now')").fetchone()[0]
        mau = connection.execute("""SELECT COUNT(DISTINCT customer_id) FROM api_events
            WHERE created_at >= strftime('%Y-%m-%dT%H:%M:%fZ','now','-30 days')
            AND customer_id != 'anon' AND status BETWEEN 200 AND 299""").fetchone()[0]
        weekly = connection.execute("""SELECT COUNT(DISTINCT customer_id) FROM api_events
            WHERE created_at >= strftime('%Y-%m-%dT%H:%M:%fZ','now','-7 days')
            AND customer_id != 'anon' AND endpoint='/api/v1/products/<int:product_id>'
            AND method='PATCH' AND status=200""").fetchone()[0]
        stats = connection.execute('SELECT COUNT(*), AVG(latency_ms), COALESCE(SUM(status>=500),0), COALESCE(SUM(status=429),0) FROM api_events').fetchone()
        total, avg, errors, limited = stats
        return jsonify(today_calls=today, api_mau_30d=mau, weekly_active_stock_stores=weekly,
                       total_calls=total, avg_latency_ms=round(avg or 0, 3),
                       error_5xx_rate=round(errors / total, 6) if total else 0,
                       rate_limit_hits=limited)

    return app


if __name__ == '__main__':
    create_app().run(host='127.0.0.1', port=5001, debug=False)

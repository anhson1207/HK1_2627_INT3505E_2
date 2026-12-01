#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f .env ]]; then echo 'Run bash scripts/setup_local.sh first.'; exit 1; fi
set -a; source .env; set +a
HOST="${HOST:-http://127.0.0.1:5001}"
status() {
  local label="$1"; shift
  printf '%-39s %s\n' "$label" "$(curl -sS -o /dev/null -w '%{http_code}' "$@")"
}
login_token() {
  local email="$1" password="$2"
  curl -sSf -X POST "$HOST/auth/login" \
    -H 'Content-Type: application/json' \
    -d "$(EMAIL="$email" PASSWORD="$password" python3 -c 'import json,os; print(json.dumps({"email":os.environ["EMAIL"],"password":os.environ["PASSWORD"]}))')" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
TOKEN="$(login_token "$DEMO_USER_EMAIL" "$DEMO_USER_PASSWORD")"
OTHER="$(login_token "$DEMO_SECOND_EMAIL" "$DEMO_SECOND_PASSWORD")"
status '200 GET /healthz:' "$HOST/healthz"
status '401 GET /posts no JWT:' "$HOST/posts/1"
status '400 login missing password:' -X POST "$HOST/auth/login" -H 'Content-Type: application/json' -d '{"email":"an@example.com"}'
TMP_RESPONSE="$(mktemp)"
trap 'rm -f "$TMP_RESPONSE"' EXIT
CREATE_STATUS="$(curl -sS -o "$TMP_RESPONSE" -w '%{http_code}' -X POST "$HOST/posts" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"content":"SOA lesson 6 + lesson 10","visibility":"private"}')"
printf '%-39s %s\n' 'POST /posts valid JWT:' "$CREATE_STATUS"
if [[ "$CREATE_STATUS" != '201' ]]; then
  echo 'POST did not return 201; inspect response below:'
  cat "$TMP_RESPONSE"
  exit 1
fi
POST_ID="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$TMP_RESPONSE")"
status '403 other user GET private post:' "$HOST/posts/$POST_ID" -H "Authorization: Bearer $OTHER"
status '403 read-only user creates post:' -X POST "$HOST/posts" -H "Authorization: Bearer $OTHER" -H 'Content-Type: application/json' -d '{"content":"no permission"}'
status '400 POST /posts invalid content:' -X POST "$HOST/posts" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"content":""}'
status '404 GET /posts/999999:' "$HOST/posts/999999" -H "Authorization: Bearer $TOKEN"
echo 'Security headers (CSP, nosniff, X-Frame-Options):'
curl -sSI "$HOST/healthz" | grep -iE 'content-security-policy|x-content-type-options|x-frame-options' || true
# Already used 3 login attempts; additional failed calls eventually hit the 5/min IP quota.
for i in 1 2 3 4 5 6; do
  status "Login attempt $i:" -X POST "$HOST/auth/login" -H 'Content-Type: application/json' -d '{"email":"unknown@example.com","password":"wrong"}'
done
echo 'Expected: 200, 401, 400, 201, 403, 403, 400, 404 and eventually 429.'

# StockFlow API – SOA Buổi 13
API quản lý tồn kho cho cửa hàng nhỏ. Flask + SQLite + Flask-Limiter; dữ liệu được tách theo cửa hàng.

## Chạy local (Mac, không cần Docker)
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
export STOCK_API_KEY=$(python -c 'import secrets; print(secrets.token_hex(24))')
export STOCK_ADMIN_KEY=$(python -c 'import secrets; print(secrets.token_hex(24))')
# Giữ terminal này để dùng key; chạy server nền:
python app.py &
SERVER_PID=$!
```
## Gọi thử (cùng terminal)
```bash
URL=http://127.0.0.1:5001/api/v1
curl -i -X POST "$URL/products" -H "X-API-Key: $STOCK_API_KEY" \
  -H 'Content-Type: application/json' -d '{"sku":"PEN-01","name":"But bi","quantity":30}'
curl -i "$URL/products" -H "X-API-Key: $STOCK_API_KEY"
curl -i "$URL/products/1" -H "X-API-Key: $STOCK_API_KEY"
curl -i -X PATCH "$URL/products/1" -H "X-API-Key: $STOCK_API_KEY" \
  -H 'Content-Type: application/json' -d '{"quantity":25}'
curl -i "$URL/products" # 401
curl -i "$URL/admin/metrics" -H "X-API-Key: $STOCK_ADMIN_KEY"
```
POST lần đầu trên DB mới: 201, `{"id":1,"sku":"PEN-01","name":"But bi","quantity":30}`; GET/PATCH: 200. Dùng ID thực tế từ POST nếu DB đã có dữ liệu; SKU trùng trả 409. Response hợp lệ có `X-RateLimit-Remaining`.

## Kiểm tra rate limit
```bash
kill "$SERVER_PID"
STOCK_RATE_LIMIT=3/minute python app.py &
SERVER_PID=$!
sleep 2
for i in 1 2 3 4; do curl -s -o /dev/null -w '%{http_code}\n' "$URL/products" -H "X-API-Key: $STOCK_API_KEY"; done
kill "$SERVER_PID"
```


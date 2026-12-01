import os
import time

from flask import Flask, jsonify
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)
metrics = PrometheusMetrics(
    app,
    group_by="endpoint",
    excluded_paths=[r"^/health$", r"^/metrics$"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5),
)


@app.post("/orders")
def create_order():
    return jsonify(id=42), 201


@app.get("/health")
def health():
    return "ok", 200


# Chỉ bật các endpoint tạo dữ liệu demo trong môi trường local.
if os.environ.get("DEMO_MODE") == "1":
    @app.get("/demo/error")
    def demo_error():
        return jsonify(error="simulated server error"), 500

    @app.get("/demo/slow")
    def demo_slow():
        time.sleep(1.4)
        return jsonify(status="slow demo"), 200


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000, debug=False)

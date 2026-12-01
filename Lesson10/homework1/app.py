from flask import Flask, jsonify

app = Flask(__name__)
BOOKS = [
    {"id": 1, "title": "Designing Data-Intensive Applications"},
    {"id": 2, "title": "API Design Patterns"},
]


@app.get("/healthz")
def healthz():
    return jsonify(status="ok"), 200


@app.get("/api/books")
def list_books():
    return jsonify(BOOKS), 200


@app.get("/api/books/<int:book_id>")
def get_book(book_id):
    book = next((item for item in BOOKS if item["id"] == book_id), None)
    if book is None:
        return jsonify(error="book not found"), 404
    return jsonify(book), 200


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5001)

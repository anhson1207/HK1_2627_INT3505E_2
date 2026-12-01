from app import app


def test_healthz_returns_200():
    response = app.test_client().get("/healthz")
    assert response.status_code == 200
    assert response.json == {"status": "ok"}


def test_list_books():
    response = app.test_client().get("/api/books")
    assert response.status_code == 200
    assert isinstance(response.json, list)
    assert len(response.json) == 2


def test_get_existing_book():
    response = app.test_client().get("/api/books/1")
    assert response.status_code == 200
    assert response.json["id"] == 1


def test_get_missing_book_returns_404():
    response = app.test_client().get("/api/books/9999")
    assert response.status_code == 404
    assert response.json["error"] == "book not found"

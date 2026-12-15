import sqlite3
import pytest
from app import create_app

BASE = '/api/v1/products'
A = {'X-API-Key': 'test-store-a-key-123456'}
B = {'X-API-Key': 'test-store-b-key-123456'}
ADMIN = {'X-API-Key': 'test-admin-key-12345678'}
ITEM = {'sku': 'PEN-01', 'name': 'But bi', 'quantity': 30}

@pytest.fixture
def app(tmp_path):
    return create_app({'TESTING': True, 'DATABASE': str(tmp_path / 'test.db'),
                       'API_KEYS': {'store-a': A['X-API-Key'], 'store-b': B['X-API-Key']},
                       'ADMIN_KEY': ADMIN['X-API-Key'], 'RATE_LIMIT': '60/minute'})

@pytest.fixture
def client(app):
    return app.test_client()


def test_health(client):
    assert client.get('/healthz').status_code == 200


def test_missing_key(client):
    assert client.get(BASE).status_code == 401


def test_wrong_key(client):
    assert client.get(BASE, headers={'X-API-Key': 'wrong'}).status_code == 401


def test_create(client):
    r = client.post(BASE, headers=A, json=ITEM)
    assert r.status_code == 201 and r.json['quantity'] == 30
    assert r.headers['Location'].endswith(str(r.json['id']))


def test_list(client):
    client.post(BASE, headers=A, json=ITEM)
    r = client.get(BASE, headers=A)
    assert r.status_code == 200 and r.json['items'][0]['sku'] == 'PEN-01'


def test_get_by_id(client):
    i = client.post(BASE, headers=A, json=ITEM).json['id']
    assert client.get(f'{BASE}/{i}', headers=A).json['name'] == ITEM['name']


def test_not_found(client):
    assert client.get(f'{BASE}/999', headers=A).status_code == 404


@pytest.mark.parametrize('quantity', [-1, True, '3'])
def test_invalid_input(client, quantity):
    assert client.post(BASE, headers=A, json={**ITEM, 'quantity': quantity}).status_code == 400


def test_duplicate(client):
    client.post(BASE, headers=A, json=ITEM)
    assert client.post(BASE, headers=A, json=ITEM).status_code == 409


def test_tenant_isolation(client):
    i = client.post(BASE, headers=A, json=ITEM).json['id']
    assert client.get(f'{BASE}/{i}', headers=B).status_code == 404
    assert client.patch(f'{BASE}/{i}', headers=B, json={'quantity': 5}).status_code == 404
    assert client.get(BASE, headers=B).json['items'] == []


def test_patch(client):
    i = client.post(BASE, headers=A, json=ITEM).json['id']
    r = client.patch(f'{BASE}/{i}', headers=A, json={'quantity': 12})
    assert r.status_code == 200 and r.json['quantity'] == 12
    assert client.get(f'{BASE}/{i}', headers=A).json['quantity'] == 12


def test_rate_header(client):
    assert 'X-RateLimit-Remaining' in client.get(BASE, headers=A).headers


def test_rate_limit(app):
    cfg = dict(app.config)
    cfg['RATE_LIMIT'] = '2/minute'
    c = create_app(cfg).test_client()
    assert c.get(BASE, headers=A).status_code == 200
    assert c.get(BASE, headers=A).status_code == 200
    r = c.get(BASE, headers=A)
    assert r.status_code == 429 and r.headers['X-RateLimit-Remaining'] == '0'
    assert c.get(BASE, headers=B).status_code == 200


def test_analytics(client, app):
    client.get(BASE)
    i = client.post(BASE, headers=A, json=ITEM).json['id']
    client.patch(f'{BASE}/{i}', headers=A, json={'quantity': 8})
    assert client.get('/api/v1/admin/metrics', headers=A).status_code == 401
    r = client.get('/api/v1/admin/metrics', headers=ADMIN)
    assert r.status_code == 200
    assert r.json['total_calls'] == 3 and r.json['api_mau_30d'] == 1
    assert r.json['weekly_active_stock_stores'] == 1
    with sqlite3.connect(app.config['DATABASE']) as conn:
        assert conn.execute('SELECT COUNT(*) FROM api_events WHERE status=401').fetchone()[0] == 1
        assert conn.execute('SELECT MIN(latency_ms) FROM api_events').fetchone()[0] >= 0


from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_status_route():
    response = client.get('/system/status?batch=0')
    assert response.status_code == 200
    payload = response.json()
    assert payload['backend_ok'] is True
    assert 'provider' in payload
    assert 'cache' in payload
    assert 'warmer' in payload

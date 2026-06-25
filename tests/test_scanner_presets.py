
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_scanner_preset_endpoint_shape():
    response = client.get('/stocks/results?batch=0&limit=25&preset=leaders')
    assert response.status_code == 200
    payload = response.json()
    assert 'filters' in payload
    assert payload['filters']['preset'] == 'leaders'

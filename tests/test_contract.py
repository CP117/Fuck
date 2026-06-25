
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_results_contract_returns_200():
    response = client.get('/stocks/results?batch=0&limit=25&preset=all')
    assert response.status_code == 200
    payload = response.json()
    assert 'results' in payload
    for row in payload['results']:
        assert 'as_of_utc' in row
        assert 'age_seconds' in row
        assert 'freshness_label' in row
        assert 'stale' in row
        assert 'preview_only' in row
        assert 'data_source' in row


def test_search_alias_exists():
    assert client.get('/search?q=AA').status_code == 200
    assert client.get('/search/symbols?q=AA').status_code == 200


from app.utils.normalize import normalize_result_row, REQUIRED_RESULT_KEYS


def test_normalize_result_row_fills_required_fields():
    row = normalize_result_row({'symbol': 'AAPL', 'name': 'Apple'})
    for key in REQUIRED_RESULT_KEYS:
        assert key in row

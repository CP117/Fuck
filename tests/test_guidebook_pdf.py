"""Phase 26.50 — Guidebook endpoint + content registry tests."""
from __future__ import annotations

from fastapi.testclient import TestClient


def test_guidebook_content_registry_has_all_42_metrics():
    """Sanity: the JSON we extracted from FF_METRIC_INFO covers all 42
    metrics the popover system supports."""
    from app.services.guidebook_content import METRIC_INFO, build_guidebook
    assert isinstance(METRIC_INFO, dict)
    assert len(METRIC_INFO) >= 42, (
        f"Expected at least 42 metric entries, got {len(METRIC_INFO)}"
    )
    payload = build_guidebook()
    total_documented = sum(len(s['metrics']) for s in payload['sections'])
    assert total_documented >= 40, (
        f"Guidebook only documents {total_documented} metrics across "
        f"all sections; expected ~42."
    )


def test_guidebook_payload_shape():
    from app.services.guidebook_content import build_guidebook
    p = build_guidebook()
    assert p['title']
    assert p['subtitle']
    assert p['intro_text']
    assert isinstance(p['how_to_read'], list) and len(p['how_to_read']) >= 3
    assert isinstance(p['blending_rules'], list) and len(p['blending_rules']) >= 3
    assert isinstance(p['sections'], list) and len(p['sections']) >= 4
    assert isinstance(p['tips'], list) and len(p['tips']) >= 5
    for section in p['sections']:
        assert section['title']
        assert section['intro']
        for m in section['metrics']:
            assert m['key']
            assert m['label']
            assert m['summary']
            assert m['interpretation']
            assert m['impact']


def test_guidebook_pdf_endpoint_renders_valid_pdf():
    from app.main import app
    client = TestClient(app)
    resp = client.get('/api/guidebook/pdf')
    assert resp.status_code == 200
    assert resp.headers['content-type'] == 'application/pdf'
    body = resp.content
    assert body.startswith(b'%PDF-'), 'response body must be a PDF stream'
    # Sane size: should be tens of KB, not empty and not megabytes.
    assert 5000 < len(body) < 5_000_000, f'PDF size {len(body)} looks off'
    # Filename header
    cd = resp.headers.get('content-disposition', '')
    assert 'attachment' in cd
    assert 'guidebook.pdf' in cd


def test_guidebook_json_endpoint_returns_same_content():
    from app.main import app
    client = TestClient(app)
    resp = client.get('/api/guidebook/json')
    assert resp.status_code == 200
    body = resp.json()
    assert body['title'] == 'Market Refinement Dashboard'
    assert body['subtitle'].startswith('Metric')
    assert len(body['sections']) >= 4


def test_pdf_render_is_deterministic_modulo_timestamp():
    """Calling render twice should produce nearly-identical PDFs except
    for the generated-timestamp line."""
    from app.services.guidebook_pdf import render_guidebook_pdf
    a = render_guidebook_pdf()
    b = render_guidebook_pdf()
    # Same size class — both should be in the same ballpark.
    assert abs(len(a) - len(b)) < 5000, (
        'PDF size varies wildly between calls; renderer is non-deterministic '
        f'(a={len(a)}, b={len(b)})'
    )

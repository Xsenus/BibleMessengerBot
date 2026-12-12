"""The authenticated gallery uses blob image previews under a strict panel policy."""
import httpx
import pytest

from app.web.main import app
from tests.test_admin_api_postgres import H, make


@pytest.mark.asyncio
async def test_panel_policy_allows_gallery_blob_images_without_relaxing_scripts():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/api/admin/overview')
    assert response.status_code == 401
    directives = {part.strip().split()[0]: part.strip().split()[1:]
                  for part in response.headers['Content-Security-Policy'].split(';')}
    assert directives['img-src'] == ["'self'", 'data:', 'blob:']
    assert directives['default-src'] == ["'self'"]
    assert directives['frame-ancestors'] == ["'none'"]
    assert response.headers['Cache-Control'] == 'no-store'


@pytest.mark.parametrize(('endpoint', 'payload'), [
    ('net/proxies', {'password': 'synthetic-private-value'}),
    ('image-providers', {'api_key': 'synthetic-private-value'}),
    ('net/proxies', {'name': 'proxy', 'url': 'synthetic-private-value' * 25}),
])
async def test_validation_does_not_echo_credentials(monkeypatch, endpoint, payload):
    async with make(monkeypatch, None) as client:
        response = await client.post('/api/admin/' + endpoint, headers=H, json=payload)
    assert response.status_code == 422
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'synthetic-private-value' not in response.text
    errors = response.json()['detail']
    assert errors and all(e['loc'][0] == 'body' and e['type'] for e in errors)
    assert all('input' not in e and 'ctx' not in e for e in errors)

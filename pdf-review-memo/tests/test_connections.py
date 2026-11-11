import json

from fastapi.testclient import TestClient
import pytest
import httpx

from app.config import LLMConnection, normalize_server
from app.main import create_app
from app import connections
from app.llm import models
from app.worker import run
from conftest import ROOT
from test_api import login, settings_for, submit


@pytest.mark.parametrize('backend,model,endpoint', [
    ('openai', 'deepseek-v4.1-flash', '/v1/models'),
    ('ollama', 'local-ollama:latest', '/api/tags'),
])
def test_preview_uses_selected_server_protocol_and_key(mock_llm, tmp_path, backend, model, endpoint):
    url, state = mock_llm
    state['backend'] = backend
    app = create_app(settings_for(tmp_path, llm_api_key='global-secret'))
    with TestClient(app) as client:
        assert client.post('/api/models', json={'server': url}).status_code == 401
        login(client)
        response = client.post('/api/models', json={
            'server': url + ('/v1/' if backend == 'openai' else '/'),
            'backend': backend, 'api_key': 'custom-secret'})
        assert response.status_code == 200
        assert response.json() == {'backend': backend, 'models': [model]}
        assert state['gets'] == [(endpoint, 'Bearer custom-secret')]
        assert state['requests'] == 0
        assert not client.get('/api/llm-settings').json()['saved']
        state['gets'].clear()
        client.post('/api/models', json={'server': url, 'backend': backend})
        assert state['gets'] == [(endpoint, None)]  # Do not leak the global key to a new URL.


def test_saved_settings_persist_and_are_owner_scoped_without_returning_keys(tmp_path):
    settings = settings_for(tmp_path, app_password='login', llm_api_key='global-secret')
    app = create_app(settings)
    selected = dict(server='http://localhost:11434/', backend='ollama', model='my-model',
                    api_key='saved-secret', think='low', chunk_lines=40, keep_medium=True)
    with TestClient(app) as a, TestClient(app) as b:
        assert a.get('/api/llm-settings').status_code == 401
        assert a.put('/api/llm-settings', json=selected).status_code == 401
        login(a, 'login'); login(b, 'login')
        response = a.put('/api/llm-settings', json=selected)
        assert response.status_code == 200, response.text
        assert 'saved-secret' not in response.text and response.json()['has_api_key']
        assert response.json()['server'] == 'http://localhost:11434'
        assert b.get('/api/llm-settings').json()['server'] == settings.llm_server
        cookie = a.cookies.get('review_session')
        # A new app instance models service restart, reusing the same volume and cookie.
        with TestClient(create_app(settings)) as restarted:
            restarted.cookies.set('review_session', cookie)
            value = restarted.get('/api/llm-settings').json()
            assert value['server'] == 'http://localhost:11434' and value['model'] == 'my-model'
            assert value['think'] == 'low' and value['keep_medium'] and value['chunk_lines'] == 40
        selected['api_key'] = None
        a.put('/api/llm-settings', json=selected)
        assert a.get('/api/llm-settings').json()['has_api_key']
        selected['server'] = 'http://localhost:8000'
        assert not a.put('/api/llm-settings', json=selected).json()['has_api_key']
        selected['api_key'] = 'new-secret'
        assert a.put('/api/llm-settings', json=selected).json()['has_api_key']
        selected.update(api_key=None, clear_api_key=True)
        assert not a.put('/api/llm-settings', json=selected).json()['has_api_key']


@pytest.mark.parametrize('backend,model,endpoint', [
    ('openai', 'deepseek-v4.1-flash', '/v1/chat/completions'),
    ('ollama', 'local-ollama:latest', '/api/chat'),
])
def test_job_and_retry_keep_connection_snapshot_after_settings_change(mock_llm, tmp_path, backend, model, endpoint):
    url, state = mock_llm
    state['backend'] = backend
    settings = settings_for(tmp_path, llm_api_key='unused-global-key')
    app = create_app(settings)
    with TestClient(app) as client:
        login(client)
        selected = dict(server=url, backend=backend, model=model, api_key='job-secret')
        assert client.put('/api/llm-settings', json=selected).status_code == 200
        job = submit(client).json()
        assert job['options']['server'] == url and job['options']['backend'] == backend
        assert 'job-secret' not in json.dumps(job)
        client.put('/api/llm-settings', json=dict(server='http://127.0.0.1:1', model='other-model', backend='openai'))
        state['bad_findings'] = True
        assert run(job['id'], settings)
        assert client.get('/api/jobs/' + job['id']).json()['status'] == 'partial'
        state['bad_findings'] = False
        assert client.post('/api/jobs/' + job['id'] + '/retry').status_code == 200
        assert run(job['id'], settings)
        detail = client.get('/api/jobs/' + job['id'])
        assert detail.json()['status'] == 'done', detail.text
        assert state['calls'] and all(call == (endpoint, 'Bearer job-secret', model) for call in state['calls'])
        for path in ['/api/jobs', '/api/jobs/' + job['id'], '/api/jobs/' + job['id'] + '/events',
                     '/api/jobs/' + job['id'] + '/files/json', '/api/llm-settings', '/api/config']:
            assert 'job-secret' not in client.get(path).text


@pytest.mark.parametrize('address', [
    'file:///tmp/private', 'ftp://example.com', 'http://user:pass@localhost:8000',
    'http://localhost:wrong', 'http://localhost:0', 'http://localhost:8000?api_key=secret',
    'http://localhost:8000/#fragment', 'http://local host:8000', '',
])
def test_invalid_connection_is_rejected_before_requests(tmp_path, address):
    with TestClient(create_app(settings_for(tmp_path))) as client:
        login(client)
        response = client.post('/api/models', json={'server': address, 'api_key': 'do-not-echo'})
        assert response.status_code == 422
        assert 'do-not-echo' not in response.text
        assert client.put('/api/llm-settings', json={'server': address, 'model': 'm'}).status_code == 422
        response = client.post('/api/jobs', files={'file': ('sample.hwpx', b'ignored')},
                               data={'options': json.dumps({'server': address})})
        assert response.status_code == 422


def test_server_accepts_openai_prefix_and_docker_host():
    assert normalize_server(' http://host.docker.internal:8000/v1/ ') == 'http://host.docker.internal:8000/v1'
    assert LLMConnection(server='http://[::1]:11434').server == 'http://[::1]:11434'


def test_unsaved_job_override_and_global_key_removal(mock_llm, tmp_path):
    url, state = mock_llm
    settings = settings_for(tmp_path, url, llm_api_key='global-secret')
    app = create_app(settings)
    with TestClient(app) as client:
        login(client)
        # Explicit key removal must also suppress the .env key on subsequent requests.
        client.put('/api/llm-settings', json=dict(server=url, backend='openai', model='m', clear_api_key=True))
        client.get('/api/models')
        assert state['gets'][-1] == ('/v1/models', None)
        response = client.post('/api/jobs', files={'file': ('sample.hwpx', (ROOT/'examples/sample.hwpx').read_bytes())},
                               data={'options': json.dumps(dict(server=url, backend='openai', model='chosen', api_key='one-job-key'))})
        assert response.status_code == 202, response.text
        assert run(response.json()['id'], settings)
        assert state['calls'] and all(key == 'Bearer one-job-key' and model == 'chosen' for _, key, model in state['calls'])
        assert not client.get('/api/llm-settings').json()['has_api_key']


@pytest.mark.parametrize('status,message,expected', [
    (403, 'Host is not allowed (DNS rebinding protection). Add allowed_hosts', '호스트 이름을 차단'),
    (401, 'secret-body-not-for-browser', '인증·접근을 거부'),
    (403, 'secret-body-not-for-browser', '인증·접근을 거부'),
    (404, 'not found', '모델 목록 API가 없습니다'),
    (503, 'not ready', 'HTTP 503'),
])
def test_model_errors_distinguish_network_auth_and_strata_host_check(tmp_path, monkeypatch, status, message, expected):
    def get(url, **kwargs):
        return httpx.Response(status, text=message, request=httpx.Request('GET', url))
    monkeypatch.setattr('app.llm.httpx.get', get)
    result = models(settings_for(tmp_path))
    assert not result['models'] and expected in result['error']
    assert str(status) in result['error'] and 'secret-body-not-for-browser' not in result['error']


def test_auto_detection_keeps_auth_error_instead_of_fallback_404(tmp_path, monkeypatch):
    def get(url, **kwargs):
        return httpx.Response(403 if url.endswith('/api/tags') else 404,
                              text='DNS rebinding protection', request=httpx.Request('GET', url))
    monkeypatch.setattr('app.llm.httpx.get', get)
    settings = settings_for(tmp_path).model_copy(update={'llm_backend': 'auto'})
    assert '호스트 이름을 차단' in models(settings)['error']


def test_local_docker_host_is_resolved_without_hardcoding_gateway(monkeypatch):
    class DockerPath:
        def __init__(self, value): pass
        def exists(self): return True
    monkeypatch.setattr(connections, 'Path', DockerPath)
    monkeypatch.setattr(connections.socket, 'gethostbyname', lambda host: '192.0.2.25')
    assert connections.local_host() == '192.0.2.25'
    def no_dns(host): raise OSError('not available')
    monkeypatch.setattr(connections.socket, 'gethostbyname', no_dns)
    assert connections.local_host() == 'host.docker.internal'

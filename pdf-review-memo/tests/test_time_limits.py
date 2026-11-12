import io
from types import SimpleNamespace

import httpx
import pytest

from app.config import ReviewOptions, Settings
from app.llm import DeadlineExceeded, LLMClient
from app.manager import JobManager
from app.store import Store


def test_default_time_limits_are_disabled_and_optional_limits_have_no_day_cap(monkeypatch):
    monkeypatch.delenv('JOB_TIMEOUT', raising=False)
    monkeypatch.delenv('LLM_TIMEOUT', raising=False)
    settings = Settings(_env_file=None)
    assert settings.job_timeout == settings.llm_timeout == 0
    assert settings.public()['job_timeout'] == settings.public()['llm_timeout'] == 0
    settings = Settings(_env_file=None, job_timeout=604800, llm_timeout=7200)
    assert settings.job_timeout == 604800 and settings.llm_timeout == 7200
    for key in ('job_timeout', 'llm_timeout'):
        with pytest.raises(ValueError):
            Settings(_env_file=None, **{key: -1})


@pytest.mark.parametrize('limit,elapsed,finished,cancelled,expected', [
    (0, 604800, False, False, 'running'),
    (30, 31, False, False, 'failed'),
    (30, 29, False, False, 'running'),
    (30, 31, True, False, 'done'),
    (0, 604800, False, True, 'cancelled'),
])
def test_watchdog_preserves_long_jobs_and_still_honors_cancel_and_optional_limit(
        tmp_path, monkeypatch, limit, elapsed, finished, cancelled, expected):
    settings = Settings(_env_file=None, data_dir=tmp_path, job_timeout=limit)
    store = Store(tmp_path)
    job_id = 'a' * 32
    store.create(job_id, 'owner', 'sample.hwpx', 'hwpx', {})
    store.update(job_id, status='done' if finished else 'running', cancel=int(cancelled))
    manager = JobManager(settings, store)
    manager.active[job_id] = (SimpleNamespace(poll=lambda: 0 if finished else None), io.BytesIO(), 1000000-elapsed)
    monkeypatch.setattr('app.manager.time.monotonic', lambda: 1000000)
    terminated = []
    monkeypatch.setattr('app.manager.terminate', lambda process: terminated.append(process))
    observed = {}

    def observe_and_stop(_):
        observed.update(store.get(job_id))
        observed['active'] = job_id in manager.active
        manager.stop_event.set()

    monkeypatch.setattr(manager.stop_event, 'wait', observe_and_stop)
    manager.loop()
    assert observed['status'] == expected
    assert observed['active'] == (expected == 'running')
    if expected == 'failed':
        assert '30' in observed['message'] and terminated


@pytest.mark.parametrize('limit', [0, 900])
def test_llm_request_has_unlimited_or_configured_read_timeout_but_bounded_connect(tmp_path, limit):
    settings = Settings(_env_file=None, llm_timeout=limit)
    client = LLMClient(settings, ReviewOptions(model='m', backend='openai', mode='full', think='max'), tmp_path)
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': '{}'}}]})

    client.client.close()
    client.client = httpx.Client(base_url='http://llm.test', transport=httpx.MockTransport(respond))
    try:
        assert client._post('test', {'type': 'object'}, 65536)[0] == '{}'
        timeout = requests[0].extensions['timeout']
        assert timeout == {'connect': 10, 'read': limit or None, 'write': 30, 'pool': 30}
    finally:
        client.close()


@pytest.mark.parametrize('limit,expected', [(0, 30), (20, 20), (900, 30)])
def test_fast_deadline_still_bounds_an_unlimited_llm_wait(tmp_path, monkeypatch, limit, expected):
    client = LLMClient(Settings(_env_file=None, llm_timeout=limit), ReviewOptions(model='m'), tmp_path)
    monkeypatch.setattr('app.llm.time.monotonic', lambda: 100)
    try:
        client.deadline = 130
        assert client.http_timeout().read == expected
        client.deadline = 110
        with pytest.raises(DeadlineExceeded):
            client.http_timeout()
    finally:
        client.close()


def test_model_limit_discovery_works_without_an_inference_timeout(tmp_path):
    client = LLMClient(Settings(_env_file=None, llm_timeout=0), ReviewOptions(model='m', backend='openai'), tmp_path)
    client.client.close()
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json={'data': [{'id': 'm', 'max_output_tokens': 131072}]})

    client.client = httpx.Client(base_url='http://llm.test', transport=httpx.MockTransport(respond))
    try:
        client.load_model_limits()
        assert client.model_output_limit == 131072
        assert requests[0].extensions['timeout']['read'] == 4
    finally:
        client.close()

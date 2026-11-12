import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import ReviewOptions, Settings
from app.llm import LLMClient, LLMError
from app.main import create_app
from app.text_review import (SCHEMA, TEXT_SYSTEM, TextReviewBusy, TextReviewService,
                             review_text, split_text, validate_quotes)


def response(findings=None, **changes):
    return {'summary': '원문을 검토했습니다.', 'findings': findings or [], 'key_quotes': [], 'more_issues': False, **changes}


class FakeLLM:
    def __init__(self, settings=None, options=None, work=None, progress=None, *, system=None, responses=None):
        self.options = options or ReviewOptions(model='test-model')
        self.settings = settings
        self.work = work
        self.system = system
        self.responses = list(responses or [response()])
        self.tasks = []
        self.closed = False

    def ask(self, task, user, schema, **kwargs):
        self.tasks.append((task, json.loads(user)))
        value = self.responses.pop(0) if self.responses else response()
        if isinstance(value, Exception): raise value
        if kwargs.get('validator'): kwargs['validator'](value)
        return value

    def close(self): self.closed = True


def collect(text, llm=None, instructions=''):
    events = []
    llm = llm or FakeLLM()
    review_text(text, instructions, llm, lambda kind, **value: events.append({'kind': kind, **value}))
    return events, llm


def test_chunking_covers_long_paragraph_and_unicode_without_loss():
    text = '긴 글입니다.\n'*1000 + '문단경계없음😀'*2000
    spans = list(split_text(text))
    assert len(spans) > 3 and all(0 < end-start <= 6000 for start, end in spans)
    assert ''.join(text[start:end] for start, end in spans) == text
    assert all(end == spans[i+1][0] for i, (_, end) in enumerate(spans[:-1]))


def test_clean_text_is_ok_only_after_complete_review():
    events, llm = collect('오늘 회의를 마쳤습니다. 다음 주에 결과를 공유하겠습니다.')
    done = events[-1]
    assert done['status'] == 'done' and done['findings'] == 0
    assert '특별한 문제를 발견하지 못했습니다' in done['summary']
    assert llm.tasks[0][1]['review_text'].startswith('오늘 회의를')


def test_rule_typos_and_formula_are_shown_without_model_invention():
    events, _ = collect('오늘 회의가 잘 됬다.\n100천원 × 2 = 300천원입니다.')
    findings = [e['finding'] for e in events if e['kind'] == 'finding']
    assert any(f['source'] == '표기 규칙' and '됐' in f['suggestion'] for f in findings)
    assert any(f['source'] == '프로그램 검산' and '200.00' in f['problem'] for f in findings)
    assert all(f['severity'] == '수정 필요' for f in findings)
    assert events[-1]['findings'] == len(findings) > 0


def test_style_suggestions_are_distinct_from_errors_and_preserve_source():
    text = '이 사업을 통해 주민의 편의를 높이고자 합니다.'
    finding = {'kind': '문장', 'severity': '제안', 'quote': '높이고자 합니다',
               'problem': '조금 더 간결하게 쓸 수 있습니다.', 'suggestion': '높이겠습니다로 다듬을 수 있습니다.'}
    events, llm = collect(text, FakeLLM(responses=[response([finding])]), '문체 개선도 제안해 주세요.')
    assert llm.tasks[0][1]['review_text'] == text
    assert llm.tasks[0][1]['review_request'] == '문체 개선도 제안해 주세요.'
    assert '명백한 오류는 발견하지 못했고' in events[-1]['summary']
    assert events[-1]['counts'] == {'제안': 1}


def test_failed_llm_does_not_turn_empty_findings_into_ok():
    events, _ = collect('올바른 문장입니다.', FakeLLM(responses=[LLMError('연결 실패')]))
    assert events[-1]['status'] == 'partial' and events[-1]['completed'] == 0
    assert events[-1]['warnings'] and '문제' not in events[-1]['summary']


def test_more_issues_flag_prevents_ok():
    events, _ = collect('검토할 글입니다.', FakeLLM(responses=[response(more_issues=True)]))
    assert events[-1]['status'] == 'partial'


def test_long_text_gets_cross_chunk_review_with_original_excerpts():
    text = '한 문단의 내용입니다. '*600
    spans = list(split_text(text))
    llm = FakeLLM(responses=[response() for _ in range(len(spans)+1)])
    events, _ = collect(text, llm)
    assert [task for task, _ in llm.tasks] == ['텍스트검토']*len(spans)+['텍스트전체대조']
    assert llm.tasks[-1][1]['source_excerpts'][0]['beginning'] in text
    assert events[-1]['completed'] == len(spans) and events[-1]['cross_checked']


def test_failed_chunk_skips_cross_comparison_and_reports_coverage():
    text = '긴 글 '*2500
    events, llm = collect(text, FakeLLM(responses=[LLMError('누락'), response()]))
    assert all(task != '텍스트전체대조' for task, _ in llm.tasks)
    assert events[-1]['status'] == 'partial' and not events[-1]['cross_checked']


def test_fabricated_quotes_are_rejected():
    with pytest.raises(ValueError, match='원문'):
        validate_quotes(response([{'quote': '없는 문구'}]), '실제 원문')
    with pytest.raises(ValueError, match='원문'):
        validate_quotes(response(key_quotes=['없는 인용']), '실제 원문')


def test_custom_review_system_and_quote_validation_use_shared_retry_client(tmp_path):
    sent = []
    finding = {'kind': '문장', 'severity': '제안', 'quote': '없는 인용', 'problem': '확인', 'suggestion': '제안'}
    def handler(request):
        sent.append(json.loads(request.content))
        content = response([finding]) if len(sent) == 1 else response()
        return httpx.Response(200, json={'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(content)}}]})
    client = LLMClient(Settings(_env_file=None, llm_server='http://test.invalid'),
                       ReviewOptions(model='m', backend='openai'), tmp_path, system=TEXT_SYSTEM)
    client.client.close()
    client.client = httpx.Client(base_url='http://test.invalid', transport=httpx.MockTransport(handler))
    try:
        assert client.ask('텍스트검토', '실제 원문', SCHEMA, validator=lambda v: validate_quotes(v, '실제 원문'))['findings'] == []
        assert len(sent) == 2 and sent[0]['messages'][0]['content'] == TEXT_SYSTEM
        assert '이전 응답 검증에 실패' in sent[1]['messages'][-1]['content']
    finally: client.close()


def test_stream_cleans_temporary_files_and_keeps_text_out_of_saved_jobs(tmp_path):
    clients = []
    def factory(*args, **kwargs):
        client = FakeLLM(*args, **kwargs)
        clients.append(client)
        (client.work/'llm-cache.json').write_text('temporary quoted response')
        return client
    service = TextReviewService(client_factory=factory)
    stream = service.start('owner', '일시적으로 검토할 글입니다.', '', Settings(_env_file=None), ReviewOptions(model='m'))
    events = [json.loads(line) for line in stream]
    assert events[-1]['kind'] == 'done'
    assert clients[0].closed and clients[0].system == TEXT_SYSTEM
    assert not clients[0].work.exists() and not service.active


def test_service_limits_concurrent_requests_and_stops_after_disconnect():
    entered, release = threading.Event(), threading.Event()
    class BlockingLLM(FakeLLM):
        def ask(self, *args, **kwargs):
            entered.set(); release.wait(3)
            return super().ask(*args, **kwargs)
    service = TextReviewService(concurrency=1, client_factory=BlockingLLM)
    args = ('原文です。', '', Settings(_env_file=None), ReviewOptions(model='m'))
    stream = service.start('owner', *args)
    assert entered.wait(2)
    try:
        with pytest.raises(TextReviewBusy): service.start('owner', *args)
        with pytest.raises(TextReviewBusy): service.start('other', *args)
        next(stream)
        stream.close()
    finally:
        release.set()
    deadline = time.monotonic()+2
    while service.active and time.monotonic() < deadline: time.sleep(.01)
    assert not service.active


def app_for(tmp_path, **settings):
    app = create_app(Settings(_env_file=None, data_dir=tmp_path, testing=True, app_password='text-secret',
                              app_default_password='', **settings))
    app.state.text_reviews.client_factory = FakeLLM
    return app


def login(client):
    assert client.post('/api/session', json={'username':'admin', 'password': 'text-secret'}).status_code == 200


def test_text_api_requires_auth_streams_results_and_preserves_saved_settings(tmp_path):
    app = app_for(tmp_path)
    with TestClient(app) as client:
        assert client.get('/text-review').status_code == 200
        assert client.post('/api/text-review', json={'text': '検討'}).status_code == 401
        login(client)
        client.put('/api/llm-settings', json={'server': 'http://127.0.0.1:1', 'backend': 'openai',
                                             'model': 'saved-model', 'think': 'low', 'api_key': 'saved-key'})
        saved = client.get('/api/llm-settings').json()
        result = client.post('/api/text-review', json={'text': '오늘 회의를 마쳤습니다.', 'model': 'temporary-model', 'think': 'off'})
        assert result.status_code == 200 and result.headers['content-type'].startswith('application/x-ndjson')
        events = [json.loads(line) for line in result.text.splitlines()]
        assert events[0]['model'] == 'temporary-model' and events[0]['think'] == 'off'
        assert events[-1]['kind'] == 'done' and events[-1]['status'] == 'done'
        assert client.get('/api/llm-settings').json() == saved
        assert client.get('/api/jobs').json() == []
        assert 'saved-key' not in result.text


@pytest.mark.parametrize('body,status', [
    ({'text': '   \n'}, 422), ({'text': 'x'*1001}, 413),
    ({'text': '원문', 'instructions': 'x'*2001}, 422),
    ({'text': '원문', 'think': 'invalid'}, 422),
])
def test_text_input_validation(tmp_path, body, status):
    with TestClient(app_for(tmp_path, text_review_max_chars=1000)) as client:
        login(client)
        assert client.post('/api/text-review', json=body).status_code == status


def test_text_api_blocks_cross_origin_submission(tmp_path):
    with TestClient(app_for(tmp_path)) as client:
        login(client)
        assert client.post('/api/text-review', json={'text': '원문'}, headers={'origin': 'https://other.invalid'}).status_code == 403

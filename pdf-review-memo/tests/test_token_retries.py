import json
import time

import httpx
import pytest

from app.config import ReviewOptions, Settings
from app.events import EventLog, read_events, summarize
from app.llm import CandidateIDsMismatch, DeadlineExceeded, LLMClient, LLMError


SCHEMA = {'type': 'object', 'required': ['results'], 'properties': {
    'results': {'type': 'array', 'items': {'type': 'object', 'required': ['id'],
                                        'properties': {'id': {'type': 'integer'}}}}}}


def client_for(tmp_path, handler, **settings):
    progress = []
    journal = EventLog(tmp_path/'events.jsonl')
    client = LLMClient(Settings(_env_file=None, llm_server='http://test.invalid', **settings),
                       ReviewOptions(model='test-model', backend='openai'), tmp_path,
                       lambda stage, message: progress.append(message), journal)
    client.client.close()
    client.client = httpx.Client(base_url='http://test.invalid', transport=httpx.MockTransport(handler))
    return client, progress, journal


def answer(request, *, truncated=False, results=None, prompt=100, finish=None):
    payload = json.loads(request.content)
    return httpx.Response(200, json={'choices': [{
        'finish_reason': finish or ('length' if truncated else 'stop'),
        'message': {'content': '{' if truncated else json.dumps({'results': results or [{'id': 1}]})}}],
        'usage': {'prompt_tokens': prompt, 'completion_tokens': payload['max_tokens'] if truncated else 5}})


def test_repeated_truncation_doubles_real_http_payloads_and_reports_each_retry(tmp_path):
    sent = []
    def handler(request):
        if request.method == 'GET': return httpx.Response(200, json={'data': [{'id': 'test-model'}]})
        payload = json.loads(request.content)
        sent.append(payload)
        return answer(request, truncated=len(sent) < 3)
    client, progress, journal = client_for(tmp_path, handler)
    try:
        assert client.ask('숫자판정', 'test', SCHEMA, [1]) == {'results': [{'id': 1}]}
        assert [p['max_tokens'] for p in sent] == [8000, 16000, 32000]
        assert all(p['chat_template_kwargs']['enable_thinking'] is False for p in sent)
        retries = [e for e in read_events(journal.path) if e.get('phase') == 'retry']
        assert [(e['output_budget'], e['next_output_budget']) for e in retries] == [(8000, 16000), (16000, 32000)]
        assert all(e['message'] in progress and '다시 요청합니다' in e['message'] for e in retries)
        totals = summarize(read_events(journal.path))['llm']
        assert totals['calls'] == 1 and totals['failed'] == 0 and totals['retries'] == 2
        assert totals['completion_tokens'] == 8000+16000+5
        assert json.loads((tmp_path/'llm-cache.json').read_text('utf-8')).values()
    finally:
        client.close(); journal.close()


def test_budget_grows_past_65536_and_131072(tmp_path):
    budgets = []
    def handler(request):
        if request.method == 'GET': return httpx.Response(200, json={'data': []})
        budgets.append(json.loads(request.content)['max_tokens'])
        return answer(request, truncated=len(budgets) < 3)
    client, _, journal = client_for(tmp_path, handler, llm_max_tokens=65536)
    try:
        client.ask('test', 'test', SCHEMA, [1])
        assert budgets == [65536, 131072, 262144]
    finally:
        client.close(); journal.close()


def test_exhausted_output_limit_does_not_repeat_ladder_or_cache_partial_response(tmp_path):
    budgets = []
    def handler(request):
        if request.method == 'GET': return httpx.Response(200, json={'data': []})
        budgets.append(json.loads(request.content)['max_tokens'])
        return answer(request, truncated=True)
    client, progress, journal = client_for(tmp_path, handler, llm_max_output_tokens=32000, llm_retries=3)
    try:
        with pytest.raises(LLMError, match='32,000토큰.*미완료'):
            client.ask('test', 'test', SCHEMA, [1])
        assert budgets == [8000, 16000, 32000]
        assert not (tmp_path/'llm-cache.json').exists()
        assert '자동 재시도를 종료합니다' in progress[-1]
        assert summarize(read_events(journal.path))['llm']['completion_tokens'] == sum(budgets)
    finally:
        client.close(); journal.close()


@pytest.mark.parametrize('metadata,prompt,expected,source', [
    ({'max_output_tokens': 20000}, 100, [8000, 16000, 20000], '모델 최대 출력'),
    ({'max_model_len': 32000}, 20000, [8000, 12000], '실제 입력 토큰'),
    ({'model_info': {'max_output_tokens': 16000}}, 100, [8000, 16000], '모델 최대 출력'),
])
def test_retry_respects_selected_model_metadata_and_remaining_context(tmp_path, metadata, prompt, expected, source):
    budgets = []
    def handler(request):
        if request.method == 'GET': return httpx.Response(200, json={'data': [
            {'id': 'other-model', 'max_output_tokens': 1}, {'id': 'test-model', **metadata}]})
        budgets.append(json.loads(request.content)['max_tokens'])
        return answer(request, truncated=True, prompt=prompt)
    client, _, journal = client_for(tmp_path, handler)
    try:
        with pytest.raises(LLMError, match=source): client.ask('test', 'test', SCHEMA, [1])
        assert budgets == expected
    finally:
        client.close(); journal.close()


def test_missing_metadata_endpoint_does_not_prevent_growth(tmp_path):
    budgets = []
    def handler(request):
        if request.method == 'GET': return httpx.Response(404)
        budgets.append(json.loads(request.content)['max_tokens'])
        return answer(request, truncated=len(budgets) == 1)
    client, _, journal = client_for(tmp_path, handler)
    try:
        client.ask('test', 'test', SCHEMA, [1])
        assert budgets == [8000, 16000]
    finally:
        client.close(); journal.close()


@pytest.mark.parametrize('rejection', ['filter', 'http400'])
def test_non_length_rejections_do_not_trigger_token_growth_or_repeat(tmp_path, rejection):
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(400) if rejection == 'http400' else answer(request, finish='content_filter')
    client, progress, journal = client_for(tmp_path, handler, llm_retries=3)
    try:
        with pytest.raises(LLMError): client.ask('test', 'test', SCHEMA, [1])
        assert len(requests) == 1
        assert not any('늘려 다시' in message for message in progress)
    finally:
        client.close(); journal.close()


def test_candidate_id_mismatch_names_missing_id_and_retries_with_correction(tmp_path):
    sent = []
    def handler(request):
        sent.append(json.loads(request.content))
        return answer(request, results=[{'id': 1}] if len(sent) == 1 else [{'id': 1}, {'id': 2}])
    client, progress, journal = client_for(tmp_path, handler)
    try:
        assert client.ask('숫자판정', 'original', SCHEMA, [1, 2]) == {'results': [{'id': 1}, {'id': 2}]}
        assert len(sent) == 2
        assert '누락 1개: 2' in sent[1]['messages'][-1]['content']
        assert any('누락 1개: 2' in m and '응답을 다시 요청합니다' in m for m in progress)
        assert not any('토큰 확장' in m for m in progress)
    finally:
        client.close(); journal.close()


def test_candidate_id_mismatch_distinguishes_duplicate_and_extra():
    with pytest.raises(CandidateIDsMismatch) as exc:
        LLMClient.validate({'results': [{'id': 1}, {'id': 1}, {'id': 3}]}, SCHEMA, [1, 2])
    assert '누락 1개: 2' in str(exc.value)
    assert '중복 1개: 1' in str(exc.value)
    assert '요청하지 않은 ID 1개: 3' in str(exc.value)


def test_no_retry_is_announced_or_sent_after_fast_deadline(tmp_path):
    sent = []
    def handler(request):
        sent.append(request)
        client.deadline = time.monotonic()-1
        return answer(request, truncated=True)
    client, progress, journal = client_for(tmp_path, handler)
    try:
        with pytest.raises(DeadlineExceeded): client.ask('test', 'test', SCHEMA, [1])
        assert len(sent) == 1
        assert not any('늘려 다시' in m for m in progress)
    finally:
        client.close(); journal.close()


def test_ollama_length_retries_with_doubled_num_predict(tmp_path):
    sent = []
    def handler(request):
        payload = json.loads(request.content)
        sent.append(payload)
        return httpx.Response(200, json={
            'done_reason': 'length' if len(sent) == 1 else 'stop',
            'prompt_eval_count': 100, 'eval_count': 8000 if len(sent) == 1 else 5,
            'message': {'content': '{' if len(sent) == 1 else '{"results":[{"id":1}]}'}})
    client, _, journal = client_for(tmp_path, handler)
    client.backend = 'ollama'
    try:
        client.ask('test', 'test', SCHEMA, [1])
        assert [p['options']['num_predict'] for p in sent] == [8000, 16000]
        assert summarize(read_events(journal.path))['llm']['completion_tokens'] == 8005
    finally:
        client.close(); journal.close()

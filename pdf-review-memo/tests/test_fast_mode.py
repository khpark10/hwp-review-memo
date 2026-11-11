import random
import re
import threading
import time

import pytest

from app.config import ReviewOptions, Settings
from app.engine import review
from app.llm import DEADLINE_MESSAGE, DeadlineExceeded, LLMClient
from app.models import ReviewDocument
from app.typos import common_typos

LINES = [f'{n}번째 사업은 지역 주민을 위한 교육 사업으로 추진합니다.' for n in range(1, 41)] + [
    '1,234 │ 5,678 │ 9,012',
    '교육 운영은 분기별로 진행하며 강사는 외부에서 위촉합니다.',
]


class FakeLLM:
    """Answers every task; the first line of each text batch gets one finding. Optional random delay."""

    def __init__(self, delay=0.0, lines=LINES):
        self.tasks, self.prompts, self.lines, self.delay = [], [], lines, delay
        self.calls = self.cached = self.failed = 0
        self.lock = threading.Lock()

    def ask(self, task, user, schema, expected_ids=None, max_tokens=None):
        if self.delay: time.sleep(random.random()*self.delay)
        with self.lock:
            self.tasks.append(task); self.prompts.append((task, user)); self.calls += 1
        if task == '수치문맥판정': raise AssertionError('fast mode must not judge numeric context with the LLM')
        if task == '숫자판정': return {'results': [{'id': i, 'is_issue': False, 'reason': '문제 없음'} for i in expected_ids]}
        if task == '항목대조': return {'results': [{'id': i, 'same_meaning': True} for i in expected_ids]}
        first = int(re.search(r'^L(\d+):', user, re.M)[1])
        quote = self.lines[first-1][:8]
        return {'findings': [{'confidence': '높음', 'type': '문장', 'line': first, 'quote': quote,
                              'problem': f'{first}번 줄 확인', 'suggestion': '고쳐 주세요.'}]}


def pending_candidate(document):
    return ([{'id': 1, 'line': 0, 'quote': '사업', 'fact': '표 사이 대응 관계 확인', 'decision_required': True}], [], 0)


def run_review(mode, llm, monkeypatch, concurrency=1, chunk_lines=10):
    monkeypatch.setattr('app.engine.candidates', pending_candidate)
    called = []
    monkeypatch.setattr('app.engine.review_context', lambda document, numeric, llm, progress: (called.append(1), (numeric, [], []))[1])
    options = ReviewOptions(model='m', mode=mode, chunk_lines=chunk_lines)
    found, report = review(ReviewDocument(list(llm.lines), 'hwpx'), llm, options, concurrency=concurrency)
    return found, report, called


def test_fast_mode_skips_numeric_context_and_checks_text_first(monkeypatch):
    llm = FakeLLM()
    found, report, called = run_review('fast', llm, monkeypatch)
    assert not called and report['coverage']['numeric_context_skipped']
    assert llm.tasks[0] == '문장검토' and llm.tasks[-1] == '숫자판정'
    assert report['coverage']['mode'] == 'fast' and report['coverage']['text_completed'] == report['coverage']['text_batches']
    # Number-only table rows carry no words to proofread.
    assert not any('1,234' in user for task, user in llm.prompts if task == '문장검토')


def test_full_mode_keeps_numeric_context_and_original_order(monkeypatch):
    llm = FakeLLM()
    found, report, called = run_review('full', llm, monkeypatch)
    assert called and llm.tasks[0] == '숫자판정'
    assert any('1,234' in user for task, user in llm.prompts if task == '문장검토')


@pytest.mark.parametrize('mode', ['fast', 'full'])
def test_parallel_requests_give_same_findings_in_same_order(monkeypatch, mode):
    sequential, _, _ = run_review(mode, FakeLLM(), monkeypatch, concurrency=1)
    concurrent, report, _ = run_review(mode, FakeLLM(delay=0.02), monkeypatch, concurrency=6)
    assert len(sequential) > 3
    assert [(f.id, f.line, f.quote, f.comment) for f in concurrent] == [(f.id, f.line, f.quote, f.comment) for f in sequential]
    assert report['coverage']['text_completed'] == report['coverage']['text_batches']


def test_deadline_stops_requests_but_keeps_rule_findings(mock_llm, tmp_path, monkeypatch):
    url, state = mock_llm
    options = ReviewOptions(model='m', backend='openai', mode='fast')
    client = LLMClient(Settings(_env_file=None, llm_server=url, llm_retries=0), options, tmp_path)
    client.deadline = time.monotonic() - 1
    with pytest.raises(DeadlineExceeded): client.ask('문장검토', 'x', {'type': 'object'})
    assert state['requests'] == 0 and client.calls == 0
    monkeypatch.setattr('app.engine.candidates', lambda document: ([], [], 0))
    lines = ['사업이 잘 됬다.'] + LINES
    found, report = review(ReviewDocument(lines, 'hwpx'), client, options, concurrency=4)
    client.close()
    assert state['requests'] == 0
    assert DEADLINE_MESSAGE in report['warnings'] and report['coverage']['deadline_reached']
    assert report['coverage']['text_completed'] == 0 < report['coverage']['text_batches']
    assert any('됐' in f.comment for f in found)


def test_common_typos_flag_only_always_wrong_spellings():
    lines = ['사업이 완료 됬다.', '몇일 뒤에 역활을 정한다.', '예산이 남아 있슴.', '반환되서 다시 받았다.',
             '포함하지 않되 별도로 정한다.', '색이 바램.', '가슴이 뛴다.', '결재를 받았다.']
    found = common_typos(lines)
    flagged = {f['line'] for f in found}
    assert flagged == {0, 1, 2, 3}
    assert sum(f['line'] == 1 for f in found) == 2
    assert all(f['type'] == '문장' and f['quote'] for f in found)


def test_review_mode_option_and_default():
    assert ReviewOptions(model='m').mode == 'fast'
    assert Settings(_env_file=None).review_mode == 'fast' and Settings(_env_file=None).fast_review_minutes == 25
    with pytest.raises(ValueError): ReviewOptions(model='m', mode='turbo')

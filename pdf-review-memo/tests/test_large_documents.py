import json
import re

import pymupdf as fitz
import pytest

from app.config import ReviewOptions, Settings
from app.engine import review
from app.legacy import prompts
from app.llm import LLMClient
from app.models import ReviewDocument
from app.numeric_context import review_context
from app.pdf_output import build_sidebar_pdf
from conftest import make_pdf
from test_numeric_context import prepare
from test_table_audit import make_table


class EmptyModel:
    calls = cached = failed = 0

    def ask(self, task, user, schema, expected_ids=None, max_tokens=None):
        self.calls += 1
        if 'findings' in schema['properties']:
            return {'findings': []}
        return {'results': []}


def test_findings_default_is_unlimited_and_has_no_5000_configuration_ceiling(monkeypatch):
    monkeypatch.delenv('MAX_FINDINGS', raising=False)
    settings = Settings(_env_file=None)
    assert settings.max_findings == settings.public()['max_findings'] == 0
    assert Settings(_env_file=None, max_findings=10000).max_findings == 10000
    with pytest.raises(ValueError):
        Settings(_env_file=None, max_findings=-1)


def test_over_1000_real_rule_findings_survive_review_and_pdf_export(tmp_path):
    count = 1205
    document = ReviewDocument(['계획이 잘 됬다.'] * count, 'hwpx')
    received = []
    findings, report = review(document, EmptyModel(), ReviewOptions(model='test', mode='full'),
                              on_finding=lambda f: received.append(f.id))
    assert len(findings) == len(received) == count
    assert [f.line for f in findings] == list(range(count))
    assert findings[-1].id == 'M1205'
    assert not any('의견 수 제한' in warning for warning in report['warnings'])
    assert report['coverage']['text_completed'] == report['coverage']['text_batches']
    source = make_pdf(tmp_path / 'source.pdf', ['계획이 잘 됬다.'])
    result = tmp_path / 'review.pdf'
    layout = build_sidebar_pdf(source, result, findings, '대량 의견 시험')
    assert [memo for page in layout for memo in page['memo_ids']] == received
    with fitz.open(result) as output:
        ids = set(re.findall(r'\bM\d+\b', '\n'.join(page.get_text() for page in output)))
    assert ids == set(received)
    assert all(f.output_page is not None for f in findings)


def test_explicit_optional_finding_limit_still_marks_unreviewed_remainder():
    findings, report = review(ReviewDocument(['계획이 잘 됬다.'] * 30, 'hwpx'), EmptyModel(),
                              ReviewOptions(model='test'), max_findings=10)
    assert len(findings) == 10
    assert any('의견 수 제한' in warning for warning in report['warnings'])


def test_single_llm_batch_can_report_more_than_eight_distinct_issues():
    count = 17
    lines = [f'검토문구{i}입니다.' for i in range(count)]

    class ReportingModel(EmptyModel):
        def ask(self, task, user, schema, expected_ids=None, max_tokens=None):
            value = {'findings': [
                {'confidence': '높음', 'type': '문장', 'line': i+1, 'quote': f'검토문구{i}',
                 'problem': '표기를 확인해야 합니다.', 'suggestion': '원문의 표현을 확인해 주세요.'}
                for i in range(count)]}
            return LLMClient.validate(value, schema)

    findings, _ = review(ReviewDocument(lines, 'hwpx'), ReportingModel(), ReviewOptions(model='test'))
    assert len(findings) == count
    assert '많아야 8건' not in prompts.text_review(list(enumerate(lines)))
    assert '많아야 6건' not in prompts.consistency(list(enumerate(lines)))


def test_full_large_table_and_all_numeric_notes_reach_model_and_large_sum_is_recomputed():
    count = 400
    table = make_table([['항목', '금액']] + [[f'항목{i}', '1'] for i in range(count)] + [['합계', '399']], unit='천원')
    notes = [f'항목{i}의 단위: 천원' for i in range(45)]
    document, candidates = prepare([table], notes + ['합계 399'])
    components = [f't.r{i}.c1' for i in range(1, count+1)]
    target = f't.r{count+1}.c1'
    requests = []

    class Resolver:
        def ask(self, task, user, schema, expected_ids=None, max_tokens=None):
            data = json.loads(user.split('\nDATA:\n', 1)[1])
            requests.append(data)
            result = {'results': [
                {'id': q['id'], 'decision': 'use_relation', 'explanation': '각 항목을 모두 합산합니다.',
                 'evidence_quote': '단위: 천원', 'target_cell_id': target,
                 'component_cell_ids': components, 'operation': 'sum',
                 'unit_overrides': [{'cell_id': cell_id, 'unit': '천원'} for cell_id in components]}
                for q in data['questions']]}
            return LLMClient.validate(result, schema, expected_ids)

    findings, logs, warnings = review_context(document, candidates, Resolver())
    assert requests and not warnings
    assert all(request['tables'][0]['cells'] == table['cells'] for request in requests)
    assert all(request['document_numeric_notes'] == notes for request in requests)
    assert len(requests[0]['tables'][0]['cells']) == 804
    assert target in {cell['id'] for cell in requests[0]['tables'][0]['cells']}
    assert all(log['status'] == 'reviewed' for log in logs)
    relation = next(r for r in document.numeric_audit['relations'] if r.get('resolved_question'))
    assert relation['component_cell_ids'] == components
    assert relation['calculated'] == '400000' and relation['reported'] == '399000'
    assert findings and findings[0]['verification'] == 'program_verified_after_llm'


def test_nested_context_includes_all_cells_of_large_parent_and_child():
    parent = make_table([[f'항목{i}', '1'] for i in range(401)], table_id='outer')
    child = make_table([[f'내역{i}', '1'] for i in range(402)], table_id='inner',
                       parent_table_id='outer', parent_cell_id='outer.r400.c0')
    audit = {'tables': [{'id': 'inner', 'unresolved': ['중첩 표 관계 확인'], 'relation_ids': []}],
             'relations': [], 'summary': {}}
    document = ReviewDocument(['내역 확인'], 'hwpx', tables=[parent, child], numeric_audit=audit)
    requests = []

    class Resolver:
        def ask(self, task, user, schema, expected_ids=None, max_tokens=None):
            data = json.loads(user.split('\nDATA:\n', 1)[1])
            requests.append(data)
            return {'results': [{'id': q['id'], 'decision': 'needs_author', 'explanation': '작성자 확인이 필요합니다.',
                                 'evidence_quote': '', 'target_cell_id': '', 'component_cell_ids': [],
                                 'operation': 'sum', 'unit_overrides': []} for q in data['questions']]}

    _, logs, warnings = review_context(document, [], Resolver())
    assert not warnings and len(logs) == 1
    tables = {table['table_id']: table for table in requests[0]['tables']}
    assert tables['outer']['cells'] == parent['cells']
    assert tables['inner']['cells'] == child['cells']

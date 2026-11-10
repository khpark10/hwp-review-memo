import json

from app.models import ReviewDocument
from app.numeric_context import review_context
from app.table_audit import audit_tables
from test_table_audit import make_table


class Resolver:
    def __init__(self,choose): self.choose=choose
    def ask(self,task,user,schema,expected_ids=None,max_tokens=None):
        data=json.loads(user.split('\nDATA:\n',1)[1])
        return {'results':[{'id':q['id'],'decision':'needs_author','explanation':'범위를 확인해야 합니다.',
            'evidence_quote':'','target_cell_id':'','component_cell_ids':[],'operation':'sum','unit_overrides':[],
            **self.choose(q)} for q in data['questions']]}


def prepare(tables,lines=None):
    document=ReviewDocument(lines or ['합계'],'hwpx',tables=tables)
    candidates,audit=audit_tables(document)
    document.numeric_audit=audit
    for i,c in enumerate(candidates,1):c['id']=i
    return document,candidates


def test_llm_resolves_nested_budget_mapping_and_host_recomputes():
    parent=make_table([['사업','요구액','검토액','내역'],['사업가','100','90','']],table_id='outer',unit='천원')
    child=make_table([['항목','금액'],['A','40'],['B','60'],['합계','100']],table_id='inner',
                     parent_table_id='outer',parent_cell_id='outer.r1.c3')
    document,candidates=prepare([parent,child],['사업가 | 요구액 100 | 검토액 90','합계 | 100'])
    def choose(q):
        if q['category']=='table_scope': return {'decision':'use_relation','explanation':'안쪽 산출내역은 바깥 요구액에 대응합니다.',
            'target_cell_id':'outer.r1.c1','component_cell_ids':['inner.r3.c1'],'operation':'compare'}
        return {}
    found,logs,warnings=review_context(document,candidates,Resolver(choose))
    assert not warnings and document.numeric_audit['summary']['tables_partial']==0
    resolved=[r for r in document.numeric_audit['relations'] if r.get('resolved_question')]
    assert resolved[0]['calculated']=='100000' and resolved[0]['state']=='pass'
    assert not found


def test_llm_can_select_review_amount_but_cannot_supply_math_result():
    parent=make_table([['사업','요구액','검토액','내역'],['사업가','100','90','']],table_id='outer',unit='천원')
    child=make_table([['항목','금액'],['A','40'],['B','60'],['합계','100']],table_id='inner',
                     parent_table_id='outer',parent_cell_id='outer.r1.c3')
    document,candidates=prepare([parent,child])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'안쪽 합계는 검토액에 대응합니다.',
        'target_cell_id':'outer.r1.c2','component_cell_ids':['inner.r3.c1'],'operation':'compare'})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert not warnings and any('100천원' in c['fact'] and '90' in c['fact'] for c in found)
    assert any(c['verification']=='program_verified_after_llm' for c in found)


def test_llm_unit_interpretation_requires_source_evidence():
    table=make_table([['항목','금액'],['A','100천원'],['B','0.9백만원'],['합계','1000']])
    document,candidates=prepare([table],['아래 표 단위: 천원','합계 1000'])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'표 앞에 천원 단위가 명시되어 있습니다.',
        'evidence_quote':'단위: 천원','target_cell_id':'t.r3.c1','component_cell_ids':['t.r1.c1','t.r2.c1'],
        'unit_overrides':[{'cell_id':'t.r3.c1','unit':'천원'}]})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert not warnings and not found and document.numeric_audit['summary']['tables_partial']==0


def test_fabricated_cell_ids_rejected_and_issue_retained():
    document,candidates=prepare([make_table([['항목','금액'],['A','40'],['B','60'],['합계','999']])])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'셀 선택',
        'target_cell_id':'t.r3.c1','component_cell_ids':['made-up'],'operation':'sum'})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert warnings and found and logs[0]['status']=='unreviewed'


def test_rounding_only_excluded_with_real_document_note():
    table=make_table([['항목','금액(백만원)'],['A','0.1'],['B','0.2'],['합계','0.4']])
    document,candidates=prepare([table],['각 금액은 원 단위에서 반올림했습니다.'])
    resolver=Resolver(lambda q:{'decision':'rounding_explained','explanation':'명시된 반올림 기준의 허용 범위입니다.',
        'evidence_quote':'각 금액은 원 단위에서 반올림했습니다.'})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert not warnings and not found and document.numeric_audit['summary']['context_explained']==1


def test_guessing_rounding_without_evidence_keeps_memo():
    document,candidates=prepare([make_table([['항목','금액(백만원)'],['A','0.1'],['B','0.2'],['합계','0.4']])])
    resolver=Resolver(lambda q:{'decision':'rounding_explained','explanation':'반올림 같아 보입니다.'})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert warnings and found


def test_llm_selects_parenthetical_subamount_without_inventing_value():
    table=make_table([['항목','총액(시비)'],['A','40(10)'],['B','60(20)'],['합계','100(30)']])
    document,candidates=prepare([table],['총액(시비): 괄호 안은 시비입니다.'])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'괄호 안 시비끼리 합산합니다.',
        'evidence_quote':'괄호 안은 시비입니다.','target_cell_id':'t.r3.c1','component_cell_ids':['t.r1.c1','t.r2.c1'],
        'value_selectors':[{'cell_id':f't.r{r}.c1','part':'parenthetical'} for r in (1,2,3)]})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert not warnings and not found
    assert any(r.get('calculated')=='30' for r in document.numeric_audit['relations'])


def test_llm_dash_zero_requires_explicit_semantic_choice():
    table=make_table([['항목','금액'],['A','40'],['B','-'],['합계','40']])
    document,candidates=prepare([table],['없는 금액은 -로 표시합니다.'])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'표의 대시는 금액 없음입니다.',
        'evidence_quote':'없는 금액은 -로 표시합니다.','target_cell_id':'t.r3.c1','component_cell_ids':['t.r1.c1','t.r2.c1'],
        'value_selectors':[{'cell_id':'t.r2.c1','part':'dash_zero'}]})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert not warnings and not found


def test_llm_cannot_change_an_explicit_currency_unit():
    document,candidates=prepare([make_table([['항목','금액'],['A','40천원'],['B','60천원'],['합계','999천원']])],['단위: 백만원'])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'단위 해석',
        'evidence_quote':'단위: 백만원','target_cell_id':'t.r3.c1','component_cell_ids':['t.r1.c1','t.r2.c1'],
        'unit_overrides':[{'cell_id':'t.r3.c1','unit':'백만원'}]})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert warnings and found and logs[0]['status']=='unreviewed'


def test_llm_nested_mapping_cannot_take_another_business_amount():
    parent=make_table([['사업','요구액','검토액','내역'],['사업가','100','90',''],['사업나','200','180','']],table_id='outer',unit='천원')
    child=make_table([['항목','금액'],['A','40'],['B','60'],['합계','100']],table_id='inner',
                     parent_table_id='outer',parent_cell_id='outer.r1.c3')
    document,candidates=prepare([parent,child])
    resolver=Resolver(lambda q:{'decision':'use_relation','explanation':'금액 비교',
        'target_cell_id':'outer.r2.c1','component_cell_ids':['inner.r3.c1'],'operation':'compare'})
    found,logs,warnings=review_context(document,candidates,resolver)
    assert warnings and found and any('다른 사업' in w for w in warnings)

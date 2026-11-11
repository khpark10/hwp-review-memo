from decimal import Decimal
from pathlib import Path

import pytest

from app.config import ReviewOptions,Settings
from app.engine import review
from app.legacy import rules
from app.llm import LLMClient,LLMError
from app.models import ReviewDocument
from app.numeric import candidates
from app.numeric_math import decimal_eval,formula_facts


@pytest.mark.parametrize('expression,expected',[
    ('100천원 × 2 = 0천원','200.0'),('100 × 2 = 201','200.0'),
    ('0.1 × 2 = 0.8','0.2'),('100 × (2 + 3) = 900','500.0')])
def test_numeric_audit_regressions(expression,expected):
    result=formula_facts([expression])
    assert result and Decimal(result[0]['calculated'])==Decimal(expected)


@pytest.mark.parametrize('think,expect_escalation',[('off',False),('low',True)])
def test_reasoning_budget_escalates_when_truncated(tmp_path,think,expect_escalation):
    """추론 단계에서 출력이 잘리면 상한을 늘려 다시 묻는다."""
    from app.llm import Truncated

    settings=Settings(_env_file=None,llm_server='http://127.0.0.1:1',llm_think=think,llm_retries=0,testing=True)
    options=ReviewOptions(model='m',think=think)
    client=LLMClient(settings,options,tmp_path)
    ceilings=[]
    def fake_post(user,schema,budget):
        ceilings.append(budget)
        if len(ceilings)==1: raise Truncated('잘림')
        return '{}',None
    client.backend='openai'
    client.detect=lambda: None
    client._post=fake_post
    if expect_escalation:
        assert client.request('u',{})==('{}',None)
        assert len(ceilings)==2 and ceilings[1]>ceilings[0]
    else:
        # 생각 단계를 끄면 늘릴 여지가 없으므로 바로 실패한다.
        with pytest.raises(LLMError): client.request('u',{})
        assert len(ceilings)==1
    client.close()


def test_percent_formula_compares_in_percent_units():
    assert not formula_facts(['932/3,000=31.1%'])
    assert not formula_facts(['120/200 = 60%'])
    result=formula_facts(['120/200 = 70%'])
    assert len(result)==1 and Decimal(result[0]['calculated'])==Decimal('60')
    assert '60.00%' in result[0]['fact']


def test_zero_division_does_not_abort_remaining_equations():
    result=formula_facts(['100 ÷ 0 = 2','100천원 × 2 = 300천원'])
    assert len(result)==2 and result[0]['invalid'] and Decimal(result[1]['calculated'])==Decimal(200)


def test_arithmetic_limits_and_rounding():
    assert decimal_eval('0.1+0.2')==Decimal('.3')
    assert not formula_facts(['100 × 2 = 200'])
    assert '허용 오차' in formula_facts(['100 × 2 ≒ 201'])[0]['fact']
    with pytest.raises(ValueError): decimal_eval('__import__("os")')
    with pytest.raises(ValueError): decimal_eval('2**100')
    assert formula_facts(['12345678901234567890 × 2 = 24691357802469135781'])


def test_flat_total_table_and_count_off_by_one():
    rows=[['항목','수량'],['합계','11'],['A','5'],['B','5']]
    cells=[{'row':r,'col':c,'text':v,'id':f't.r{r}.c{c}'} for r,row in enumerate(rows) for c,v in enumerate(row)]
    doc=ReviewDocument(['항목 | 수량','합계 | 11','A | 5','B | 5'],'hwpx',tables=[{'id':'t','cells':cells}])
    found,warnings,relations=candidates(doc)
    assert relations and any('10' in c['fact'] and '11' in c['fact'] for c in found)


def test_total_amount_normalization():
    lines=['公원 정비사업','○ 총사업비 : 1,000백만원','사업계획 검토의견서','○ 총사업비 : 1000백만원']
    assert rules.field_pairs(lines,0,4,2)[1]==[]
    lines[1]='○ 총사업비 : 100.5백만원'
    lines[3]='○ 총사업비 : 100.7백만원'
    assert '100.7백만원' in rules.field_pairs(lines,0,4,2)[1][0]['text']


def test_missing_numeric_id_is_partial_and_not_silent(mock_llm,tmp_path,monkeypatch):
    url,state=mock_llm
    state['bad_numeric']=True
    settings=Settings(llm_server=url,llm_backend='openai',llm_retries=0)
    options=ReviewOptions(model='deepseek-v4.1-flash',backend='openai')
    client=LLMClient(settings,options,tmp_path)
    # Ambiguous semantic candidates still require a complete model response.
    monkeypatch.setattr('app.engine.candidates',lambda document: ([{'id':1,'line':0,'quote':'100천원',
        'fact':'표 사이 대응 관계 확인','decision_required':True}],[],0))
    found,report=review(ReviewDocument(['100천원 × 2 = 300천원'],'hwpx'),client,options)
    client.close()
    assert report['warnings'] and report['numeric_decisions'][0]['status']=='unreviewed'
    assert report['coverage']['numeric_decided']==0


def test_model_cannot_veto_program_verified_amount(mock_llm,tmp_path):
    url,state=mock_llm
    state['bad_numeric']=True
    options=ReviewOptions(model='deepseek-v4.1-flash',backend='openai')
    client=LLMClient(Settings(llm_server=url,llm_retries=0),options,tmp_path)
    found,report=review(ReviewDocument(['100천원 × 2 = 300천원'],'hwpx'),client,options)
    client.close()
    assert any(f.verification=='program_verified' and '200.00' in f.comment for f in found)
    assert report['coverage']['numeric_program_verified']==1


def test_program_numeric_fact_not_invented_model_math(mock_llm,tmp_path):
    url,_=mock_llm
    settings=Settings(llm_server=url,llm_retries=0)
    options=ReviewOptions(model='deepseek-v4.1-flash',backend='openai')
    client=LLMClient(settings,options,tmp_path)
    found,report=review(ReviewDocument(['100천원 × 2 = 300천원'],'hwpx'),client,options)
    client.close()
    assert any('200.00' in f.comment for f in found)
    assert report['coverage']['numeric_decided']==1


def test_schema_validation_and_safe_cache(mock_llm,tmp_path):
    url,state=mock_llm
    settings=Settings(llm_server=url,llm_retries=0)
    options=ReviewOptions(model='deepseek-v4.1-flash',backend='openai')
    client=LLMClient(settings,options,tmp_path)
    schema={'type':'object','required':['findings'],'properties':{'findings':{'type':'array'}}}
    state['bad_findings']=True
    with pytest.raises(LLMError): client.ask('test','test',schema)
    state['bad_findings']=False
    assert client.ask('test','test',schema)=={'findings':[]}
    count=state['requests']
    assert client.ask('test','test',schema)=={'findings':[]}
    assert state['requests']==count
    client.close()


def test_duplicate_and_missing_ids_rejected():
    schema={'type':'object','properties':{'results':{'type':'array'}}}
    for ids in ([1],[1,1],[1,3]):
        with pytest.raises(ValueError): LLMClient.validate({'results':[{'id':i} for i in ids]},schema,[1,2])

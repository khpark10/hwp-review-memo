from decimal import Decimal

import pytest

from app.documents import structured_hwpx_tables
from app.models import ReviewDocument
from app.table_audit import amount,audit_tables


def make_table(rows,table_id='t',unit='',spans=None,**extra):
    spans=spans or {}
    cells=[]
    for r,row in enumerate(rows):
        for c,text in enumerate(row):
            if text is None: continue
            rs,cs=spans.get((r,c),(1,1))
            cells.append({'id':f'{table_id}.r{r}.c{c}','row':r,'col':c,'text':str(text),
                          'row_span':rs,'col_span':cs})
    return {'id':table_id,'cells':cells,'context':'단위: '+unit if unit else '',**extra}


def run_table(table):
    lines=[' | '.join(c['text'] for c in table['cells'] if c['row']==r) for r in sorted({c['row'] for c in table['cells']})]
    return audit_tables(ReviewDocument(lines,'hwpx',tables=[table]))


@pytest.mark.parametrize('total_first',[True,False])
def test_flat_total_top_or_bottom(total_first):
    rows=[['항목','금액'],*([['합계','100'],['A','40'],['B','60']] if total_first else [['A','40'],['B','60'],['합계','100']])]
    candidates,audit=run_table(make_table(rows,unit='천원'))
    assert not candidates and audit['summary']['pass']==1


@pytest.mark.parametrize('value',['0','101','99'])
def test_total_off_by_one_and_zero_never_disappears(value):
    candidates,audit=run_table(make_table([['항목','금액'],['합계',value],['A','40'],['B','60']],unit='천원'))
    assert audit['summary']['mismatch']==1 and candidates
    assert candidates[0]['decision_required'] is False


def test_subtotals_first_grand_total_does_not_double_count():
    rows=[['항목','금액'],['총계','200'],['소계','60'],['A1','40'],['A2','20'],['소계','140'],['B1','80'],['B2','60']]
    candidates,audit=run_table(make_table(rows))
    assert not candidates and audit['summary']['pass']==3,audit
    grand=next(r for r in audit['relations'] if r['target_cell_id']=='t.r1.c1')
    assert grand['component_cell_ids']==['t.r2.c1','t.r5.c1']


def test_subtotals_last_grand_total_does_not_double_count():
    rows=[['항목','금액'],['A1','40'],['A2','20'],['소계','60'],['B1','80'],['B2','60'],['소계','140'],['총계','200']]
    candidates,audit=run_table(make_table(rows))
    assert not candidates and audit['summary']['pass']==3,audit


def test_merged_group_subtotals():
    rows=[['구분','항목','금액'],['인건비','소계','60'],[None,'급여','40'],[None,'수당','20'],
          ['운영비','소계','140'],[None,'임차료','80'],[None,'수용비','60'],['총계','','200']]
    candidates,audit=run_table(make_table(rows,spans={(1,0):(3,1),(4,0):(3,1)}))
    assert not candidates and audit['summary']['pass']==3,audit


@pytest.mark.parametrize('last',[False,True])
def test_horizontal_total_on_either_side(last):
    rows=[['항목','A','B','계'],['사업','40','60','100']] if last else [['항목','계','A','B'],['사업','100','40','60']]
    candidates,audit=run_table(make_table(rows))
    assert not candidates and audit['summary']['pass']==1,audit


def test_year_headers_and_independent_merged_column_groups():
    rows=[['사업','2026',None,None,'2027',None,None],[None,'계','A','B','계','A','B'],['사업가','100','40','60','200','90','110']]
    table=make_table(rows,spans={(0,0):(2,1),(0,1):(1,3),(0,4):(1,3)})
    candidates,audit=run_table(table)
    assert not candidates and audit['summary']['pass']==2,audit


def test_amount_that_looks_like_a_year_is_data():
    candidates,audit=run_table(make_table([['항목','금액'],['A','2026'],['B','1'],['합계','2027']]))
    assert not candidates and audit['summary']['pass']==1,audit


def test_funding_nested_column_totals_not_double_counted():
    rows=[['사업','총사업비','기투자','소요액',None,None,'향후투자'],[None,None,None,'계','확보','미확보',None],
          ['사업가','500','100','300','200','100','100']]
    spans={(0,0):(2,1),(0,1):(2,1),(0,2):(2,1),(0,3):(1,3),(0,6):(2,1)}
    candidates,audit=run_table(make_table(rows,spans=spans,unit='백만원'))
    assert not candidates and audit['summary']['pass']==2,audit


def test_currency_normalization():
    rows=[['항목','금액'],['A','100천원'],['B','0.9백만원'],['합계','1백만원']]
    candidates,audit=run_table(make_table(rows))
    assert not candidates and audit['summary']['pass']==1,audit


def test_unknown_unit_is_not_silently_guessed():
    rows=[['항목','금액'],['A','100천원'],['B','0.9백만원'],['합계','1000']]
    candidates,audit=run_table(make_table(rows))
    assert audit['summary']['unsupported']==1 and audit['summary']['tables_partial']==1
    assert any(c['verification']=='needs_confirmation' for c in candidates)


def test_integer_quantity_difference_is_exact():
    candidates,audit=run_table(make_table([['항목','인원(명)'],['A','5'],['B','5'],['합계','11']]))
    relation=audit['relations'][0]
    assert relation['state']=='mismatch' and not relation['rounding_possible']


def test_decimal_rounding_difference_is_visible():
    candidates,audit=run_table(make_table([['항목','금액(백만원)'],['A','0.1'],['B','0.2'],['합계','0.4']]))
    assert candidates and audit['relations'][0]['rounding_possible']
    assert '자동 제외하지 않았습니다' in candidates[0]['fact']


def test_negative_and_triangle_amounts():
    assert amount('△1,000천원').value==Decimal(-1000000)
    candidates,audit=run_table(make_table([['항목','금액'],['A','100'],['B','△20'],['합계','80']]))
    assert not candidates and audit['summary']['pass']==1,audit


@pytest.mark.parametrize('missing',['','-','—'])
def test_missing_component_is_not_zero_or_normal(missing):
    candidates,audit=run_table(make_table([['항목','금액'],['A','40'],['B',missing],['합계','40']]))
    assert candidates and audit['summary']['unsupported']==1


def test_blank_total_is_explicit_issue():
    candidates,audit=run_table(make_table([['항목','금액'],['A','40'],['B','60'],['합계','']]))
    assert candidates and audit['summary']['missing_total']==1


def test_ratio_each_row_and_percentage_sum():
    candidates,audit=run_table(make_table([['항목','금액(천원)','구성비(%)'],['합계','1000','100'],['A','400','40'],['B','600','70']]))
    assert audit['summary']['mismatch']>=2
    assert any('구성비 검산' in c['fact'] for c in candidates)


def test_composition_without_explicit_total_checks_100():
    candidates,audit=run_table(make_table([['항목','구성비(%)'],['A','40'],['B','50']]))
    assert candidates and '90%' in candidates[0]['fact'] and audit['summary']['mismatch']==1


def test_growth_rate_recalculation():
    candidates,audit=run_table(make_table([['사업','2026년 금액(천원)','2027년 금액(천원)','증감률(%)'],['A','100','120','30']]))
    assert candidates and any(c['kind']=='증감률 검산' and c['calculated']=='20' for c in audit['relations'])


def test_nested_total_compares_outer_amount_with_unit_conversion():
    parent=make_table([['사업','사업비(백만원)','내역'],['사업가','2','']],table_id='outer')
    child=make_table([['항목','금액'],['A','500'],['B','500'],['합계','1000']],table_id='inner',unit='천원',
                     parent_table_id='outer',parent_cell_id='outer.r1.c2')
    candidates,audit=audit_tables(ReviewDocument(['사업가 | 2','합계 | 1000'],'hwpx',tables=[parent,child]))
    nested=[r for r in audit['relations'] if '바깥' in r['kind']]
    assert len(nested)==1 and nested[0]['state']=='mismatch',audit
    assert nested[0]['calculated']=='1000000' and nested[0]['reported']=='2000000'


def test_nested_ambiguous_amounts_are_explicitly_unresolved():
    parent=make_table([['사업','요구액','검토액','내역'],['사업가','100','90','']],table_id='outer',unit='천원')
    child=make_table([['항목','금액'],['A','40'],['B','60'],['합계','100']],table_id='inner',
                     parent_table_id='outer',parent_cell_id='outer.r1.c3')
    candidates,audit=audit_tables(ReviewDocument(['사업가 | 100 | 90','합계 | 100'],'hwpx',tables=[parent,child]))
    assert audit['summary']['tables_partial']==1 and any('대응' in c['fact'] for c in candidates)


# ── 합계가 내역 위에 오는 예산서 표(총계 → 묶음 행 → 내역 → 소계 → 내역) ──
TOP_ROWS=[['구 분',None,'27년(A)','26년(B)','증감(A-B)'],
          ['총 계',None,'4,214','3,520','694'],
          ['통합재정',None,'3,311','2,808','503'],
          ['','TOTA','2,450','2,797','△347'],
          [None,'KKK','861','11','850'],
          ['소계',None,'476','303','173'],
          ['','AAA','105','37','68'],
          [None,'BBB','371','266','105'],
          ['소계',None,'427','409','18'],
          ['','JJJ','427','409','18']]
TOP_SPANS={(0,0):(1,2),(1,0):(1,2),(2,0):(1,2),(3,0):(2,1),(5,0):(1,2),(6,0):(2,1),(8,0):(1,2),(9,0):(1,1)}


def top_table(changes=None):
    rows=[list(r) for r in TOP_ROWS]
    for (r,c),v in (changes or {}).items(): rows[r][c]=v
    return make_table(rows,unit='억원',spans=TOP_SPANS)


def test_totals_above_details_with_group_row_pass():
    candidates,audit=run_table(top_table())
    assert not candidates and audit['summary']['mismatch']==0,audit
    grand=next(r for r in audit['relations'] if r['target_cell_id']=='t.r1.c2')
    assert grand['component_cell_ids']==['t.r2.c2','t.r5.c2','t.r8.c2']
    group=next(r for r in audit['relations'] if r['target_cell_id']=='t.r2.c2')
    assert group['kind']=='묶음 행 검산' and group['component_cell_ids']==['t.r3.c2','t.r4.c2']


def test_totals_above_details_group_row_component_error():
    candidates,audit=run_table(top_table({(3,2):'2,540'}))
    bad={r['target_cell_id'] for r in audit['relations'] if r['state']=='mismatch'}
    assert bad=={'t.r2.c2','t.r3.c4'},bad


def test_difference_column_checked_per_row():
    candidates,audit=run_table(top_table({(6,4):'86',(5,4):'191',(1,4):'712'}))
    bad={r['target_cell_id'] for r in audit['relations'] if r['state']=='mismatch'}
    assert bad=={'t.r1.c4','t.r5.c4','t.r6.c4'},bad


def test_subtotals_first_grand_total_last_mixed_layout():
    rows=[['구분','항목','금액'],['인건비','소계','60'],[None,'급여','40'],[None,'수당','20'],
          ['운영비','소계','140'],[None,'임차료','80'],[None,'수용비','60'],['총계',None,'200']]
    candidates,audit=run_table(make_table(rows,spans={(1,0):(3,1),(4,0):(3,1),(7,0):(1,2)}))
    assert not candidates and audit['summary']['pass']==3,audit


def dash_diff_table(a_now='8'):
    rows=[['구분',None,'27년(A)','26년(B)','증감(A-B)'],['소계',None,'18','10','8'],
          ['','가사업',a_now,'8','-'],[None,'나사업','10','2','8']]
    return make_table(rows,unit='억원',spans={(0,0):(1,2),(1,0):(1,2),(2,0):(2,1)})


def test_dash_in_difference_is_zero_only_when_row_proves_it():
    candidates,audit=run_table(dash_diff_table())
    assert not candidates and audit['summary']['tables_partial']==0,audit
    sub=next(r for r in audit['relations'] if r['target_cell_id']=='t.r1.c4')
    assert sub['state']=='pass' and sub['dash_as_zero']==['t.r2.c4']


def test_dash_in_difference_stays_unresolved_when_row_differs():
    rows=dash_diff_table('9')
    candidates,audit=run_table(rows)
    assert audit['summary']['tables_partial']==1 and audit['summary']['unsupported']>=1
    assert not any(r.get('dash_as_zero') for r in audit['relations'])

import pymupdf as fitz

from app.models import Finding
from app.pdf_output import build_sidebar_pdf,locate_findings,render_source_pages
from conftest import make_pdf


def test_locations_and_visible_pdf_preserve_source(pdf,tmp_path):
    f=Finding('M0001','문장',1,'예정입니디','예정입니다로 수정해 주세요.','test')
    lines=['시민 디지털교육 운영계획','2027년 지역 주민 200명을 대상으로 교육을 운영할 예정입니디.']
    dimensions=locate_findings(pdf,[f],lines)
    assert f.page==1 and f.rects and dimensions
    result=tmp_path/'review.pdf'
    build_sidebar_pdf(pdf,result,[f],'샘플.hwpx')
    with fitz.open(pdf) as source,fitz.open(result) as output:
        assert '예정입니다로 수정해 주세요.' in output[0].get_text()
        for line in source[0].get_text().splitlines(): assert line in output[0].get_text()
        assert not list(output[0].annots() or [])
    render_source_pages(pdf,tmp_path/'pages',[f])
    assert (tmp_path/'pages/1.png').stat().st_size>1000


def test_many_and_long_memos_paginate_without_loss(pdf,tmp_path):
    found=[Finding(f'M{i:04}','수치',0,'교육',f'검토 의견 {i}. '+'긴 의견의 모든 내용을 확인합니다. '*50,'test',page=1,rects=[[40,90,60,105]]) for i in range(1,13)]
    result=tmp_path/'long.pdf'
    layout=build_sidebar_pdf(pdf,result,found,'긴 메모 시험')
    with fitz.open(result) as output:
        text='\n'.join(p.get_text() for p in output)
        assert len(output)>1
        for f in found: assert f.id in text and f.output_page
        assert sum(len(p['memo_ids']) for p in layout)>=len(found)


def test_ambiguous_quote_is_kept_in_appendix(tmp_path):
    source=make_pdf(tmp_path/'duplicate.pdf',['같은 문구입니다.','같은 문구입니다.'])
    f=Finding('M0001','문장',0,'같은 문구','두 곳 중 어디를 뜻하는지 확인해 주세요.','test')
    locate_findings(source,[f],['같은 문구입니다.'])
    assert f.page is None
    layout=build_sidebar_pdf(source,tmp_path/'appendix.pdf',[f],'중복')
    assert len(layout)==2 and layout[-1]['source_page'] is None and f.output_page==2


def test_no_findings_still_produces_downloadable_pdf(pdf,tmp_path):
    result=tmp_path/'empty.pdf'
    build_sidebar_pdf(pdf,result,[],'의견 없음')
    with fitz.open(result) as output: assert len(output)==1 and '등록된 검토 의견이 없습니다' in output[0].get_text()


def test_numeric_quote_does_not_match_inside_another_number(tmp_path):
    source=make_pdf(tmp_path/'numbers.pdf',['금액 2100천원','수량 0개'])
    wrong=Finding('M0001','수치',0,'100','계산값 확인','test')
    zero=Finding('M0002','수치',1,'0','수량 확인','test')
    locate_findings(source,[wrong,zero],['금액 100천원','수량 0개'])
    assert wrong.page is None and zero.page==1

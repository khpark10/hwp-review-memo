from zipfile import ZipFile
from lxml import etree

from app.documents import structured_hwpx_tables
from app.models import ReviewDocument
from app.odt import extract_odt,T,X
from app.table_audit import audit_tables

P='{http://www.hancom.co.kr/hwpml/2011/paragraph}'


def hwpx_table(rows):
    table=etree.Element(P+'tbl',rowCnt=str(len(rows)),colCnt=str(len(rows[0])))
    for r,row in enumerate(rows):
        tr=etree.SubElement(table,P+'tr')
        for c,value in enumerate(row):
            cell=etree.SubElement(tr,P+'tc')
            etree.SubElement(cell,P+'cellAddr',rowAddr=str(r),colAddr=str(c))
            etree.SubElement(cell,P+'cellSpan',rowSpan='1',colSpan='1')
            sub=etree.SubElement(cell,P+'subList')
            para=etree.SubElement(sub,P+'p')
            run=etree.SubElement(para,P+'run')
            if isinstance(value,etree._Element): run.append(value)
            else: etree.SubElement(run,P+'t').text=value
    return table


def test_hwpx_nested_table_parent_ids_and_local_unit(tmp_path):
    inner=hwpx_table([['항목','금액(천원)'],['A','400'],['B','600'],['합계','1000']])
    outer=hwpx_table([['사업','사업비(백만원)','산출내역'],['사업가','1',inner]])
    root=etree.Element(P+'sec')
    para=etree.SubElement(root,P+'p');run=etree.SubElement(para,P+'run');run.append(outer)
    path=tmp_path/'nested.hwpx'
    with ZipFile(path,'w') as archive: archive.writestr('Contents/section0.xml',etree.tostring(root))
    tables=structured_hwpx_tables(path)
    assert tables[1]['parent_table_id']=='s0.t0'
    assert tables[1]['parent_cell_id']=='s0.t0.r1.c2'
    candidates,audit=audit_tables(ReviewDocument(['사업가 1','합계 1000'],'hwpx',tables=tables))
    assert not candidates,audit
    assert any(r['kind'].startswith('바깥') and r['state']=='pass' for r in audit['relations'])


def odt_table(rows):
    table=etree.Element(T+'table')
    for row in rows:
        tr=etree.SubElement(table,T+'table-row')
        for value in row:
            cell=etree.SubElement(tr,T+'table-cell')
            if isinstance(value,etree._Element): cell.append(value)
            else: etree.SubElement(cell,X+'p').text=value
    return table


def test_hwp_odt_sidecar_retains_nested_tables(tmp_path):
    inner=odt_table([['항목','금액(천원)'],['A','400'],['B','600'],['합계','1000']])
    outer=odt_table([['사업','사업비(백만원)','산출내역'],['사업가','1',inner]])
    root=etree.Element('document');etree.SubElement(root,X+'p').text='사업 계획';root.append(outer)
    path=tmp_path/'source.odt'
    with ZipFile(path,'w') as archive: archive.writestr('content.xml',etree.tostring(root))
    document=extract_odt(path)
    assert document.tables[1]['parent_cell_id']=='o.t0.r1.c2'
    assert any('400' in line for line in document.lines)
    candidates,audit=audit_tables(document)
    assert not candidates and audit['summary']['pass']>=2,audit

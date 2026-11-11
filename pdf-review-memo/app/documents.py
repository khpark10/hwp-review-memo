from pathlib import Path
import json
import re
import shutil
import subprocess
import zipfile

from lxml import etree
import pymupdf as fitz

from .config import Settings
from .legacy import hwpx_doc
from .models import ReviewDocument

OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'


class DocumentError(ValueError):
    pass


def inspect_upload(path: Path, settings: Settings) -> str:
    with path.open('rb') as stream:
        head = stream.read(8)
    if head == OLE:
        return 'hwp'
    if head[:2] != b'PK':
        raise DocumentError('HWP/HWPX 파일 서명을 확인할 수 없습니다.')
    try:
        with zipfile.ZipFile(path) as z:
            members = z.infolist()
            if len(members) > 10000 or sum(v.file_size for v in members) > settings.max_zip_mb*1024**2:
                raise DocumentError('HWPX 압축 해제 크기 또는 항목 수 제한을 초과했습니다.')
            sections = [v for v in members if re.fullmatch(r'Contents/section\d+\.xml', v.filename)]
            if not sections:
                raise DocumentError('HWPX 본문 구역을 찾지 못했습니다.')
            for item in members:
                if item.flag_bits & 1:
                    raise DocumentError('암호화된 압축 문서는 지원하지 않습니다.')
            for section in sections:
                data = z.read(section)
                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
                    raise DocumentError('외부 엔티티 또는 DTD가 있는 XML은 지원하지 않습니다.')
                etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    except (zipfile.BadZipFile, etree.XMLSyntaxError, RuntimeError) as exc:
        raise DocumentError('손상되거나 지원하지 않는 HWPX 문서입니다.') from exc
    return 'hwpx'


def validate_pdf(output: Path, settings: Settings) -> None:
    try:
        with fitz.open(output) as doc:
            if doc.needs_pass or not 1 <= len(doc) <= settings.max_pages:
                raise DocumentError('암호가 있거나 페이지 수 제한을 초과한 PDF입니다.')
            if not any(page.get_text().strip() for page in doc):
                raise DocumentError('변환 PDF에서 텍스트를 읽을 수 없습니다. 이미지 전용 문서는 검토할 수 없습니다.')
    except (fitz.FileDataError, RuntimeError) as exc:
        raise DocumentError('유효한 PDF로 변환되지 않았습니다.') from exc


def convert(source: Path, work: Path, settings: Settings) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    output = work/'source.pdf'
    if output.exists():
        output.unlink()
    if settings.converter == 'hwp-com':
        from .hwp_com import ComError, convert as com_convert
        try:
            log = com_convert(source, output, work/'source.hwpx', settings.converter_timeout)
        except ComError as exc:
            raise DocumentError(str(exc)) from exc
        (work/'converter.log').write_text(log, 'utf-8')
        validate_pdf(output, settings)
        return output
    if settings.converter == 'command':
        try:
            values = json.loads(settings.converter_command)
            if not isinstance(values, list) or not values or not all(isinstance(v, str) for v in values):
                raise ValueError()
            argv = [v.replace('{input}', str(source.resolve())).replace('{output}', str(output.resolve())) for v in values]
        except ValueError as exc:
            raise DocumentError('CONVERTER_COMMAND는 {input}, {output}을 사용하는 JSON 명령 배열이어야 합니다.') from exc
    else:
        binary = shutil.which(settings.soffice_binary)
        if not binary:
            raise DocumentError('LibreOffice를 찾을 수 없습니다. Docker 이미지 또는 LibreOffice + H2Orestart를 설치하세요.')
        profile_path=(work/'lo-profile').resolve()
        (profile_path/'user').mkdir(parents=True,exist_ok=True)
        (profile_path/'user/registrymodifications.xcu').write_text(
            '<?xml version="1.0"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>', 'utf-8')
        profile = profile_path.as_uri()
        argv = [binary, f'-env:UserInstallation={profile}', '--headless', '--nologo', '--nodefault',
                '--nofirststartwizard', '--norestore', '--convert-to', 'pdf:writer_pdf_Export',
                '--outdir', str(work.resolve()), str(source.resolve())]
    try:
        result = subprocess.run(argv, cwd=work, capture_output=True, timeout=settings.converter_timeout,
                                check=False, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise DocumentError('문서 변환 시간이 초과되었습니다.') from exc
    except OSError as exc:
        raise DocumentError('문서 변환 명령을 실행할 수 없습니다.') from exc
    (work/'converter.log').write_bytes(result.stdout[-20000:]+b'\n'+result.stderr[-20000:])
    generated = work/(source.stem+'.pdf')
    if settings.converter == 'libreoffice' and generated.exists() and generated != output:
        generated.replace(output)
    if result.returncode or not output.is_file() or output.stat().st_size < 100:
        raise DocumentError('PDF 변환에 실패했습니다. H2Orestart 설치와 변환 로그를 확인하세요.')
    if settings.converter=='libreoffice' and source.suffix.lower()=='.hwp':
        odt_argv=[v if v!='pdf:writer_pdf_Export' else 'odt' for v in argv]
        try:
            odt_result=subprocess.run(odt_argv,cwd=work,capture_output=True,timeout=settings.converter_timeout,
                                      check=False,stdin=subprocess.DEVNULL)
            with (work/'converter.log').open('ab') as stream:
                stream.write(b'\nODT structural sidecar:\n'+odt_result.stdout[-10000:]+odt_result.stderr[-10000:])
        except (subprocess.TimeoutExpired,OSError): pass
    validate_pdf(output, settings)
    return output


def structured_hwpx_tables(path: Path) -> list[dict]:
    result = []
    raised_styles=set()
    with zipfile.ZipFile(path) as archive:
        if 'Contents/header.xml' in archive.namelist():
            header=etree.fromstring(archive.read('Contents/header.xml'),etree.XMLParser(resolve_entities=False,no_network=True))
            for style in header.iter(hwpx_doc.H+'charPr'):
                if any(etree.QName(child).localname in ('supscript','subscript') for child in style): raised_styles.add(style.get('id'))
    sections = hwpx_doc.read_sections(path)
    for section_no, root in enumerate(sections.roots):
        tables=list(root.iter(hwpx_doc.P+'tbl'))
        table_ids={tbl:f's{section_no}.t{i}' for i,tbl in enumerate(tables)}
        for table_no, tbl in enumerate(tables):
            parent=tbl.getparent()
            parent_cell=None
            while parent is not None:
                if parent.tag==hwpx_doc.P+'tc':
                    parent_cell=parent
                    break
                parent=parent.getparent()
            parent_table=parent_cell.getparent() if parent_cell is not None else None
            while parent_table is not None and parent_table.tag!=hwpx_doc.P+'tbl': parent_table=parent_table.getparent()
            parent_id=table_ids.get(parent_table)
            parent_address=parent_cell.find(hwpx_doc.P+'cellAddr') if parent_cell is not None else None
            parent_cell_id=(f"{parent_id}.r{parent_address.get('rowAddr')}.c{parent_address.get('colAddr')}"
                            if parent_id and parent_address is not None else None)
            # Read nearby paragraph text and enclosing cell text for declared units.
            context=[]
            owner=tbl
            while owner.getparent() is not None and owner.tag!=hwpx_doc.P+'p': owner=owner.getparent()
            context.append(hwpx_doc._para_line(owner) if owner.tag==hwpx_doc.P+'p' else '')
            sibling=owner.getprevious()
            for _ in range(3):
                if sibling is None: break
                if sibling.tag==hwpx_doc.P+'p': context.append(hwpx_doc._para_line(sibling))
                sibling=sibling.getprevious()
            cells = []
            for tr in tbl.findall(hwpx_doc.P+'tr'):
                for tc in tr.findall(hwpx_doc.P+'tc'):
                    address, span = tc.find(hwpx_doc.P+'cellAddr'), tc.find(hwpx_doc.P+'cellSpan')
                    if address is None:
                        continue
                    row, col = int(address.get('rowAddr', 0)), int(address.get('colAddr', 0))
                    cells.append({'row': row, 'col': col, 'row_span': int(span.get('rowSpan', 1)) if span is not None else 1,
                                  'col_span': int(span.get('colSpan', 1)) if span is not None else 1,
                                  'text': hwpx_doc._cell_text(tc),
                                  'equation': (any(True for _ in tc.iter(hwpx_doc.P+'equation')) or
                                               any(run.get('charPrIDRef') in raised_styles for run in tc.iter(hwpx_doc.P+'run'))),
                                  'id': f's{section_no}.t{table_no}.r{row}.c{col}'})
            result.append({'id': f's{section_no}.t{table_no}', 'cells': cells,
                           'parent_table_id':parent_id,'parent_cell_id':parent_cell_id,
                           'context':'\n'.join(context),'source':'hwpx'})
    return result


def extract_document(source: Path, kind: str, pdf: Path) -> ReviewDocument:
    warnings = ['그림·사진 속 글자와 수치는 OCR/비전 검토에 포함되지 않습니다.']
    if kind == 'hwpx':
        text=hwpx_doc.dump_with_tables(str(source))
        if not text.strip(): raise DocumentError('HWPX에서 검토할 본문을 읽지 못했습니다.')
        return ReviewDocument(text.splitlines(), kind, warnings,
                              structured_hwpx_tables(source))
    sidecar=pdf.with_suffix('.odt')
    hwpx=pdf.with_suffix('.hwpx')
    if hwpx.is_file():
        try:
            text=hwpx_doc.dump_with_tables(str(hwpx))
            if text.strip():
                warnings=warnings+['HWP는 한글이 만든 HWPX 사본에서 본문과 중첩·병합 표를 추출하고 변환 PDF와 대조했습니다.']
                return ReviewDocument(text.splitlines(),kind,warnings,structured_hwpx_tables(hwpx))
        except Exception:
            warnings.append('HWP의 HWPX 구조 사본을 읽지 못해 PDF 표 추출로 대체했습니다.')
    if sidecar.is_file():
        try:
            from .odt import extract_odt
            document=extract_odt(sidecar)
            document.warnings=warnings+['HWP는 LibreOffice의 ODT 중간문서에서 중첩·병합 표 구조를 추출하고 변환 PDF와 대조했습니다.']
            return document
        except Exception:
            warnings.append('HWP 중간문서의 표 구조를 읽지 못해 PDF 표 추출로 대체했습니다.')
    lines, tables = [], []
    with fitz.open(pdf) as doc:
        for pn, page in enumerate(doc):
            lines.extend(page.get_text(sort=True).splitlines())
            try:
                for tn, table in enumerate(page.find_tables().tables):
                    rows = table.extract()
                    if not rows:
                        continue
                    cells = [{'row': r, 'col': c, 'row_span': 1, 'col_span': 1, 'text': text or '',
                              'id': f'p{pn}.t{tn}.r{r}.c{c}'}
                             for r, row in enumerate(rows) for c, text in enumerate(row)]
                    y0=table.bbox[1]
                    context=page.get_textbox(fitz.Rect(0,max(0,y0-100),page.rect.width,y0))
                    tables.append({'id': f'p{pn}.t{tn}', 'cells': cells,'context':context,'source':'pdf','page':pn+1})
            except Exception:
                warnings.append(f'{pn+1}쪽의 표 구조 자동 추출을 완료하지 못했습니다.')
    warnings.append('HWP는 변환된 PDF의 텍스트·표로 검토했습니다. HWPX 원본 XML 기반 검산은 적용되지 않았습니다.')
    return ReviewDocument(lines, kind, warnings, tables)

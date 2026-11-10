import json
from pathlib import Path
import sys
import traceback

from .config import ReviewOptions, Settings
from .documents import convert, extract_document
from .engine import review
from .llm import LLMClient
from .pdf_output import build_sidebar_pdf, locate_findings, render_source_pages
from .store import Store


def run(job_id,settings=None):
    settings=settings or Settings()
    store=Store(settings.data_dir)
    job=store.get(job_id)
    if not job: raise ValueError('Job not found')
    directory=store.directory(job_id)
    work=directory/'work'
    work.mkdir(exist_ok=True)
    options=ReviewOptions(**job['options'])
    last_percent=3
    def progress(stage,message,percent=None):
        nonlocal last_percent
        if percent is not None: last_percent=max(last_percent,percent)
        store.update(job_id,status='running',stage=stage,message=message,progress=last_percent)
    client=None
    try:
        progress('converting','문서를 PDF로 변환하는 중',5)
        source=directory/('source.'+job['kind'])
        pdf=convert(source,work,settings)
        progress('extracting','본문과 표를 읽는 중',22)
        document=extract_document(source,job['kind'],pdf)
        (work/'full.txt').write_text('\n'.join(document.lines),'utf-8')
        client=LLMClient(settings,options,work,lambda stage,message: progress(stage,message))
        progress('reviewing','규칙과 수치를 검사하는 중',30)
        findings,report=review(document,client,options,progress,settings.max_findings)
        report['scope_notes']=document.warnings
        progress('locating','검토 의견의 PDF 위치를 확인하는 중',76)
        dimensions=locate_findings(pdf,findings,document.lines)
        unresolved=sum(f.page is None for f in findings)
        if unresolved: report['warnings'].append(f'{unresolved}건의 정확한 PDF 위치를 확정하지 못해 별도 의견 페이지에 수록했습니다.')
        partial=bool(report['warnings'])
        progress('rendering','옆 메모 PDF를 만드는 중',84)
        layout=build_sidebar_pdf(pdf,directory/'review.pdf',findings,job['filename'],partial,settings.review_font)
        render_source_pages(pdf,directory/'pages',findings)
        report.update({'filename':job['filename'],'options':options.model_dump(),'source_kind':job['kind'],
                       'pages':dimensions,'layout':layout,'findings':[f.dict() for f in findings],
                       'status':'partial' if partial else 'done'})
        temporary=directory/'result.tmp'
        temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
        temporary.replace(directory/'result.json')
        store.update(job_id,status=report['status'],stage=report['status'],progress=100,
                     message=f"검토 의견 {len(findings)}건"+(' · 일부 검토 미완료' if partial else ' · 완료'))
    except Exception as exc:
        traceback.print_exc()
        message=str(exc)[:500]
        if settings.llm_api_key: message=message.replace(settings.llm_api_key,'[redacted]')
        store.update(job_id,status='failed',stage='failed',error=message,message=message or '문서 검토에 실패했습니다.')
        return False
    finally:
        if client: client.close()
    return True


if __name__=='__main__':
    sys.exit(0 if run(sys.argv[1]) else 1)

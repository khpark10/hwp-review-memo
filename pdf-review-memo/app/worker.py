import json
from pathlib import Path
import sys
import traceback

from .config import ReviewOptions, Settings
from .documents import convert, extract_document
from .engine import review
from .events import EventLog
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
    connection_path = directory/'llm-connection.json'
    if connection_path.is_file():
        connection = json.loads(connection_path.read_text('utf-8'))
        settings = settings.model_copy(update={'llm_server': connection['server'],
                                              'llm_api_key': connection['api_key']})
    journal=EventLog(directory/'events.jsonl')
    last_percent=3
    def progress(stage,message,percent=None):
        nonlocal last_percent
        if percent is not None: last_percent=max(last_percent,percent)
        store.update(job_id,status='running',stage=stage,message=message,progress=last_percent)
        journal.emit('stage',stage=stage,message=message,percent=last_percent)
    client=None
    try:
        fast=options.mode=='fast'
        # 빠른 검토의 제한 시간은 변환을 포함한 작업 시작부터 센다. 이후 위치 확인·PDF 작성만 남는다.
        limit=settings.fast_review_minutes*60 if fast else None
        journal.emit('run',filename=job['filename'],source_kind=job['kind'],model=options.model,
                     backend=options.backend,server=settings.llm_server,think=options.think,converter=settings.converter,
                     mode=options.mode,time_limit_seconds=limit,concurrency=settings.llm_concurrency,
                     job_timeout_seconds=settings.job_timeout or None,llm_timeout_seconds=settings.llm_timeout or None)
        progress('converting','문서를 PDF로 변환하는 중',5)
        source=directory/('source.'+job['kind'])
        pdf=convert(source,work,settings)
        progress('extracting','본문과 표를 읽는 중',22)
        document=extract_document(source,job['kind'],pdf)
        (work/'full.txt').write_text('\n'.join(document.lines),'utf-8')
        client=LLMClient(settings,options,work,lambda stage,message: progress(stage,message),journal)
        if limit: client.deadline=journal.started+limit
        progress('reviewing','규칙과 수치를 검사하는 중',30)
        journal.emit('document',lines=len(document.lines),tables=len(document.tables),
                     warnings=list(document.warnings))
        def note_finding(finding):
            journal.emit('finding',id=finding.id,memo_kind=finding.kind,line=finding.line,
                         quote=finding.quote[:200],comment=finding.comment[:400],source=finding.source,
                         count=1)
        findings,report=review(document,client,options,progress,settings.max_findings,note_finding,
                               concurrency=settings.llm_concurrency)
        journal.emit('findings',count=len(findings),warnings=list(report['warnings']),
                     coverage=report['coverage'])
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
        journal.emit('end',status=report['status'],findings=len(findings),partial=partial,
                     warnings=list(report['warnings']))
    except Exception as exc:
        traceback.print_exc()
        message=str(exc)[:500]
        if settings.llm_api_key: message=message.replace(settings.llm_api_key,'[redacted]')
        store.update(job_id,status='failed',stage='failed',error=message,message=message or '문서 검토에 실패했습니다.')
        journal.emit('end',status='failed',error=message)
        return False
    finally:
        if client: client.close()
        journal.close()
    return True


if __name__=='__main__':
    sys.exit(0 if run(sys.argv[1]) else 1)

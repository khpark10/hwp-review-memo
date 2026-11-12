from contextlib import asynccontextmanager
import json
from pathlib import Path
import shutil
from urllib.parse import urlsplit
import uuid

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .auth import Sessions
from .accounts import AccountAuth
from .config import LLMConnection, LLMPreferences, ReviewOptions, Settings
from . import connections
from .documents import DocumentError, inspect_upload
from .events import read_events, summarize
from .version import version_info
from .llm import models
from .manager import JobManager
from .store import TERMINAL, Store
from .text_review import TextReviewBusy, TextReviewRequest, TextReviewService

STATIC=Path(__file__).parent/'static'
COOKIE='review_session'


class BodyLimit:
    def __init__(self,app,limit): self.app,self.limit=app,limit

    async def __call__(self,scope,receive,send):
        if scope['type']!='http': return await self.app(scope,receive,send)
        headers=dict(scope['headers'])
        try: size=int(headers.get(b'content-length',b'0'))
        except ValueError: size=self.limit+1
        if size>self.limit:
            return await JSONResponse({'detail':'업로드 크기 제한을 초과했습니다.'},status_code=413)(scope,receive,send)
        received=0
        async def limited():
            nonlocal received
            message=await receive()
            received+=len(message.get('body',b''))
            if received>self.limit: raise HTTPException(413,'업로드 크기 제한을 초과했습니다.')
            return message
        await self.app(scope,limited,send)


def create_app(settings: Settings|None=None):
    settings=settings or Settings()
    settings.data_dir=settings.data_dir.resolve()
    store=Store(settings.data_dir)
    sessions=Sessions(settings.data_dir)
    auth=AccountAuth(settings,store,sessions)
    manager=JobManager(settings,store)
    text_reviews=TextReviewService(settings.text_review_concurrency)

    @asynccontextmanager
    async def lifespan(app):
        if not settings.testing: manager.start()
        try: yield
        finally:
            text_reviews.close()
            if not settings.testing: manager.stop()

    app=FastAPI(title='PDF Review Memo',version='0.1.0',lifespan=lifespan,docs_url=None,redoc_url=None)
    app.state.settings,app.state.store,app.state.manager=settings,store,manager
    app.state.text_reviews=text_reviews
    app.state.accounts=auth.accounts
    auth.install_routes(app)
    app.add_middleware(BodyLimit,limit=settings.max_upload_mb*1024**2+1024**2)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # Validation errors may otherwise echo API-key input back to the browser.
        if request.url.path.startswith(('/api/session','/api/password','/api/admin/')):
            return JSONResponse({'detail':'아이디와 비밀번호 등 입력값의 형식과 길이를 확인하세요.'},status_code=422)
        if request.url.path == '/api/text-review':
            return JSONResponse({'detail': '검토할 글과 설정을 확인하세요. 검토 요청은 2,000자까지 입력할 수 있습니다.'}, status_code=422)
        return JSONResponse({'detail': '입력 형식을 확인하세요. 서버 주소는 http:// 또는 https://로 입력하세요.'}, status_code=422)

    @app.middleware('http')
    async def headers_and_origin(request,call_next):
        if request.method in ('POST','PUT','PATCH','DELETE'):
            origin=request.headers.get('origin')
            if origin and urlsplit(origin).netloc!=request.headers.get('host'):
                return JSONResponse({'detail':'다른 사이트에서 보낸 요청은 허용하지 않습니다.'},status_code=403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='same-origin'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control']='no-store'
        return response

    owner=auth.owner

    def owned(job_id,who):
        try: store.directory(job_id)
        except ValueError: raise HTTPException(404,'작업을 찾을 수 없습니다.')
        job=store.get(job_id,who)
        if not job: raise HTTPException(404,'작업을 찾을 수 없습니다.')
        return job

    def detail(job,include_result=True):
        value=dict(job)
        value.pop('owner',None)
        value.pop('cancel',None)
        path=store.directory(job['id'])/'result.json'
        if include_result and job['status'] in ('done','partial') and path.is_file():
            report=json.loads(path.read_text('utf-8'))
            value['result']={key:report[key] for key in ('warnings','scope_notes','coverage','llm','findings','pages','layout')}
            value['result']['numeric_context']=report.get('numeric_context',[])
        return value

    @app.get('/')
    def index(): return FileResponse(STATIC/'index.html')

    @app.get('/text-review')
    def text_review_page(): return FileResponse(STATIC/'text-review.html')

    @app.post('/api/text-review')
    def text_review(data: TextReviewRequest, who=Depends(owner)):
        if not data.text.strip(): raise HTTPException(422, '검토할 글을 입력하세요.')
        if len(data.text)>settings.text_review_max_chars:
            raise HTTPException(413, f'텍스트는 한 번에 {settings.text_review_max_chars:,}자까지 검토할 수 있습니다.')
        saved=store.llm_preferences(who)
        defaults=connections.review_options(saved or connections.defaults(settings))
        overrides=data.model_dump(include={'model','think'},exclude_none=True)
        selected=ReviewOptions(**(defaults|overrides|{'mode':'full'}))
        connection=connections.resolve(settings,saved,LLMConnection(server=selected.server,backend=selected.backend))
        snapshot=settings.model_copy(update={'llm_server':connection['server'],'llm_api_key':connection['api_key']})
        try: stream=text_reviews.start(who,data.text,data.instructions,snapshot,selected)
        except TextReviewBusy as exc: raise HTTPException(429,str(exc)) from None
        return StreamingResponse(stream,media_type='application/x-ndjson',headers={'X-Accel-Buffering':'no','Cache-Control':'no-store'})

    @app.get('/admin')
    def admin_page(): return FileResponse(STATIC/'admin.html')

    @app.get('/api/health')
    def health():
        if settings.converter=='command': available=bool(settings.converter_command)
        elif settings.converter=='hwp-com':
            try:
                from .hwp_com import available as com_available
                available=com_available()[0]
            except Exception: available=False
        else: available=bool(shutil.which(settings.soffice_binary))
        return {'status':'ok','converter':settings.converter,'converter_available':available}

    @app.get('/api/version')
    def app_version():
        # 로그인 전에도 화면 맨 아래에 어떤 코드로 돌고 있는지 보여 준다(비밀 정보 없음)
        return version_info()

    @app.get('/api/config')
    def config(request: Request):
        return settings.public()|auth.public(request)

    @app.get('/api/models')
    async def model_list(who=Depends(owner)):
        saved = store.llm_preferences(who) or connections.defaults(settings)
        return await run_in_threadpool(models, settings.model_copy(update={
            'llm_server': saved['server'], 'llm_backend': saved['backend'], 'llm_api_key': saved['api_key']}))

    @app.post('/api/models')
    async def check_models(selected: LLMConnection, who=Depends(owner)):
        connection = connections.resolve(settings, store.llm_preferences(who), selected)
        return await run_in_threadpool(models, settings.model_copy(update={
            'llm_server': connection['server'], 'llm_backend': connection['backend'],
            'llm_api_key': connection['api_key']}))

    @app.get('/api/llm-settings')
    def llm_settings(who=Depends(owner)):
        saved = store.llm_preferences(who)
        return connections.public(saved or connections.defaults(settings)) | {
            'saved': saved is not None, 'local_host': connections.local_host(),
            'in_docker': Path('/.dockerenv').exists()}

    @app.put('/api/llm-settings')
    def save_llm_settings(selected: LLMPreferences, who=Depends(owner)):
        connection = connections.resolve(settings, store.llm_preferences(who), LLMConnection(
            **selected.model_dump(include=set(LLMConnection.model_fields))))
        value = connections.review_options(selected.model_dump()) | connection
        store.save_llm_preferences(who, value)
        return connections.public(value) | {'saved': True}

    @app.get('/api/jobs')
    def job_list(who=Depends(owner)): return [detail(j,False) for j in store.list(who)]

    @app.get('/api/jobs/{job_id}/events')
    def job_events(job_id: str, since: int = 0, who=Depends(owner)):
        job = owned(job_id, who)
        path = store.directory(job_id)/'events.jsonl'
        events = read_events(path, since=since, legacy_timezone=settings.legacy_log_timezone)
        value = {'events': events, 'summary': summarize(read_events(path, legacy_timezone=settings.legacy_log_timezone)), 'status': job['status'],
                 'stage': job['stage'], 'message': job['message'], 'progress': job['progress']}
        if job['status'] in TERMINAL:
            value['next'] = None
        else:
            value['next'] = events[-1]['seq'] if events else 0
        return value

    @app.post('/api/jobs',status_code=202)
    async def upload(file: UploadFile=File(...),options: str=Form('{}'),who=Depends(owner)):
        filename=(file.filename or '').replace('\\','/').rsplit('/',1)[-1]
        if Path(filename).suffix.lower() not in ('.hwp','.hwpx') or len(filename)>180 or any(ord(c)<32 for c in filename):
            raise HTTPException(400,'HWP 또는 HWPX 파일을 선택하세요.')
        saved = store.llm_preferences(who)
        defaults = connections.review_options(saved or connections.defaults(settings))
        try:
            parsed=json.loads(options)
            if not isinstance(parsed,dict): raise ValueError()
            key_fields = {key: parsed.pop(key) for key in ('api_key', 'clear_api_key') if key in parsed}
            selected=ReviewOptions(**(defaults|parsed))
            connection = connections.resolve(settings, saved, LLMConnection(
                server=selected.server, backend=selected.backend, **key_fields))
        except (ValueError,ValidationError): raise HTTPException(422,'검토 설정 형식을 확인하세요.')
        job_id=uuid.uuid4().hex
        directory=store.directory(job_id)
        directory.mkdir()
        target=directory/'upload.bin'
        try:
            size=0
            with target.open('wb') as stream:
                while chunk:=await file.read(1024**2):
                    size+=len(chunk)
                    if size>settings.max_upload_mb*1024**2: raise HTTPException(413,'업로드 크기 제한을 초과했습니다.')
                    stream.write(chunk)
            kind=await run_in_threadpool(inspect_upload,target,settings)
            target.replace(directory/('source.'+kind))
            connections.snapshot(directory, connection)
            store.create(job_id,who,filename,kind,selected.model_dump(),settings.max_queue)
        except (DocumentError,ValueError) as exc:
            shutil.rmtree(directory)
            raise HTTPException(400,str(exc))
        except Exception:
            shutil.rmtree(directory)
            raise
        finally: await file.close()
        return detail(store.get(job_id,who))

    @app.get('/api/jobs/{job_id}')
    def get_job(job_id: str,who=Depends(owner)): return detail(owned(job_id,who))

    @app.post('/api/jobs/{job_id}/cancel')
    def cancel(job_id: str,who=Depends(owner)):
        job=owned(job_id,who)
        if job['status'] not in TERMINAL:
            store.update(job_id,cancel=1,status='cancelled' if job['status']=='queued' else 'cancelling',message='취소 처리 중')
        return detail(store.get(job_id,who))

    @app.post('/api/jobs/{job_id}/retry')
    def retry(job_id: str,who=Depends(owner)):
        job=owned(job_id,who)
        if job['status'] not in TERMINAL: raise HTTPException(409,'실행 중인 작업입니다.')
        store.update(job_id,status='queued',stage='queued',message='저장된 유효 응답을 활용해 다시 검토합니다.',progress=0,cancel=0,error='')
        return detail(store.get(job_id,who))

    @app.delete('/api/jobs/{job_id}')
    def delete(job_id: str,who=Depends(owner)):
        job=owned(job_id,who)
        if job['status'] not in TERMINAL: raise HTTPException(409,'먼저 작업을 취소하세요.')
        shutil.rmtree(store.directory(job_id))
        store.delete(job_id)
        return {'ok':True}

    @app.get('/api/jobs/{job_id}/files/{kind}')
    def download(job_id: str,kind: str,who=Depends(owner)):
        job=owned(job_id,who)
        if kind=='source':
            path=store.directory(job_id)/('source.'+job['kind'])
            if not path.is_file(): raise HTTPException(404)
            return FileResponse(path,media_type='application/octet-stream',filename=job['filename'])
        if job['status'] not in ('done','partial'): raise HTTPException(409,'결과가 아직 준비되지 않았습니다.')
        choices={'pdf':('review.pdf','application/pdf','_검토메모.pdf'),
                 'json':('result.json','application/json','_검토근거.json'),
                 'original':('work/source.pdf','application/pdf','_변환본.pdf')}
        if kind not in choices: raise HTTPException(404)
        name,mime,suffix=choices[kind]
        path=store.directory(job_id)/name
        if not path.is_file(): raise HTTPException(404)
        return FileResponse(path,media_type=mime,filename=Path(job['filename']).stem+suffix)

    @app.get('/api/jobs/{job_id}/pages/{page}.png')
    def page_image(job_id: str,page: int,who=Depends(owner)):
        job=owned(job_id,who)
        if job['status'] not in ('done','partial') or not 1<=page<=settings.max_pages: raise HTTPException(404)
        path=store.directory(job_id)/'pages'/f'{page}.png'
        if not path.is_file(): raise HTTPException(404)
        return FileResponse(path,media_type='image/png')

    app.mount('/static',StaticFiles(directory=STATIC),name='static')
    return app


# Use --factory app.main:create_app. This module does not start workers on import.

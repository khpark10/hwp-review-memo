import io
import json
import os
import secrets
from pathlib import Path
import sys
import time
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from app.auth import DEFAULT_PASSWORD, AccessPassword
from app.config import Settings
from app.main import create_app
from app.manager import JobManager
from app.store import Store
from app.worker import run
from conftest import ROOT


def settings_for(tmp_path,url='http://127.0.0.1:1',**values):
    # The Docker image sets APP_DEFAULT_PASSWORD; tests opt in to it explicitly.
    values.setdefault('app_default_password','')
    return Settings(data_dir=tmp_path/'data',testing=True,llm_server=url,llm_backend='openai',llm_retries=0,
                    converter='command',converter_command=json.dumps([sys.executable,str(ROOT/'tests/fake_converter.py'),'{input}','{output}']),**values)


def login(client,password='',username=None):
    if username is None:
        # Independent clients now represent distinct persistent accounts.
        username='user-'+secrets.token_hex(6)
        password=password if len(password)>=8 and password!=DEFAULT_PASSWORD else 'Test-user-password!'
        client.app.state.accounts.create(username,password)
    assert client.post('/api/session',json={'username':username,'password':password}).status_code==200


def submit(client,name='sample.hwpx',body=None):
    body=body if body is not None else (ROOT/'examples/sample.hwpx').read_bytes()
    return client.post('/api/jobs',files={'file':(name,body)},data={'options':'{}'})


def test_default_settings_match_user_correction():
    settings=Settings(_env_file=None)
    assert settings.llm_model=='deepseek-v4.1-flash'
    assert settings.llm_server=='http://192.168.136.220:4000'


def test_auth_owner_isolation_and_secrets_not_returned(tmp_path):
    app=create_app(settings_for(tmp_path,app_password='secret',llm_api_key='hidden-value'))
    with TestClient(app) as a,TestClient(app) as b:
        assert a.get('/api/jobs').status_code==401
        assert a.post('/api/session',json={'username':'admin','password':'wrong'}).status_code==401
        login(a,'secret');login(b,'secret')
        job=submit(a).json()
        assert b.get('/api/jobs/'+job['id']).status_code==404
        assert b.post('/api/jobs/'+job['id']+'/cancel').status_code==404
        assert 'hidden-value' not in a.get('/api/config').text
        assert a.post('/api/jobs/'+job['id']+'/cancel').json()['status']=='cancelled'
        assert a.delete('/api/jobs/'+job['id']).status_code==200


def change_password(client,current,new):
    return client.put('/api/password',json={'current_password':current,'new_password':new})


def test_default_password_change_keeps_own_session_and_ends_others(tmp_path):
    settings=settings_for(tmp_path,app_default_password=DEFAULT_PASSWORD)
    app=create_app(settings)
    with TestClient(app) as a,TestClient(app) as b,TestClient(app) as anonymous:
        config=anonymous.get('/api/config').json()
        assert config['password_required'] and not config['authenticated'] and not config['password_default']
        assert anonymous.post('/api/session',json={'username':'admin','password':'wrong'}).status_code==401
        login(a,DEFAULT_PASSWORD,'admin');login(b,DEFAULT_PASSWORD,'admin')
        assert a.get('/api/config').json()['password_default'] is True
        job=submit(a).json()
        assert change_password(anonymous,DEFAULT_PASSWORD,'new-secret-1').status_code==401
        assert change_password(a,'wrong','new-secret-1').status_code==403
        for rejected in ('short',DEFAULT_PASSWORD,' padded-secret '):
            assert change_password(a,DEFAULT_PASSWORD,rejected).status_code==422
        assert change_password(a,DEFAULT_PASSWORD,'new-secret-1').status_code==200
        assert a.get('/api/jobs/'+job['id']).status_code==200
        assert a.get('/api/config').json()['password_default'] is False
        assert b.get('/api/jobs').status_code==401
        assert b.post('/api/session',json={'username':'admin','password':DEFAULT_PASSWORD}).status_code==401
        login(b,'new-secret-1','admin')
        assert b.get('/api/jobs').status_code==200
    with app.state.store.connect() as db:
        stored=db.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()[0]
    assert 'new-secret-1' not in stored and DEFAULT_PASSWORD not in stored
    with TestClient(create_app(settings_for(tmp_path,app_default_password=DEFAULT_PASSWORD))) as restarted:
        assert restarted.post('/api/session',json={'username':'admin','password':DEFAULT_PASSWORD}).status_code==401
        login(restarted,'new-secret-1','admin')


def test_password_reset_returns_to_initial_and_invalidates_old_sessions(tmp_path):
    access=AccessPassword(tmp_path,DEFAULT_PASSWORD)
    assert access.is_default and access.generation()==''
    access.change(DEFAULT_PASSWORD,'another-secret')
    assert access.changed and not access.verify(DEFAULT_PASSWORD) and access.verify('another-secret')
    changed=access.generation()
    access.reset()
    assert not access.changed and access.is_default
    assert access.verify(DEFAULT_PASSWORD) and not access.verify('another-secret')
    assert access.generation() not in ('',changed)


def test_without_initial_password_still_requires_an_account(tmp_path):
    with TestClient(create_app(settings_for(tmp_path))) as client:
        assert client.post('/api/session',json={}).status_code==422
        assert client.get('/api/config').json()['password_required'] is True
        login(client,DEFAULT_PASSWORD,'admin')
        assert change_password(client,DEFAULT_PASSWORD,'new-secret-1').status_code==200


def test_docker_image_initial_password_matches_app_default():
    # Source checkout: check the Dockerfiles. Inside the image (no Dockerfile): check the environment.
    files=[ROOT/name for name in ('Dockerfile','Dockerfile.offline') if (ROOT/name).exists()]
    for path in files: assert f'APP_DEFAULT_PASSWORD={DEFAULT_PASSWORD}' in path.read_text('utf-8')
    if not files: assert os.environ.get('APP_DEFAULT_PASSWORD')==DEFAULT_PASSWORD


@pytest.mark.parametrize(('filename','body'),[
    ('원본.hwpx',None),
    ('원본.hwp',b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'+b'original-file-bytes'),
])
def test_original_download_preserves_bytes_and_requires_ownership(tmp_path,filename,body):
    app=create_app(settings_for(tmp_path,app_password='test'))
    original=body if body is not None else (ROOT/'examples/sample.hwpx').read_bytes()
    with TestClient(app) as owner,TestClient(app) as other,TestClient(app) as anonymous:
        login(owner,'test');login(other,'test')
        job=submit(owner,filename,original).json()
        endpoint='/api/jobs/'+job['id']+'/files/source'
        assert anonymous.get(endpoint).status_code==401
        assert other.get(endpoint).status_code==404
        response=owner.get(endpoint)
        assert response.status_code==200 and response.content==original
        assert response.headers['content-disposition'].startswith('attachment;')
        assert "filename*=utf-8''" in response.headers['content-disposition']
        assert owner.get('/api/jobs/'+job['id']+'/files/pdf').status_code==409
        app.state.store.update(job['id'],status='interrupted')
        assert owner.get(endpoint).content==original


def test_invalid_upload_and_size_are_rejected(tmp_path):
    app=create_app(settings_for(tmp_path,max_upload_mb=1))
    with TestClient(app) as client:
        login(client)
        assert submit(client,'a.pdf',b'%PDF-1.7').status_code==400
        assert submit(client,'bad.hwpx',b'bad').status_code==400
        assert submit(client,'large.hwp',b'X'*(3*1024**2)).status_code==413
        stream=io.BytesIO()
        with ZipFile(stream,'w') as z: z.writestr('Contents/section0.xml','<!DOCTYPE x [<!ENTITY a "boom">]><x/>')
        assert submit(client,'entity.hwpx',stream.getvalue()).status_code==400


def test_complete_upload_review_download(mock_llm,tmp_path):
    url,_=mock_llm
    settings=settings_for(tmp_path,url)
    app=create_app(settings)
    with TestClient(app) as client:
        login(client)
        response=submit(client)
        assert response.status_code==202,response.text
        job=response.json()
        assert run(job['id'],settings)
        detail=client.get('/api/jobs/'+job['id']).json()
        assert detail['status']=='done',detail
        assert len(detail['result']['findings'])>=2
        assert all(f['page']==1 for f in detail['result']['findings'])
        pdf=client.get('/api/jobs/'+job['id']+'/files/pdf')
        assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')
        assert client.get('/api/jobs/'+job['id']+'/pages/1.png').content.startswith(b'\x89PNG')
        assert client.get('/api/jobs/'+job['id']+'/files/json').json()['coverage']['text_completed']>0
        assert client.get('/api/jobs/'+job['id']+'/files/../../x').status_code!=200


@pytest.mark.parametrize(('mode','limit'),[('fast',25*60),('full',None)])
def test_review_mode_is_saved_and_sets_the_time_limit(mock_llm,tmp_path,mode,limit):
    url,_=mock_llm
    settings=settings_for(tmp_path,url)
    with TestClient(create_app(settings)) as client:
        login(client)
        assert client.get('/api/llm-settings').json()['mode']=='fast'
        preferences=client.get('/api/llm-settings').json()
        saved=client.put('/api/llm-settings',json={k:preferences[k] for k in ('server','backend','model','think','keep_medium','chunk_lines')}|{'mode':mode})
        assert saved.status_code==200 and saved.json()['mode']==mode
        job=submit(client).json()
        assert job['options']['mode']==mode
        assert run(job['id'],settings)
        events=[json.loads(line) for line in (Store(settings.data_dir).directory(job['id'])/'events.jsonl').read_text('utf-8').splitlines()]
        start=next(e for e in events if e['kind']=='run')
        assert start['mode']==mode and start['time_limit_seconds']==limit
        result=client.get('/api/jobs/'+job['id']+'/files/json').json()
        assert result['coverage']['mode']==mode and result['coverage']['text_completed']>0


def test_missing_llm_results_are_explicitly_partial_and_retryable(mock_llm,tmp_path):
    url,state=mock_llm
    state['bad_findings']=True
    settings=settings_for(tmp_path,url)
    app=create_app(settings)
    with TestClient(app) as client:
        login(client)
        job=submit(client).json()
        assert run(job['id'],settings)
        detail=client.get('/api/jobs/'+job['id']).json()
        assert detail['status']=='partial' and detail['result']['warnings']
        state['bad_findings']=False
        assert client.post('/api/jobs/'+job['id']+'/retry').json()['status']=='queued'
        assert client.get('/api/jobs/'+job['id']+'/files/pdf').status_code==409
        assert run(job['id'],settings)
        assert client.get('/api/jobs/'+job['id']).json()['status']=='done'


def test_real_background_process_and_cancellation(mock_llm,tmp_path):
    url,_=mock_llm
    settings=settings_for(tmp_path,url,app_password='test')
    settings.testing=False
    app=create_app(settings)
    with TestClient(app) as client:
        login(client,'test')
        job=submit(client).json()
        until=time.monotonic()+25
        while time.monotonic()<until:
            detail=client.get('/api/jobs/'+job['id']).json()
            if detail['status'] in ('done','partial','failed'): break
            time.sleep(.15)
        assert detail['status']=='done',detail
        settings.converter_command=json.dumps([sys.executable,'-c','import time; time.sleep(60)'])
        slow=submit(client).json()
        until=time.monotonic()+5
        while time.monotonic()<until and client.get('/api/jobs/'+slow['id']).json()['status']=='queued': time.sleep(.1)
        client.post('/api/jobs/'+slow['id']+'/cancel')
        until=time.monotonic()+10
        while time.monotonic()<until:
            status=client.get('/api/jobs/'+slow['id']).json()['status']
            if status=='cancelled': break
            time.sleep(.1)
        assert status=='cancelled'


def test_restart_recovery_and_path_guard(tmp_path):
    store=Store(tmp_path)
    store.create('a'*32,'owner','file.hwpx','hwpx',{})
    assert store.claim()['id']=='a'*32
    store.recover()
    assert store.get('a'*32)['status']=='interrupted'
    with pytest.raises(ValueError): store.directory('../outside')


def test_unlimited_retention_preserves_old_files_until_manual_delete(tmp_path):
    settings=settings_for(tmp_path,retention_hours=0)
    app=create_app(settings)
    with TestClient(app) as client:
        login(client)
        job=submit(client).json()
        store=app.state.store
        store.update(job['id'],status='done')
        old=time.time()-400*24*3600
        with store.connect() as db:
            db.execute('UPDATE jobs SET updated=? WHERE id=?',(old,job['id']))
        directory=store.directory(job['id'])
        assert store.expired(1)[0]['id']==job['id']
        JobManager(settings,store).sweep()
        assert directory.is_dir() and store.get(job['id'])
        assert client.delete('/api/jobs/'+job['id']).status_code==200
        assert not directory.exists() and store.get(job['id']) is None


def test_hwp_signature_uses_pdf_text_path(mock_llm,tmp_path):
    url,_=mock_llm
    settings=settings_for(tmp_path,url)
    app=create_app(settings)
    with TestClient(app) as client:
        login(client)
        job=submit(client,'binary.hwp',b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'+b'fake-test-payload').json()
        assert run(job['id'],settings)
        detail=client.get('/api/jobs/'+job['id']).json()
        assert detail['status']=='done'
        assert any('HWP는' in note for note in detail['result']['scope_notes'])


def test_offline_model_never_reports_review_complete(tmp_path):
    settings=settings_for(tmp_path,llm_timeout=1)
    app=create_app(settings)
    with TestClient(app) as client:
        login(client)
        job=submit(client).json()
        assert run(job['id'],settings)
        detail=client.get('/api/jobs/'+job['id']).json()
        assert detail['status']=='partial'
        assert detail['result']['coverage']['text_completed']==0
        assert client.get('/api/jobs/'+job['id']+'/files/pdf').status_code==200


def test_version_endpoint_public_and_uses_image_build_info(tmp_path,monkeypatch):
    from app import version
    monkeypatch.setenv('APP_SOURCE_REVISION','abc1234-dirty')
    monkeypatch.setenv('APP_SOURCE_DATE','2026-11-11T16:19:47+09:00')
    monkeypatch.setenv('APP_BUILD_TIME','2026-11-11T17:00:00+09:00')
    version.version_info.cache_clear()
    try:
        with TestClient(create_app(settings_for(tmp_path,app_password='secret-pass'))) as client:
            data=client.get('/api/version').json()   # 로그인 전에도 보인다
    finally:
        version.version_info.cache_clear()
    assert data['revision']=='abc1234' and data['dirty'] is True and data['source']=='image'
    assert data['commit_date'].startswith('2026-11-11') and data['build_time'].startswith('2026-11-11T17')

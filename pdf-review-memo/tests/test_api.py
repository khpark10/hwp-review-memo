import io
import json
from pathlib import Path
import sys
import time
from zipfile import ZipFile

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.store import Store
from app.worker import run
from conftest import ROOT


def settings_for(tmp_path,url='http://127.0.0.1:1',**values):
    return Settings(data_dir=tmp_path/'data',testing=True,llm_server=url,llm_backend='openai',llm_retries=0,
                    converter='command',converter_command=json.dumps([sys.executable,str(ROOT/'tests/fake_converter.py'),'{input}','{output}']),**values)


def login(client,password=''):
    assert client.post('/api/session',json={'password':password}).status_code==200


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
        assert a.post('/api/session',json={'password':'wrong'}).status_code==401
        login(a,'secret');login(b,'secret')
        job=submit(a).json()
        assert b.get('/api/jobs/'+job['id']).status_code==404
        assert b.post('/api/jobs/'+job['id']+'/cancel').status_code==404
        assert 'hidden-value' not in a.get('/api/config').text
        assert a.post('/api/jobs/'+job['id']+'/cancel').json()['status']=='cancelled'
        assert a.delete('/api/jobs/'+job['id']).status_code==200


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

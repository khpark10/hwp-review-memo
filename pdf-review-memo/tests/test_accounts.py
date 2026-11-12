import json
import secrets
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest

from app.auth import AccessPassword, Sessions
from app.main import create_app
from app.store import Store
from test_api import settings_for, submit

PASSWORD='Account-test-password!'

def sign_in(client,username='admin',password=PASSWORD):
    response=client.post('/api/session',json={'username':username,'password':password})
    assert response.status_code==200,response.text
    return response.json()['user']

def user(client,username='alice'):
    response=client.post('/api/admin/users',json={'username':username,'password':PASSWORD})
    assert response.status_code==201,response.text
    return response.json()

def test_account_relogin_new_browser_restart_and_expired_cookie(tmp_path):
    settings=settings_for(tmp_path,app_password=PASSWORD)
    app=create_app(settings)
    with TestClient(app) as a,TestClient(app) as b:
        sign_in(a);user(a)
        who=sign_in(a,'alice')
        job=submit(a).json()
        a.put('/api/llm-settings',json={'server':'http://127.0.0.1:1234','model':'saved','api_key':'private-key'})
        assert a.delete('/api/session').status_code==200
        assert a.get('/api/jobs').status_code==401
        sign_in(b,'ALICE')
        assert b.get('/api/jobs').json()[0]['id']==job['id']
        assert b.get('/api/llm-settings').json()['model']=='saved'
        assert b.get('/api/llm-settings').json()['has_api_key']
        b.cookies.clear()
        sign_in(b,'alice')
        assert b.get('/api/jobs/'+job['id']).status_code==200
    with TestClient(create_app(settings)) as restarted:
        sign_in(restarted,'alice')
        assert restarted.get('/api/jobs/'+job['id']+'/files/source').status_code==200
        assert restarted.get('/api/config').json()['user']['id']==who['id']

def test_user_boundaries_and_admin_only_endpoints(tmp_path):
    app=create_app(settings_for(tmp_path,app_password=PASSWORD))
    with TestClient(app) as admin,TestClient(app) as alice,TestClient(app) as bob,TestClient(app) as anon:
        sign_in(admin);user(admin);user(admin,'bob');sign_in(alice,'alice');sign_in(bob,'bob')
        job=submit(alice).json()
        for path in ['', '/events','/files/source','/files/json','/pages/1.png']:
            assert bob.get('/api/jobs/'+job['id']+path).status_code==404
        for suffix in ('cancel','retry'):
            assert bob.post('/api/jobs/'+job['id']+'/'+suffix).status_code==404
        assert bob.delete('/api/jobs/'+job['id']).status_code==404
        assert bob.get('/api/jobs').json()==[]
        assert admin.get('/api/jobs').json()==[]
        for path in ('/api/admin/users','/api/admin/history'):
            assert alice.get(path).status_code==403
            assert anon.get(path).status_code==401
        assert alice.post('/api/admin/users',json={'username':'evil','password':PASSWORD}).status_code==403
        assert alice.patch('/api/admin/users/'+job['id'],json={'active':True}).status_code==403
        assert alice.put('/api/admin/history/unknown',json={'user_id':job['id']}).status_code==403
        assert admin.post('/api/admin/users',json={'username':'alice','password':PASSWORD}).status_code==409
        assert admin.post('/api/admin/users',json={'username':'other','password':PASSWORD,'is_admin':True}).status_code==422
        payload=admin.get('/api/admin/users').text
        assert 'password_hash' not in payload and 'generation' not in payload and PASSWORD not in payload

def test_password_changes_resets_and_disable_revoke_only_target_account(tmp_path):
    app=create_app(settings_for(tmp_path,app_password=PASSWORD))
    with TestClient(app) as admin,TestClient(app) as a,TestClient(app) as b:
        admin_user=sign_in(admin);alice=user(admin);sign_in(a,'alice');sign_in(b,'alice')
        job=submit(a).json()
        assert a.put('/api/password',json={'current_password':PASSWORD,'new_password':'Changed-password!'}).status_code==200
        assert a.get('/api/jobs/'+job['id']).status_code==200
        assert b.get('/api/jobs').status_code==401
        assert admin.get('/api/admin/users').status_code==200
        assert admin.patch('/api/admin/users/'+alice['id'],json={'password':'Reset-password!'}).status_code==200
        assert a.get('/api/jobs').status_code==401
        sign_in(a,'alice','Reset-password!')
        assert a.get('/api/jobs/'+job['id']).status_code==200
        assert admin.patch('/api/admin/users/'+alice['id'],json={'active':False}).status_code==200
        assert a.get('/api/jobs').status_code==401
        assert a.post('/api/session',json={'username':'alice','password':'Reset-password!'}).status_code==401
        assert admin.patch('/api/admin/users/'+admin_user['id'],json={'active':False}).status_code==403
        assert admin.patch('/api/admin/users/'+alice['id'],json={'active':True}).status_code==200
        sign_in(a,'alice','Reset-password!')
        assert a.get('/api/jobs/'+job['id']).status_code==200

def test_legacy_history_migrates_once_preserves_files_hash_and_reassigns(tmp_path):
    settings=settings_for(tmp_path,app_password=PASSWORD)
    store=Store(settings.data_dir)
    job_id=secrets.token_hex(16);old_owner=secrets.token_hex(16)
    store.create(job_id,old_owner,'old.hwpx','hwpx',{})
    store.directory(job_id).mkdir();source=store.directory(job_id)/'source.hwpx';source.write_bytes(b'original')
    store.save_llm_preferences(old_owner,{'server':'http://127.0.0.1:1234','model':'legacy-model'})
    AccessPassword(settings.data_dir,PASSWORD).change(PASSWORD,'Existing-password!')
    app=create_app(settings)
    old_cookie=Sessions(settings.data_dir).issue(old_owner)
    with TestClient(app) as admin,TestClient(app) as alice:
        admin.cookies.set('review_session',old_cookie)
        assert admin.get('/api/jobs').status_code==401
        admin.cookies.clear()
        sign_in(admin,password='Existing-password!')
        assert [j['id'] for j in admin.get('/api/jobs').json()]==[job_id]
        assert admin.get('/api/llm-settings').json()['model']=='legacy-model'
        account=user(admin)
        assert admin.put('/api/admin/history/'+old_owner,json={'user_id':account['id']}).status_code==200
        assert admin.get('/api/jobs/'+job_id).status_code==404
        sign_in(alice,'alice')
        assert alice.get('/api/jobs/'+job_id+'/files/source').content==b'original'
        assert alice.get('/api/llm-settings').json()['model']=='legacy-model'
    restarted=create_app(settings)
    with TestClient(restarted) as alice:
        sign_in(alice,'alice')
        assert alice.get('/api/jobs/'+job_id).status_code==200
    assert store.get(job_id)['owner']==old_owner and source.read_bytes()==b'original'
    assert len(restarted.state.accounts.users())==2
    # After migration, changing obsolete credentials must not affect account logins.
    (settings.data_dir/'access-password.json').write_text('obsolete',encoding='utf-8')
    with TestClient(create_app(settings)) as again:
        sign_in(again,'alice')
        assert again.get('/api/jobs/'+job_id).status_code==200

def test_expired_account_token_can_reauthenticate_without_losing_owner(tmp_path,monkeypatch):
    from app import auth
    app=create_app(settings_for(tmp_path,app_password=PASSWORD))
    with TestClient(app) as client:
        sign_in(client);job=submit(client).json()
        original=auth.time.time
        with monkeypatch.context() as patch:
            patch.setattr(auth.time,'time',lambda:original()+604801)
            assert client.get('/api/jobs').status_code==401
        sign_in(client)
        assert client.get('/api/jobs/'+job['id']).status_code==200

def test_failed_login_throttle_and_cross_origin(tmp_path):
    app=create_app(settings_for(tmp_path,app_password=PASSWORD))
    with TestClient(app) as client:
        assert client.post('/api/session',json={'username':'admin','password':PASSWORD},headers={'origin':'https://other.invalid'}).status_code==403
        for _ in range(30):
            assert client.post('/api/session',json={'username':'unknown','password':'bad'}).status_code==401
        assert client.post('/api/session',json={'username':'admin','password':PASSWORD}).status_code==429

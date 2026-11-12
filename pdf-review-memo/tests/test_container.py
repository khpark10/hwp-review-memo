import os
from pathlib import Path
import runpy

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.worker import run

from app.auth import DEFAULT_PASSWORD, AccessPassword
from app.accounts import Accounts
from app.store import Store

ROOT=Path(__file__).resolve().parents[1]


def test_password_scripts_show_initial_hide_changed_and_reset(tmp_path,monkeypatch,capsys):
    monkeypatch.setenv('DATA_DIR',str(tmp_path))
    monkeypatch.setenv('APP_PASSWORD','')
    monkeypatch.setenv('APP_DEFAULT_PASSWORD',DEFAULT_PASSWORD)
    show=lambda: (runpy.run_path(str(ROOT/'scripts/show_password.py')),capsys.readouterr().out)[1]
    assert show().strip()==DEFAULT_PASSWORD
    accounts=Accounts(Store(tmp_path),DEFAULT_PASSWORD)
    admin=next(u for u in accounts.users() if u['is_admin'])
    accounts.change_password(admin['id'],DEFAULT_PASSWORD,'changed-secret')
    output=show()
    assert 'changed-secret' not in output and DEFAULT_PASSWORD not in output and 'reset_password.py' in output
    runpy.run_path(str(ROOT/'scripts/reset_password.py'))
    capsys.readouterr()
    assert show().strip()==DEFAULT_PASSWORD
    monkeypatch.setenv('APP_PASSWORD','configured-by-admin')
    runpy.run_path(str(ROOT/'scripts/reset_password.py'))
    capsys.readouterr()
    assert show().strip()=='configured-by-admin'


@pytest.mark.skipif(os.environ.get('REAL_CONVERTER_TEST')!='1',reason='Requires the Linux image with LibreOffice + H2Orestart')
def test_real_hwp_conversion_review_and_pdf_download(mock_llm,tmp_path):
    url,_=mock_llm
    settings=Settings(_env_file=None,data_dir=tmp_path/'jobs',testing=True,converter='libreoffice',
        llm_server=url,llm_backend='openai',llm_retries=0,app_password='container-smoke-test')
    app=create_app(settings)
    with TestClient(app) as client:
        assert client.post('/api/session',json={'username':'admin','password':'container-smoke-test'}).status_code==200
        upload=client.post('/api/jobs',files={'file':('sample.hwpx',(ROOT/'examples/sample.hwpx').read_bytes())})
        assert upload.status_code==202,upload.text
        job=upload.json()
        assert run(job['id'],settings)
        result=client.get('/api/jobs/'+job['id']).json()
        assert result['status']=='done',result
        assert any(f['kind']=='수치' for f in result['result']['findings'])
        pdf=client.get('/api/jobs/'+job['id']+'/files/pdf')
        assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')

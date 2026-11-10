import os
from pathlib import Path
import runpy

from fastapi.testclient import TestClient
import pytest

from app.config import Settings
from app.main import create_app
from app.worker import run

ROOT=Path(__file__).resolve().parents[1]
initialize=runpy.run_path(str(ROOT/'scripts/container_entrypoint.py'))['initialize_password']


def test_container_password_is_persistent_and_not_hardcoded(tmp_path):
    env={'DATA_DIR':str(tmp_path)}
    assert initialize(env)
    password=env['APP_PASSWORD']
    assert len(password)>=24
    again={'DATA_DIR':str(tmp_path)}
    assert not initialize(again) and again['APP_PASSWORD']==password
    explicit={'DATA_DIR':str(tmp_path/'other'),'APP_PASSWORD':'configured-by-admin'}
    assert not initialize(explicit) and not (tmp_path/'other').exists()


@pytest.mark.skipif(os.environ.get('REAL_CONVERTER_TEST')!='1',reason='Requires the Linux image with LibreOffice + H2Orestart')
def test_real_hwp_conversion_review_and_pdf_download(mock_llm,tmp_path):
    url,_=mock_llm
    settings=Settings(_env_file=None,data_dir=tmp_path/'jobs',testing=True,converter='libreoffice',
        llm_server=url,llm_backend='openai',llm_retries=0,app_password='container-smoke-test')
    app=create_app(settings)
    with TestClient(app) as client:
        assert client.post('/api/session',json={'password':'container-smoke-test'}).status_code==200
        upload=client.post('/api/jobs',files={'file':('sample.hwpx',(ROOT/'examples/sample.hwpx').read_bytes())})
        assert upload.status_code==202,upload.text
        job=upload.json()
        assert run(job['id'],settings)
        result=client.get('/api/jobs/'+job['id']).json()
        assert result['status']=='done',result
        assert any(f['kind']=='수치' for f in result['result']['findings'])
        pdf=client.get('/api/jobs/'+job['id']+'/files/pdf')
        assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')

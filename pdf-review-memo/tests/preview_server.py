"""Browser QA only: local fake LLM and converter. Production defaults remain unchanged."""
from pathlib import Path
import json
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]
from conftest import mock_llm
from app.config import Settings
from app.main import create_app
import uvicorn

generator=mock_llm.__wrapped__()
url,state=next(generator)
try:
    settings=Settings(_env_file=None,data_dir=ROOT/'test-output/browser-qa',llm_server=url,
        llm_backend='openai',llm_retries=0,converter='command',
        converter_command=json.dumps([sys.executable,str(ROOT/'tests/fake_converter.py'),'{input}','{output}']))
    uvicorn.run(create_app(settings),host='127.0.0.1',port=8766)
finally:
    try: next(generator)
    except StopIteration: pass

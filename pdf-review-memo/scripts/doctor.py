"""Container diagnostics; never prints credentials or document contents."""
import json
from pathlib import Path
import shutil
import subprocess

from app.config import Settings
from app.llm import models
from app.pdf_output import select_font

settings=Settings()
result={'soffice':shutil.which(settings.soffice_binary),'data_dir':str(settings.data_dir),
        'data_writable':False,'llm_server':settings.llm_server,'configured_model':settings.llm_model}
probe=settings.data_dir/'.doctor-probe'
try:
    probe.write_text('probe','utf-8');probe.unlink();result['data_writable']=True
except OSError: pass
try: result['korean_font']=select_font(settings.review_font)
except RuntimeError as exc: result['korean_font_error']=str(exc)
try:
    version=subprocess.run([settings.soffice_binary,'--version'],capture_output=True,text=True,timeout=10)
    result['libreoffice_version']=version.stdout.strip()
except (OSError,subprocess.TimeoutExpired): pass
result['llm']=models(settings)
print(json.dumps(result,ensure_ascii=False,indent=2))

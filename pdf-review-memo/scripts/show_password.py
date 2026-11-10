"""Run explicitly with docker compose exec; never called by build/test logs."""
import os
from pathlib import Path

password=os.environ.get('APP_PASSWORD','').strip()
if not password:
    password=(Path(os.environ.get('DATA_DIR','/app/data'))/'access-password').read_text('utf-8').strip()
print(password)

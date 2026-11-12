"""Explicit operator command; never called by entrypoint/build/test logs."""
from app.accounts import Accounts, verify_password
from app.auth import DEFAULT_PASSWORD
from app.config import Settings
from app.store import Store

settings=Settings()
initial=settings.app_password or settings.app_default_password or DEFAULT_PASSWORD
accounts=Accounts(Store(settings.data_dir),initial)
with accounts.store.connect() as db:
    admin=db.execute("SELECT password_hash FROM users WHERE username='admin'").fetchone()
if verify_password(initial,admin['password_hash']):
    print(initial)
else:
    print('admin 비밀번호는 변경된 상태이며 해시만 저장되어 표시할 수 없습니다.')
    print('잊었다면: docker compose exec review python scripts/reset_password.py')

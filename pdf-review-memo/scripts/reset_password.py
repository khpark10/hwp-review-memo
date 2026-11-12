"""Reset only admin. User passwords, documents and ownership links are retained."""
from app.accounts import Accounts
from app.config import Settings
from app.store import Store

settings=Settings()
Accounts(Store(settings.data_dir),settings.app_password or settings.app_default_password).reset_admin(
    settings.app_password or settings.app_default_password)
print('admin 비밀번호를 초기 비밀번호로 되돌렸습니다. admin의 기존 로그인 세션은 종료됩니다.')
print('초기 비밀번호 확인: docker compose exec review python scripts/show_password.py')

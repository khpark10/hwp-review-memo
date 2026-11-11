"""Forget the password changed in the web UI and return to the initial password.

Run on the server: docker compose exec review python scripts/reset_password.py
Every browser must sign in again with the initial password afterwards.
"""
from app.auth import AccessPassword
from app.config import Settings

settings=Settings()
initial=settings.app_password or settings.app_default_password
AccessPassword(settings.data_dir,initial).reset()
if initial:
    print('초기 비밀번호로 되돌렸습니다. 모든 브라우저에서 다시 로그인하세요.')
    print('초기 비밀번호 확인: docker compose exec review python scripts/show_password.py')
else:
    print('저장된 비밀번호를 지웠습니다. 초기 비밀번호가 없어 이 PC(localhost)에서만 접속할 수 있습니다.')

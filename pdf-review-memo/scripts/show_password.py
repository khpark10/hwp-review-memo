"""Run explicitly with docker compose exec; never called by build/test logs.

Prints the initial access password while it is in effect. A password changed in the
web UI is stored only as a hash, so it cannot be shown; reset it with reset_password.py.
"""
from app.auth import AccessPassword
from app.config import Settings

settings=Settings()
initial=settings.app_password or settings.app_default_password
access=AccessPassword(settings.data_dir,initial)
if access.changed:
    print('웹 화면에서 변경한 비밀번호를 사용 중입니다. 해시만 저장되어 표시할 수 없습니다.')
    print('잊었다면 초기 비밀번호로 되돌리세요: docker compose exec review python scripts/reset_password.py')
elif initial:
    print(initial)
else:
    print('접근 비밀번호가 설정되지 않았습니다. 이 PC(localhost)에서만 접속할 수 있습니다.')

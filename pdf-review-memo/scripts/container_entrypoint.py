"""Initialize a Docker-only installation without Python on the host."""
import os
from pathlib import Path
import secrets
import sys


def initialize_password(environment):
    if environment.get('APP_PASSWORD','').strip(): return False
    directory=Path(environment.get('DATA_DIR','/app/data'))
    directory.mkdir(parents=True,exist_ok=True)
    path=directory/'access-password'
    created=False
    try:
        with path.open('x',encoding='utf-8') as stream:
            stream.write(secrets.token_urlsafe(24)+'\n')
        path.chmod(0o600)
        created=True
    except FileExistsError: pass
    password=path.read_text('utf-8').strip()
    if len(password)<16: raise RuntimeError('저장된 접근 비밀번호가 올바르지 않습니다.')
    environment['APP_PASSWORD']=password
    return created


if __name__=='__main__':
    created=initialize_password(os.environ)
    if created: print('접근 비밀번호를 데이터 볼륨에 생성했습니다.',flush=True)
    print('비밀번호 확인: docker compose exec review python scripts/show_password.py',flush=True)
    if len(sys.argv)<2: raise SystemExit('실행할 명령이 없습니다.')
    os.execvp(sys.argv[1],sys.argv[1:])

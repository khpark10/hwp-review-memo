"""Docker entrypoint: explain how to sign in, then run the service."""
import os
import sys


if __name__=='__main__':
    if not os.environ.get('APP_PASSWORD','').strip():
        print('아이디 admin과 기존 접근 비밀번호로 로그인하세요. 사용자 계정은 "사용자 관리"에서 만듭니다.',flush=True)
    print('비밀번호 상태 확인: docker compose exec review python scripts/show_password.py',flush=True)
    if len(sys.argv)<2: raise SystemExit('실행할 명령이 없습니다.')
    os.execvp(sys.argv[1],sys.argv[1:])

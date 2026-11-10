from pathlib import Path
import secrets

root=Path(__file__).resolve().parents[1]
target=root/'.env'
if target.exists():
    print('.env가 이미 있습니다. 기존 설정을 유지합니다.')
else:
    text=(root/'.env.example').read_text('utf-8').replace('APP_PASSWORD=\n','APP_PASSWORD='+secrets.token_urlsafe(24)+'\n')
    with target.open('x',encoding='utf-8') as stream: stream.write(text)
    target.chmod(0o600)
    print('.env를 만들었습니다. APP_PASSWORD에서 접근 비밀번호를 확인하세요.')

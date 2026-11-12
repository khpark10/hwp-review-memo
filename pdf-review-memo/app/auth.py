import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time

# Docker images set APP_DEFAULT_PASSWORD to this; users change it from the web UI.
DEFAULT_PASSWORD='1q2w3e4r'
PASSWORD_FILE='access-password.json'
MIN_PASSWORD_LENGTH=8
MAX_PASSWORD_LENGTH=256
SCRYPT={'n':2**14,'r':8,'p':1}


class Sessions:
    def __init__(self,root: Path):
        path=root/'.session-key'
        try:
            with path.open('xb') as stream: stream.write(secrets.token_bytes(32))
            path.chmod(0o600)
        except FileExistsError: pass
        self.key=path.read_bytes()

    def issue(self,owner=None,generation='',kind='legacy'):
        payload={'owner':owner or secrets.token_hex(16),'exp':int(time.time()+604800),'gen':generation,'kind':kind}
        data=base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip('=')
        signature=hmac.new(self.key,data.encode(),hashlib.sha256).hexdigest()
        return data+'.'+signature

    def owner(self,cookie,generation=None,kind=None):
        """Return the owner of a valid cookie. With generation, cookies issued before a password change are rejected."""
        try:
            data,signature=cookie.split('.',1)
            expected=hmac.new(self.key,data.encode(),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature,expected): return None
            value=json.loads(base64.urlsafe_b64decode(data+'='*(-len(data)%4)))
            if value['exp']<time.time(): return None
            if generation is not None and value.get('gen','')!=generation: return None
            if kind is not None and value.get('kind')!=kind: return None
            return value['owner']
        except (AttributeError,ValueError,KeyError,TypeError): return None


class PasswordError(ValueError):
    def __init__(self,message,status=422):
        super().__init__(message)
        self.status=status


class AccessPassword:
    """Initial password from settings; a password changed in the web UI is stored as a scrypt hash in DATA_DIR."""

    def __init__(self,root: Path,initial: str=''):
        self.path=root/PASSWORD_FILE
        self.initial=initial
        self.lock=threading.Lock()

    def record(self):
        try: value=json.loads(self.path.read_text('utf-8'))
        except FileNotFoundError: return None
        except (OSError,ValueError) as exc: raise RuntimeError('저장된 접근 비밀번호 파일을 읽을 수 없습니다.') from exc
        if not isinstance(value,dict) or not {'salt','hash','n','r','p'}<=value.keys():
            raise RuntimeError('저장된 접근 비밀번호 파일이 올바르지 않습니다.')
        return value

    @property
    def changed(self):
        """True when a password set in the web UI (not the initial one) is in effect."""
        record=self.record()
        return bool(record) and not record.get('reset')

    @property
    def required(self): return bool(self.initial) or self.path.exists()

    @property
    def is_default(self): return not self.changed and self.initial==DEFAULT_PASSWORD

    def generation(self):
        record=self.record()
        return record['hash'][:16] if record else ''

    def verify(self,password: str):
        password=str(password).encode()
        record=self.record()
        if record is None or record.get('reset'):
            return bool(self.initial) and hmac.compare_digest(password,self.initial.encode())
        digest=hashlib.scrypt(password,salt=bytes.fromhex(record['salt']),n=record['n'],r=record['r'],p=record['p'],dklen=32)
        return hmac.compare_digest(digest.hex(),record['hash'])

    def change(self,current: str,new: str):
        new=str(new)
        with self.lock:
            if not self.verify(current): raise PasswordError('현재 비밀번호가 맞지 않습니다.',403)
            if not MIN_PASSWORD_LENGTH<=len(new)<=MAX_PASSWORD_LENGTH:
                raise PasswordError(f'새 비밀번호는 {MIN_PASSWORD_LENGTH}~{MAX_PASSWORD_LENGTH}자로 입력하세요.')
            if new.strip()!=new or any(ord(c)<32 for c in new): raise PasswordError('새 비밀번호의 앞뒤 공백·제어 문자는 사용할 수 없습니다.')
            if new==DEFAULT_PASSWORD or new==self.initial: raise PasswordError('초기 비밀번호와 다른 비밀번호를 입력하세요.')
            if self.verify(new): raise PasswordError('현재 비밀번호와 다른 비밀번호를 입력하세요.')
            self._write(new)

    def reset(self):
        """Return to the initial password. A fresh hash record still ends sessions issued before the reset."""
        with self.lock:
            if self.initial: self._write(self.initial,reset=True)
            else: self.path.unlink(missing_ok=True)

    def _write(self,password,reset=False):
        salt=secrets.token_bytes(16)
        digest=hashlib.scrypt(password.encode(),salt=salt,dklen=32,**SCRYPT)
        record={'scheme':'scrypt','salt':salt.hex(),'hash':digest.hex(),**SCRYPT,'changed_at':int(time.time()),'reset':reset}
        temporary=self.path.with_name(self.path.name+'.tmp')
        descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(descriptor,'w',encoding='utf-8') as stream: json.dump(record,stream)
        os.replace(temporary,self.path)

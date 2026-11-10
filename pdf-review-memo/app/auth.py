import base64
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import time


class Sessions:
    def __init__(self,root: Path):
        path=root/'.session-key'
        try:
            with path.open('xb') as stream: stream.write(secrets.token_bytes(32))
            path.chmod(0o600)
        except FileExistsError: pass
        self.key=path.read_bytes()

    def issue(self,owner=None):
        data=base64.urlsafe_b64encode(json.dumps({'owner':owner or secrets.token_hex(16),'exp':int(time.time()+604800)}).encode()).decode().rstrip('=')
        signature=hmac.new(self.key,data.encode(),hashlib.sha256).hexdigest()
        return data+'.'+signature

    def owner(self,cookie):
        try:
            data,signature=cookie.split('.',1)
            expected=hmac.new(self.key,data.encode(),hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature,expected): return None
            value=json.loads(base64.urlsafe_b64decode(data+'='*(-len(data)%4)))
            if value['exp']<time.time(): return None
            return value['owner']
        except (AttributeError,ValueError,KeyError,TypeError): return None

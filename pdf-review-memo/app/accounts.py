"""Persistent accounts and a reversible link from browser-owned history."""
from collections import OrderedDict, deque
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .auth import AccessPassword, DEFAULT_PASSWORD, PasswordError, SCRYPT

COOKIE = 'review_session'


def password_hash(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return json.dumps({'salt': salt.hex(), 'hash': digest.hex(), **SCRYPT})


def verify_password(password, record):
    value = json.loads(record)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(value['salt']),
                            n=value['n'], r=value['r'], p=value['p'], dklen=32)
    return hmac.compare_digest(digest.hex(), value['hash'])


def validate_password(password):
    if not 8 <= len(password) <= 256 or password.strip() != password or any(ord(c) < 32 for c in password):
        raise PasswordError('비밀번호는 앞뒤 공백 없이 8~256자로 입력하세요.')
    if password == DEFAULT_PASSWORD:
        raise PasswordError('초기 비밀번호와 다른 비밀번호를 입력하세요.')


def public_user(row):
    return {key: row[key] for key in ('id', 'username', 'is_admin', 'active', 'must_change_password')}


class Credentials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=1, max_length=32)
    password: SecretStr = Field(min_length=1, max_length=256)


class PasswordChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: SecretStr = Field(min_length=1, max_length=256)
    new_password: SecretStr = Field(min_length=8, max_length=256)


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: SecretStr | None = Field(default=None, min_length=8, max_length=256)
    active: bool | None = None


class HistoryAssignment(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class Accounts:
    def __init__(self, store, initial=''):
        self.store = store
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, generation TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS legacy_owners (
                owner TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id))''')
            if not db.execute('SELECT 1 FROM users LIMIT 1').fetchone():
                # Consult the legacy credential only during the first, atomic migration.
                legacy = AccessPassword(store.root, initial)
                record = legacy.record()
                bootstrap_hash = json.dumps(record) if record and not record.get('reset') else password_hash(initial or DEFAULT_PASSWORD)
                admin_id = secrets.token_hex(16)
                db.execute('INSERT INTO users VALUES (?,?,?,?,1,1,?,?)',
                           (admin_id, 'admin', bootstrap_hash, secrets.token_hex(16),
                            int(not legacy.changed), time.time()))
                # Keep original owner values and files untouched; an old image still reads them.
                db.execute('INSERT INTO legacy_owners SELECT owner,? FROM '
                           '(SELECT owner FROM jobs UNION SELECT owner FROM llm_preferences)', (admin_id,))
        self.dummy_hash = password_hash(secrets.token_urlsafe(24))

    def get(self, user_id):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
        return dict(row) if row else None

    def authenticate(self, username, password):
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM users WHERE username=?', (username.casefold(),)).fetchone()
        matched = verify_password(password, row['password_hash'] if row else self.dummy_hash)
        if not row or not row['active'] or not matched:
            raise HTTPException(401, '아이디 또는 비밀번호가 맞지 않습니다.')
        return dict(row)

    def create(self, username, password):
        username = username.casefold()
        if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{2,31}', username):
            raise PasswordError('아이디는 영문·숫자로 시작하는 3~32자의 영문·숫자·점·밑줄·하이픈으로 입력하세요.')
        validate_password(password)
        user_id = secrets.token_hex(16)
        try:
            with self.store.connect() as db:
                db.execute('INSERT INTO users VALUES (?,?,?,?,0,1,1,?)',
                           (user_id, username, password_hash(password), secrets.token_hex(16), time.time()))
        except sqlite3.IntegrityError:
            raise PasswordError('이미 사용 중인 아이디입니다.', 409) from None
        return self.get(user_id)

    def change_password(self, user_id, current, new):
        validate_password(new)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM users WHERE id=? AND active=1', (user_id,)).fetchone()
            if not row or not verify_password(current, row['password_hash']):
                raise PasswordError('현재 비밀번호가 맞지 않습니다.', 403)
            if verify_password(new, row['password_hash']):
                raise PasswordError('현재 비밀번호와 다른 비밀번호를 입력하세요.')
            db.execute('UPDATE users SET password_hash=?,generation=?,must_change_password=0 WHERE id=?',
                       (password_hash(new), secrets.token_hex(16), user_id))

    def update(self, user_id, *, password=None, active=None):
        if password is not None:
            validate_password(password)
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
            if not row:
                raise PasswordError('계정을 찾을 수 없습니다.', 404)
            if row['is_admin']:
                raise PasswordError('admin 비밀번호는 본인의 비밀번호 변경 또는 서버 복구 명령으로 변경하세요.', 403)
            if password is not None:
                db.execute('UPDATE users SET password_hash=?,must_change_password=1 WHERE id=?',
                           (password_hash(password), user_id))
            if active is not None:
                db.execute('UPDATE users SET active=? WHERE id=?', (int(active), user_id))
            db.execute('UPDATE users SET generation=? WHERE id=?', (secrets.token_hex(16), user_id))
        return self.get(user_id)

    def reset_admin(self, initial):
        with self.store.connect() as db:
            db.execute('UPDATE users SET password_hash=?,generation=?,must_change_password=1 WHERE username=?',
                       (password_hash(initial or DEFAULT_PASSWORD), secrets.token_hex(16), 'admin'))

    def users(self):
        with self.store.connect() as db:
            return [public_user(row) for row in db.execute('SELECT * FROM users ORDER BY created,username')]

    def history(self):
        with self.store.connect() as db:
            groups = [dict(row) for row in db.execute('''SELECT l.owner,l.user_id,u.username,
                count(j.id) AS jobs,min(j.created) AS first_created,max(j.created) AS last_created
                FROM legacy_owners l JOIN users u ON u.id=l.user_id
                LEFT JOIN jobs j ON j.owner=l.owner GROUP BY l.owner ORDER BY last_created DESC''')]
            for group in groups:
                group['filenames'] = [row[0] for row in db.execute(
                    'SELECT filename FROM jobs WHERE owner=? ORDER BY created DESC LIMIT 20', (group['owner'],))]
            return groups

    def assign(self, legacy_owner, user_id):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM users WHERE id=? AND active=1', (user_id,)).fetchone():
                raise PasswordError('사용 가능한 계정을 선택하세요.', 404)
            if not db.execute('UPDATE legacy_owners SET user_id=? WHERE owner=?', (user_id, legacy_owner)).rowcount:
                raise PasswordError('이전 기록을 찾을 수 없습니다.', 404)


class AccountAuth:
    def __init__(self, settings, store, sessions):
        self.settings, self.store, self.sessions = settings, store, sessions
        self.accounts = Accounts(store, settings.app_password or settings.app_default_password)
        self.failures = OrderedDict()
        self.lock = threading.Lock()

    def current_user(self, request):
        cookie = request.cookies.get(COOKIE)
        user_id = self.sessions.owner(cookie, kind='account')
        user = self.accounts.get(user_id) if user_id else None
        if user and user['active'] and self.sessions.owner(cookie, user['generation'], kind='account'):
            return user
        return None

    def owner(self, request: Request):
        user = self.current_user(request)
        if not user:
            raise HTTPException(401, '로그인이 필요합니다.')
        return user['id']

    def admin(self, request: Request):
        user = self.current_user(request)
        if not user:
            raise HTTPException(401, '로그인이 필요합니다.')
        if not user['is_admin']:
            raise HTTPException(403, '관리자만 사용할 수 있습니다.')
        return user['id']

    def session(self, response, user_id):
        user = self.accounts.get(user_id)
        token = self.sessions.issue(user_id, user['generation'], kind='account')
        response.set_cookie(COOKIE, token, max_age=604800, httponly=True,
                            samesite='strict', secure=self.settings.cookie_secure)
        return response

    def public(self, request):
        user = self.current_user(request)
        return {'authenticated': bool(user), 'password_required': True, 'account_login': True,
                'password_default': bool(user and user['must_change_password']),
                'user': public_user(user) if user else None}

    def install_routes(self, app):
        @app.post('/api/session')
        def login(request: Request, data: Credentials):
            host = request.client.host if request.client else 'unknown'
            with self.lock:
                now = time.monotonic()
                attempts = self.failures.setdefault(host, deque())
                while attempts and attempts[0] < now - 600:
                    attempts.popleft()
                if len(attempts) >= 30:
                    raise HTTPException(429, '로그인 시도가 많습니다. 10분 후 다시 시도하세요.')
                # Reserve the attempt before scrypt, including concurrent requests.
                attempts.append(now)
                self.failures.move_to_end(host)
                while len(self.failures) > 1024:
                    self.failures.popitem(last=False)
            user = self.accounts.authenticate(data.username, data.password.get_secret_value())
            with self.lock:
                if now in attempts:
                    attempts.remove(now)
            return self.session(JSONResponse({'ok': True, 'user': public_user(user)}), user['id'])

        @app.put('/api/password')
        def change(data: PasswordChange, who=Depends(self.owner)):
            self.accounts.change_password(who, data.current_password.get_secret_value(), data.new_password.get_secret_value())
            return self.session(JSONResponse({'ok': True}), who)

        @app.delete('/api/session')
        def logout():
            response = JSONResponse({'ok': True})
            response.delete_cookie(COOKIE)
            return response

        @app.get('/api/admin/users')
        def users(who=Depends(self.admin)):
            return self.accounts.users()

        @app.post('/api/admin/users', status_code=201)
        def create(data: Credentials, who=Depends(self.admin)):
            return public_user(self.accounts.create(data.username, data.password.get_secret_value()))

        @app.patch('/api/admin/users/{user_id}')
        def update(user_id: str, data: UserUpdate, who=Depends(self.admin)):
            return public_user(self.accounts.update(user_id,
                password=data.password.get_secret_value() if data.password else None, active=data.active))

        @app.get('/api/admin/history')
        def history(who=Depends(self.admin)):
            return self.accounts.history()

        @app.put('/api/admin/history/{legacy_owner}')
        def assign(legacy_owner: str, data: HistoryAssignment, who=Depends(self.admin)):
            self.accounts.assign(legacy_owner, data.user_id)
            return {'ok': True}

        @app.exception_handler(PasswordError)
        async def password_error(request, exc):
            return JSONResponse({'detail': str(exc)}, status_code=exc.status)

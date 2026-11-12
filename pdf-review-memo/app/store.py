import json
from contextlib import contextmanager
from pathlib import Path
import re
import sqlite3
import time

TERMINAL = {'done','partial','failed','cancelled','interrupted'}


class Store:
    def __init__(self, root: Path):
        self.root=root.resolve()
        self.jobs=self.root/'jobs'
        self.jobs.mkdir(parents=True,exist_ok=True)
        self.db=self.root/'jobs.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, filename TEXT NOT NULL, kind TEXT NOT NULL,
                options TEXT NOT NULL, status TEXT NOT NULL, stage TEXT NOT NULL, message TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '', cancel INTEGER NOT NULL DEFAULT 0,
                created REAL NOT NULL, updated REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS llm_preferences (
                owner TEXT PRIMARY KEY, settings TEXT NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS legacy_owners (
                owner TEXT PRIMARY KEY, user_id TEXT NOT NULL)''')

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.db,timeout=30)
        db.row_factory=sqlite3.Row
        try:
            with db: yield db
        finally: db.close()

    def directory(self, job_id):
        if not re.fullmatch(r'[a-f0-9]{32}',job_id): raise ValueError('Invalid job ID')
        path=self.jobs/job_id
        if path.is_symlink(): raise ValueError('Invalid job directory')
        return path

    def llm_preferences(self, owner):
        with self.connect() as db:
            row = db.execute('SELECT settings FROM llm_preferences WHERE owner=? OR owner IN '
                             '(SELECT owner FROM legacy_owners WHERE user_id=?) '
                             'ORDER BY (owner=?) DESC,owner LIMIT 1', (owner,owner,owner)).fetchone()
        return json.loads(row['settings']) if row else None

    def save_llm_preferences(self, owner, settings):
        with self.connect() as db:
            db.execute('INSERT INTO llm_preferences (owner,settings) VALUES (?,?) '
                       'ON CONFLICT(owner) DO UPDATE SET settings=excluded.settings',
                       (owner, json.dumps(settings, ensure_ascii=False)))

    @staticmethod
    def decode(row):
        if row is None: return None
        value=dict(row)
        value['options']=json.loads(value['options'])
        return value

    def create(self, job_id,owner,filename,kind,options,max_queue=50):
        now=time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT count(*) FROM jobs WHERE status NOT IN ('done','partial','failed','cancelled','interrupted')").fetchone()[0]>=max_queue:
                raise ValueError('작업 대기열이 가득 찼습니다. 잠시 후 다시 시도하세요.')
            db.execute("INSERT INTO jobs (id,owner,filename,kind,options,status,stage,message,created,updated) VALUES (?,?,?,?,?,'queued','queued','검토 대기 중',?,?)",
                       (job_id,owner,filename,kind,json.dumps(options,ensure_ascii=False),now,now))

    def get(self,job_id,owner=None):
        with self.connect() as db:
            row=db.execute('SELECT * FROM jobs WHERE id=?'+
                           (' AND (owner=? OR owner IN (SELECT owner FROM legacy_owners WHERE user_id=?))' if owner else ''),
                           (job_id,owner,owner) if owner else (job_id,)).fetchone()
        return self.decode(row)

    def list(self,owner):
        with self.connect() as db:
            rows=db.execute('SELECT * FROM jobs WHERE owner=? OR owner IN '
                            '(SELECT owner FROM legacy_owners WHERE user_id=?) ORDER BY created DESC',(owner,owner)).fetchall()
        return [self.decode(row) for row in rows]

    def update(self,job_id,**values):
        allowed={'status','stage','message','progress','error','cancel'}
        assert set(values)<=allowed
        values['updated']=time.time()
        with self.connect() as db:
            db.execute('UPDATE jobs SET '+','.join(f'{key}=?' for key in values)+' WHERE id=?',(*values.values(),job_id))

    def claim(self):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM jobs WHERE status='queued' AND cancel=0 ORDER BY created LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE jobs SET status='starting',stage='starting',updated=? WHERE id=?",(time.time(),row['id']))
        return self.decode(row)

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='interrupted',stage='interrupted',message='서버 재시작으로 중단되었습니다. 다시 시도할 수 있습니다.',updated=? WHERE status NOT IN ('queued','done','partial','failed','cancelled','interrupted')",(time.time(),))

    def expired(self,hours):
        if hours<=0: return []
        with self.connect() as db:
            rows=db.execute("SELECT * FROM jobs WHERE updated<? AND status IN ('done','partial','failed','cancelled','interrupted')",(time.time()-hours*3600,)).fetchall()
        return [self.decode(row) for row in rows]

    def delete(self,job_id):
        with self.connect() as db: db.execute('DELETE FROM jobs WHERE id=?',(job_id,))

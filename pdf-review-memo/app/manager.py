import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time

from .store import TERMINAL, Store


def terminate(process):
    if os.name=='nt':
        try: subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10)
        except (OSError,subprocess.TimeoutExpired):
            if process.poll() is None: process.kill()
    else:
        try: os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError: pass
    try: process.wait(timeout=10)
    except subprocess.TimeoutExpired: pass


class JobManager:
    def __init__(self,settings,store: Store):
        self.settings,self.store=settings,store
        self.stop_event=threading.Event()
        self.active={}
        self.thread=None

    def start(self):
        self.store.recover()
        self.thread=threading.Thread(target=self.loop,daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread: self.thread.join(timeout=15)

    def spawn(self,job):
        log=(self.store.directory(job['id'])/'runner.log').open('ab')
        env=dict(os.environ)
        for key,value in self.settings.model_dump().items():
            env[key.upper()]=str(value.resolve()) if key=='data_dir' else str(value)
        env['PYTHONIOENCODING']='utf-8'
        flags={'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {'start_new_session':True}
        try:
            process=subprocess.Popen([sys.executable,'-m','app.worker',job['id']],
                cwd=Path(__file__).resolve().parents[1],env=env,stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,**flags)
        except Exception:
            log.close()
            self.store.update(job['id'],status='failed',stage='failed',message='검토 프로세스를 시작하지 못했습니다.')
            return
        self.active[job['id']]=(process,log,time.monotonic())

    def sweep(self):
        for job in self.store.expired(self.settings.retention_hours):
            path=self.store.directory(job['id'])
            try:
                if path.is_dir(): shutil.rmtree(path)
            except OSError: continue
            self.store.delete(job['id'])

    def loop(self):
        last_sweep=0
        try:
            while not self.stop_event.is_set():
                for job_id,(process,log,started) in list(self.active.items()):
                    job=self.store.get(job_id)
                    cancelled=bool(job and job['cancel'])
                    finished=process.poll() is not None
                    timed_out=(not finished and self.settings.job_timeout>0
                               and time.monotonic()-started>self.settings.job_timeout)
                    if not (cancelled or timed_out or finished): continue
                    if not finished or os.name!='nt': terminate(process)
                    if cancelled:
                        self.store.update(job_id,status='cancelled',stage='cancelled',message='사용자가 작업을 취소했습니다.')
                    elif timed_out:
                        self.store.update(job_id,status='failed',stage='failed',
                                          message=f'전체 작업 시간 제한({self.settings.job_timeout}초)을 초과했습니다.')
                    elif job and job['status'] not in TERMINAL:
                        self.store.update(job_id,status='failed',stage='failed',message='검토 프로세스가 예기치 않게 종료되었습니다.')
                    log.close()
                    del self.active[job_id]
                while len(self.active)<self.settings.job_concurrency and not self.stop_event.is_set():
                    job=self.store.claim()
                    if not job: break
                    self.spawn(job)
                if time.monotonic()-last_sweep>300:
                    self.sweep()
                    last_sweep=time.monotonic()
                self.stop_event.wait(.25)
        finally:
            for job_id,(process,log,_) in self.active.items():
                terminate(process)
                log.close()
                self.store.update(job_id,status='interrupted',stage='interrupted',message='서버 종료로 작업이 중단되었습니다. 다시 시도할 수 있습니다.')
            self.active.clear()

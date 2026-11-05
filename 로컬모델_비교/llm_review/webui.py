# -*- coding: utf-8 -*-
"""llm_review 웹 화면.

  python webui.py                  → http://127.0.0.1:8765 (이 PC에서만 접속)
  python webui.py --host 0.0.0.0   → 같은 네트워크의 다른 PC에서도 접속(주의: 인증 없음)

표준 라이브러리만 쓴다(폐쇄망용). 검토 자체는 review.py를 하위 프로세스로 돌리고,
그 표준출력의 '@@EV {json}' 줄로 진행 상황을 계산한다. 중단하면 프로세스 트리를 끝내고,
다시 시작하면 llm_cache.jsonl 덕분에 이미 받은 LLM 답은 다시 묻지 않는다.
"""
import argparse
import collections
import json
import os
import re
import string
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import llm  # noqa: E402
import review  # noqa: E402  (결과 폴더 번호 규칙을 같이 쓴다)

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
SETTINGS = os.path.join(HERE, "webui_settings.json")
DOC_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULTS = {
    "source": os.path.join(DOC_DIR, "특조92개_우선순위.hwpx"),
    "only": "", "model": "gemma4:31b-nvfp4", "server": "http://192.168.50.91:11434",
    "backend": "auto", "api_key": "",
    "out": "", "work": "", "list": "", "no_apply": False, "keep_medium": False, "think": "off", "run": "new",
}

# 파일 하나 안에서 단계가 차지하는 진행 몫(시작, 폭)
STAGES = ["분해", "규칙", "숫자판정", "항목대조", "사업별검토", "정리", "메모삽입"]
SPAN = {"분해": (0.00, 0.02), "규칙": (0.02, 0.02), "숫자판정": (0.04, 0.06), "항목대조": (0.10, 0.04),
        "사업별검토": (0.14, 0.72), "정리": (0.86, 0.02), "메모삽입": (0.88, 0.12)}


def think_of(cfg):
    """설정의 생각 단계. 예전 설정 파일의 true/false도 받는다."""
    v = llm.norm_think(cfg.get("think"))
    v = "off" if v is False else ("on" if v is True else v)
    return v if v in llm.EFFORTS else "off"


def only_of(cfg):
    src = (cfg.get("source") or "").strip().strip('"')
    only = [x for x in re.split(r"[\s,]+", cfg.get("only") or "") if x]
    return only if only and os.path.isdir(src) else None


def default_dirs(cfg, run=None):
    """(결과 폴더, 작업 폴더). run=None이면 설정의 실행 방식, 'resume'이면 가장 최근 결과."""
    src = (cfg.get("source") or "").strip().strip('"')
    run = run or (cfg.get("run") if cfg.get("run") in ("new", "resume") else "new")
    out, work, _ = review.run_dirs(src, cfg.get("model") or "", think_of(cfg), run,
                                   (cfg.get("out") or "").strip() or None, (cfg.get("work") or "").strip() or None,
                                   only_of(cfg))
    return out, work


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            cfg = {**DEFAULTS, **json.load(f)}
        return {**cfg, "think": think_of(cfg)}
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save_settings(cfg):
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)


class Run:
    """실행 하나의 상태. 화면은 1초마다 snapshot()을 받아 그린다."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()
        self.status = "idle"

    def reset(self):
        self.status = "idle"
        self.proc = None
        self.cfg = {}
        self.cmd = []
        self.started = self.ended = None
        self.seq = 0
        self.log = collections.deque(maxlen=5000)
        self.files = []
        self.file_i = 0
        self.file_n = 0
        self.stage = None
        self.stage_done = 0
        self.stage_total = 0
        self.stage_part = self.stage_parts = 0   # 사업 하나 안의 LLM 판단 묶음
        self.stage_since = None
        self.blocks = []
        self.recent = collections.deque(maxlen=300)
        self.by_type = collections.Counter()
        self.by_src = collections.Counter()
        self.n_findings = 0
        self.llm = {"calls": 0, "cached": 0, "sec": 0.0, "tin": 0, "tout": 0, "tthink": 0}
        self.llm_last = collections.deque(maxlen=12)
        self.llm_wait = None      # 지금 답을 기다리는 판단 {"task", "since", "attempt"}
        self.memos = {}
        self.out = self.work = None
        self.samples = collections.deque(maxlen=900)   # (시각, 진행률) — 남은 시간 추정용
        self.error = None

    # ── 로그·이벤트 ────────────────────────────────────────────────────────
    def add_log(self, text, kind="out"):
        self.seq += 1
        self.log.append({"seq": self.seq, "t": time.strftime("%H:%M:%S"), "kind": kind, "text": text})

    def on_event(self, e):
        k = e.get("kind")
        if k == "run":
            self.files = [{"name": n, "state": "wait"} for n in e.get("files", [])]
            self.file_n = len(self.files)
            self.out, self.work = e.get("out"), e.get("work")
            self.add_log(f"▶ 시작: 문서 {self.file_n}개, 모델 {e.get('model')} ({e.get('backend', 'ollama')}), "
                         f"생각 {e.get('think', 'off')}, {review.run_label(e.get('run', 'resume'), e.get('run_no'))}, "
                         f"결과 {self.out}", "ev")
        elif k == "file":
            self.file_i = e["i"]
            if 0 < self.file_i <= len(self.files):
                self.files[self.file_i - 1]["state"] = "run"
            self.blocks, self.stage, self.stage_done, self.stage_total = [], None, 0, 0
            self.add_log(f"▶ [{e['i']}/{e['n']}] {e['name']}", "ev")
        elif k == "stage":
            if e["stage"] != self.stage:
                self.stage_since = time.time()
                self.add_log(f"  · 단계: {e['stage']}", "ev")
            self.stage = e["stage"]
            self.stage_done, self.stage_total = e.get("done", 0), e.get("total", 0)
            self.stage_part, self.stage_parts = e.get("part", 0), e.get("parts", 0)
        elif k == "plan":
            self.blocks = [{"i": b["i"], "title": b["title"], "state": "wait", "findings": 0} for b in e["blocks"]]
            self.add_log(f"  · 사업 {len(self.blocks)}개, 숫자 후보 {e['numeric']}건, 항목 대조 {e['pairs']}건, "
                         f"규칙 지적 {e['rule_findings']}건", "ev")
        elif k == "block":
            i = e["i"] - 1
            if 0 <= i < len(self.blocks):
                self.blocks[i]["state"] = e["state"]
                if "findings" in e:
                    self.blocks[i]["findings"] = e["findings"]
        elif k == "findings":
            fname = self.files[self.file_i - 1]["name"] if 0 < self.file_i <= len(self.files) else ""
            for it in e.get("items", []):
                self.n_findings += 1
                self.by_type[it["type"]] += 1
                self.by_src[it["src"].split(":")[0]] += 1
                self.recent.appendleft({**it, "file": fname, "t": time.strftime("%H:%M:%S")})
        elif k == "llm" and e.get("phase") == "start":
            self.llm_wait = {"task": e.get("task"), "since": time.time(), "attempt": e.get("attempt", 0)}
        elif k == "llm":
            self.llm_wait = None
            if e.get("cached"):
                self.llm["cached"] += 1
            else:
                self.llm["calls"] += 1
                self.llm["sec"] += e.get("sec") or 0
                self.llm["tin"] += e.get("tin") or 0
                self.llm["tout"] += e.get("tout") or 0
                self.llm["tthink"] += e.get("tthink") or 0
            self.llm_last.appendleft({"task": e.get("task"), "sec": e.get("sec"), "cached": e.get("cached"),
                                      "tin": e.get("tin"), "tout": e.get("tout"), "tthink": e.get("tthink"),
                                      "cap": e.get("cap"), "t": time.strftime("%H:%M:%S")})
        elif k == "memos":
            self.memos[e["file"]] = {"count": e["count"], "dropped": e.get("dropped"), "items": e.get("items", [])}
            self.add_log(f"  · 메모 {e['count']}건 정리(버린 지적 {e.get('dropped')}건)", "ev")
        elif k == "file_done":
            i = e.get("i", 0) - 1
            if 0 <= i < len(self.files):
                st = e.get("status", "")
                self.files[i].update({"state": "done" if str(st).startswith(("완료", "메모 없음", "삽입 생략", "같은 파일"))
                                      else "error", "summary": e})
            self.stage = None
            self.add_log(f"  ✔ {e.get('file', '')[:40]}: {e.get('status')} {e.get('insert', '')}", "ev")
        elif k == "end":
            self.add_log("■ 모든 문서 처리 끝", "ev")

    # ── 진행률 ────────────────────────────────────────────────────────────
    def percent(self):
        if self.status == "done":
            return 100.0
        if not self.file_n:
            return 0.0
        n_done = sum(1 for f in self.files if f["state"] in ("done", "error"))
        frac = 0.0
        if self.stage in SPAN and n_done < self.file_n:
            a, w = SPAN[self.stage]
            done = self.stage_done + (self.stage_part / self.stage_parts if self.stage_parts else 0)
            sub = (done / self.stage_total) if self.stage_total else (0.0 if self.stage == "메모삽입" else 1.0)
            frac = a + w * min(1.0, sub)
        return min(99.9, 100.0 * (n_done + frac) / self.file_n)

    def eta(self, p):
        now = time.time()
        self.samples.append((now, p))
        old = next((s for s in self.samples if now - s[0] <= 600), None)   # 최근 10분 속도
        if not old or now - old[0] < 20 or p - old[1] <= 0.05:
            return None
        rate = (p - old[1]) / (now - old[0])
        return (100 - p) / rate

    def snapshot(self, since=0):
        with self.lock:
            p = self.percent()
            eta = self.eta(p) if self.status == "running" else None
            avg = self.llm["sec"] / self.llm["calls"] if self.llm["calls"] else None
            return {
                "status": self.status, "error": self.error,
                "cfg": {**self.cfg, "api_key": "***" if self.cfg.get("api_key") else ""},
                "started": self.started, "ended": self.ended,
                "elapsed": ((self.ended or time.time()) - self.started) if self.started else 0,
                "percent": round(p, 1), "eta": eta,
                "file_i": self.file_i, "file_n": self.file_n, "files": self.files,
                "stage": self.stage, "stage_done": self.stage_done, "stage_total": self.stage_total,
                "stage_part": self.stage_part, "stage_parts": self.stage_parts,
                "stage_elapsed": (time.time() - self.stage_since) if self.stage_since and self.stage else None,
                "stages": STAGES, "blocks": self.blocks,
                "findings": self.n_findings, "by_type": dict(self.by_type), "by_src": dict(self.by_src),
                "recent": list(self.recent)[:80],
                "llm": {**self.llm, "avg": avg}, "llm_last": list(self.llm_last),
                "llm_wait": ({"task": self.llm_wait["task"], "attempt": self.llm_wait["attempt"],
                              "sec": time.time() - self.llm_wait["since"]}
                             if self.llm_wait and self.status == "running" else None),
                "memos": {k: {"count": v["count"], "dropped": v["dropped"]} for k, v in self.memos.items()},
                "out": self.out, "work": self.work,
                "log": [x for x in self.log if x["seq"] > since], "seq": self.seq,
            }

    # ── 실행·중단 ─────────────────────────────────────────────────────────
    def start(self, cfg):
        with self.lock:
            if self.status in ("running", "stopping"):
                raise ValueError("이미 실행 중입니다.")
            src = (cfg.get("source") or "").strip().strip('"')
            if not src or not os.path.exists(src):
                raise ValueError(f"대상이 없습니다: {src}")
            cfg = {**DEFAULTS, **cfg, "source": src}
            cmd = [sys.executable, "-u", os.path.join(HERE, "review.py"), src,
                   "--model", cfg["model"], "--server", cfg["server"],
                   "--backend", cfg["backend"] if cfg.get("backend") in llm.BACKENDS else "auto"]
            if only_of(cfg):
                cmd += ["--only", *only_of(cfg)]
            cfg["run"] = cfg.get("run") if cfg.get("run") in ("new", "resume") else "new"
            cmd += ["--run", cfg["run"]]
            for key in ("out", "work", "list"):
                if (cfg.get(key) or "").strip():
                    cmd += [f"--{key}", cfg[key].strip().strip('"')]
            for key, flag in (("no_apply", "--no-apply"), ("keep_medium", "--keep-medium")):
                if cfg.get(key):
                    cmd.append(flag)
            cfg["think"] = think_of(cfg)
            if cfg["think"] != "off":
                cmd += ["--think", cfg["think"]]
            self.reset()
            self.cfg, self.cmd = cfg, cmd
            self.out, self.work = default_dirs(cfg)
            self.status = "running"
            self.started = time.time()
            self.add_log("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd), "cmd")
            flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            self.proc = subprocess.Popen(cmd, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, encoding="utf-8", errors="replace", bufsize=1,
                                         env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                                  LLM_API_KEY=(cfg.get("api_key") or "").strip()), creationflags=flags)
            save_settings(cfg)
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _reader(self, proc):
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            with self.lock:
                if line.startswith("@@EV "):
                    try:
                        self.on_event(json.loads(line[5:]))
                    except (ValueError, KeyError, TypeError) as ex:
                        self.add_log(f"(이벤트 해석 실패: {ex})", "err")
                elif line.strip():
                    self.add_log(line, "err" if re.search(r"Traceback|Error|오류", line) else "out")
        rc = proc.wait()
        with self.lock:
            self.ended = time.time()
            if self.status == "stopping":
                self.status = "stopped"
                self.add_log("■ 사용자가 중단했습니다. 다시 시작하면 받은 LLM 답을 재사용해 이어서 합니다.", "ev")
            elif rc == 0:
                self.status = "done"
            else:
                self.status = "failed"
                self.error = f"review.py 종료 코드 {rc}"
                self.add_log(f"■ 비정상 종료(종료 코드 {rc})", "err")

    def stop(self):
        with self.lock:
            if self.status != "running" or not self.proc:
                return False
            self.status = "stopping"
            pid = self.proc.pid
            self.add_log("■ 중단 요청 — 하위 프로세스까지 끝냅니다", "ev")
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            self.proc.kill()
        return True


RUN = Run()


# ── 보조 API ──────────────────────────────────────────────────────────────
def browse(path):
    path = (path or "").strip().strip('"')
    drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")] if os.name == "nt" else ["/"]
    if not path:
        path = DOC_DIR
    if os.path.isfile(path):
        path = os.path.dirname(path)
    dirs, files = [], []
    try:
        for name in sorted(os.listdir(path), key=str.lower):
            full = os.path.join(path, name)
            if os.path.isdir(full):
                if not name.startswith((".", "$")):
                    dirs.append(name)
            elif name.lower().endswith((".hwp", ".hwpx", ".txt", ".csv")):
                files.append({"name": name, "size": os.path.getsize(full)})
    except OSError as ex:
        return {"path": path, "error": str(ex), "dirs": [], "files": [], "drives": drives,
                "parent": os.path.dirname(path.rstrip("\\/"))}
    return {"path": path, "parent": os.path.dirname(path.rstrip("\\/")) or path, "dirs": dirs, "files": files,
            "drives": drives}


# ── 윈도우 기본 열기 창 ───────────────────────────────────────────────────
# tkinter는 윈도우에서 탐색기와 같은 기본 대화상자를 쓴다. 서버 스레드에서 Tk를 돌리면
# 꼬이기 쉬우므로 창 하나마다 짧은 하위 프로세스로 띄운다.
_PICK_CODE = r'''
import json, sys, tkinter as tk
from tkinter import filedialog
a = json.loads(sys.argv[1])
root = tk.Tk(); root.withdraw(); root.attributes("-topmost", True); root.update()
kw = {"parent": root, "title": a["title"]}
if a["dir"]:
    kw["initialdir"] = a["dir"]
if a["kind"] == "folder":
    r = filedialog.askdirectory(mustexist=True, **kw)
else:
    r = filedialog.askopenfilename(initialfile=a["file"], filetypes=[tuple(t) for t in a["types"]], **kw)
root.destroy()
sys.stdout.write(json.dumps({"path": r or ""}))
'''
_PICK_KINDS = {
    "file": ("검토할 한글 문서 고르기", [("한글 문서", "*.hwp *.hwpx"), ("모든 파일", "*.*")]),
    "folder": ("검토할 폴더 고르기", []),
    "list": ("신청 목록 파일 고르기", [("목록", "*.txt *.csv"), ("모든 파일", "*.*")]),
}
_PICK_LOCK = threading.Lock()


def pick(kind, initial=""):
    """윈도우 열기 창을 띄우고 고른 경로를 돌려준다. 취소하면 path가 빈 문자열."""
    if os.name != "nt":
        raise ValueError("윈도우에서만 기본 열기 창을 쓸 수 있습니다")
    if kind not in _PICK_KINDS:
        raise ValueError(f"모르는 종류: {kind}")
    if not _PICK_LOCK.acquire(blocking=False):
        raise ValueError("열기 창이 이미 떠 있습니다. 작업 표시줄에서 찾아 닫아 주세요")
    try:
        title, types = _PICK_KINDS[kind]
        p = (initial or "").strip().strip('"')
        d, f = (p, "") if os.path.isdir(p) else (os.path.dirname(p), os.path.basename(p))
        if not os.path.isdir(d):
            d, f = "", ""
        arg = json.dumps({"kind": "folder" if kind == "folder" else "file", "title": title,
                          "types": types, "dir": d, "file": f})
        r = subprocess.run([sys.executable, "-c", _PICK_CODE, arg], capture_output=True, text=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise ValueError("열기 창을 띄우지 못했습니다: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        path = json.loads(r.stdout or "{}").get("path", "")
        return {"path": os.path.normpath(path) if path else ""}
    finally:
        _PICK_LOCK.release()


def models(server, backend="auto", api_key=""):
    # 서버가 꺼져 있어도 화면은 떠야 하므로 list_models는 예외 대신 error를 채운다
    backend = backend if backend in llm.BACKENDS else "auto"
    return llm.list_models(server or DEFAULTS["server"], backend, api_key=(api_key or "").strip())


def outputs(cfg):
    out, work = RUN.out or default_dirs(cfg, "resume")[0], RUN.work or default_dirs(cfg, "resume")[1]
    files = []
    if out and os.path.isdir(out):
        for n in sorted(os.listdir(out)):
            p = os.path.join(out, n)
            if os.path.isfile(p):
                files.append({"name": n, "mb": round(os.path.getsize(p) / 2 ** 20, 1),
                              "mtime": time.strftime("%m-%d %H:%M", time.localtime(os.path.getmtime(p)))})
    return {"out": out, "work": work, "files": files}


def memos_of(cfg, name):
    if name in RUN.memos:
        return RUN.memos[name]["items"]
    work = RUN.work or default_dirs(cfg, "resume")[1]
    p = os.path.join(work, name, "memos.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path in ("/", "/index.html"):
            with open(os.path.join(WEB, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if u.path == "/api/state":
            return self._send(200, RUN.snapshot(int(q.get("since", 0) or 0)))
        if u.path == "/api/settings":
            cfg = load_settings()
            out, work = default_dirs(cfg)
            return self._send(200, {**cfg, "_out": out, "_work": work})
        if u.path == "/api/browse":
            return self._send(200, browse(q.get("path")))
        if u.path == "/api/models":
            return self._send(200, models(q.get("server"), q.get("backend", "auto"), q.get("api_key", "")))
        if u.path == "/api/outputs":
            return self._send(200, outputs(RUN.cfg or load_settings()))
        if u.path == "/api/memos":
            return self._send(200, {"items": memos_of(RUN.cfg or load_settings(), q.get("file", ""))})
        if u.path == "/api/defaults":
            cfg = {**DEFAULTS, **{k: q[k] for k in q}}
            out, work = default_dirs(cfg)
            return self._send(200, {"out": out, "work": work})
        return self._send(404, {"error": "없는 주소"})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            if u.path == "/api/start":
                RUN.start(self._body())
                return self._send(200, {"ok": True})
            if u.path == "/api/stop":
                return self._send(200, {"ok": RUN.stop()})
            if u.path == "/api/pick":
                # 창은 서버 PC 화면에 뜨므로, 다른 PC에서 접속했으면 화면 안 찾아보기를 쓰게 한다
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._send(409, {"error": "remote"})
                b = self._body()
                return self._send(200, pick(b.get("kind"), b.get("initial", "")))
            if u.path == "/api/open":
                what = self._body().get("what")
                cfg = RUN.cfg or load_settings()
                path = {"out": RUN.out or default_dirs(cfg, "resume")[0],
                        "work": RUN.work or default_dirs(cfg, "resume")[1]}.get(what)
                if path and os.path.isdir(path) and os.name == "nt":
                    os.startfile(path)
                    return self._send(200, {"ok": True})
                return self._send(400, {"error": f"폴더가 아직 없습니다: {path}"})
        except ValueError as ex:
            return self._send(400, {"error": str(ex)})
        return self._send(404, {"error": "없는 주소"})


def main():
    ap = argparse.ArgumentParser(description="llm_review 웹 화면")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8795)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '') else args.host}:{args.port}"
    print(f"웹 화면: {url}  (끝내려면 Ctrl+C)", flush=True)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        RUN.stop()


if __name__ == "__main__":
    main()

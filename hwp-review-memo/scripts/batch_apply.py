# -*- coding: utf-8 -*-
"""batch_apply.py — 여러 문서에 검토 메모를 순서대로 삽입한다.

작업 폴더 규칙:
  <작업루트>/<원본 파일명(확장자 제외)>/memos.json   (없거나 [] 이면 건너뜀)

사용:
  python batch_apply.py "원본폴더" "작업루트" -o "출력폴더" [--only 01 02 ...] [--fast]

한글 COM은 한 번에 하나만 돌려야 하므로 문서를 하나씩 처리한다.
결과는 <작업루트>/batch_log.jsonl 에 한 줄씩 쌓인다.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import hwpx_doc  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="검토 메모 일괄 삽입")
    ap.add_argument("srcdir", help="원본 문서 폴더")
    ap.add_argument("workroot", help="문서별 작업 폴더의 상위 폴더")
    ap.add_argument("-o", "--outdir", required=True, help="결과 폴더")
    ap.add_argument("--only", nargs="*", default=None,
                    help="파일명이 이 문자열로 시작하는 문서만(예: 01 02)")
    ap.add_argument("--fast", action="store_true", help="왕복 검증 생략")
    ap.add_argument("--no-report", action="store_true", help="결과보고서 생략")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    files = sorted(f for f in glob.glob(os.path.join(args.srcdir, "*"))
                   if f.lower().endswith((".hwp", ".hwpx")))
    if args.only:
        files = [f for f in files if os.path.basename(f).startswith(tuple(args.only))]
    log = os.path.join(args.workroot, "batch_log.jsonl")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    done = failed = skipped = 0
    for src in files:
        stem = os.path.splitext(os.path.basename(src))[0]
        wd = os.path.join(args.workroot, stem)
        memos = os.path.join(wd, "memos.json")
        try:
            n = len(hwpx_doc.read_json_any(memos))
        except (OSError, ValueError):
            n = 0
        if n == 0:
            skipped += 1
            print(f"건너뜀(메모 없음): {stem}")
            continue
        cmd = [sys.executable, os.path.join(HERE, "run_review.py"), src, memos, "--apply",
               "-o", args.outdir, "--workdir", os.path.join(wd, "_insert")]
        if args.fast:
            cmd.append("--fast")
        if args.no_report:
            cmd.append("--no-report")
        t0 = time.time()
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env)
        out = p.stdout + p.stderr
        line = next((l.strip() for l in out.splitlines() if "앵커유일" in l), "")
        rec = {"file": os.path.basename(src), "memos": n, "rc": p.returncode,
               "sec": round(time.time() - t0), "result": line, "tail": out[-1500:]}
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if p.returncode == 0:
            done += 1
        else:
            failed += 1
        print(f"{'OK ' if p.returncode == 0 else 'ERR'} {stem[:50]}  {line}  ({rec['sec']}s)", flush=True)
    print(f"\n완료 {done} / 실패 {failed} / 메모 없음 {skipped}  (로그: {log})")
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())

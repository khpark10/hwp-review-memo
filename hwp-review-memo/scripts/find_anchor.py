# -*- coding: utf-8 -*-
"""find_anchor.py — 앵커를 한글을 열지 않고 미리 점검한다.

full_text(문서 전체를 이어 붙인 문자열)만 보면 두 문단에 걸친 문구나
탭·고정폭 빈칸·강제 줄바꿈을 건너는 문구도 '유일'로 통과하지만,
한글 찾기는 이런 문구를 찾지 못한다. 여기서는 문단 단위로 다시 센다.

사용:
  python find_anchor.py "문서.hwpx" memos.json        # 메모 앵커 일괄 점검
  python find_anchor.py "문서.hwpx" --key "찾을 문구"   # 원문 주변 보기(여러 번 지정 가능)
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwpx_doc
from extract import ensure_hwpx


def main():
    ap = argparse.ArgumentParser(description="앵커 문단 단위 점검")
    ap.add_argument("source", help="문서(.hwp/.hwpx)")
    ap.add_argument("memos", nargs="?", help="memos.json")
    ap.add_argument("--key", action="append", default=[], help="원문 주변을 볼 문구")
    ap.add_argument("--workdir", default=None, help=".hwp 변환본을 둘 폴더")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    src = os.path.abspath(args.source)
    hwpx = ensure_hwpx(src, args.workdir or os.path.dirname(src))
    full = hwpx_doc.full_text(hwpx)
    paras = hwpx_doc.paragraph_texts(hwpx)

    for key in args.key:
        c_full = full.count(key)
        c_para = sum(p.count(key) for p in paras)
        print(f"[{key}] 전체 {c_full}회 / 문단 안 {c_para}회")
        for p in paras:
            i = p.find(key)
            if i >= 0:
                print("   …" + p[max(0, i - 30):i + len(key) + 30].replace("\x00", "¤") + "…")

    if not args.memos:
        return 0
    memos = hwpx_doc.read_json_any(args.memos)
    if isinstance(memos, dict):
        memos = memos.get("memos", [])
    bad = 0
    for m in memos:
        a = (m.get("anchor") or "").strip()
        c_para = sum(p.count(a) for p in paras)
        if c_para == 1:
            continue
        bad += 1
        c_full = full.count(a)
        if c_para == 0 and c_full:
            why = "문단 경계 또는 탭·빈칸·줄바꿈 제어문자에 걸침"
        elif c_para == 0:
            why = "본문에 없음(줄머리 기호·특수공백·추출 표시 확인)"
        else:
            why = f"{c_para}회 등장"
        print(f"  ✗ {why}: {a}")
    print(f"앵커 {len(memos)}건 중 문제 {bad}건")
    return 0 if bad == 0 else 2


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""compare_results.py — Claude 결과(기준)와 다른 모델 결과의 메모를 문서별로 비교한다.

두 결과 모두 같은 원본에 메모만 붙인 파일이므로, 메모가 붙은 '본문 문단의 순번'으로 위치를 맞춘다.
- 같은 위치: 같은 문단에 붙은 메모
- 가까운 위치: 문단 순번 차이가 ±2 이내(예: '바로 아래 줄의 …'처럼 옆 문단에 붙인 경우)

사용:
  python compare_results.py --other ..\\오타점검_qwen --name qwen
  python compare_results.py --base ..\\오타점검 --other ..\\오타점검_gemma --name gemma --only 07 13 61
결과: 이 스크립트 폴더에 비교_<이름>_요약.csv, 비교_<이름>_상세.csv (Excel에서 바로 열림)
"""
import argparse
import csv
import glob
import os
import re
import sys
import zipfile

from lxml import etree

P = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
HERE = os.path.dirname(os.path.abspath(__file__))
NEAR = 2


def is_memo(el):
    return el.tag == P + "fieldBegin" and (el.get("type") or "").upper() == "MEMO"


def inside_memo(el):
    a = el.getparent()
    while a is not None:
        if is_memo(a):
            return True
        a = a.getparent()
    return False


def para_text(p):
    out = []
    for run in p.findall(P + "run"):
        for ch in run:
            if ch.tag == P + "t":
                out.append((ch.text or "") + "".join(c.tail or "" for c in ch))
    return "".join(out).strip()


def memos_of(path):
    """[(문단 순번, 문단 글, 유형, 메모 내용)]"""
    root = etree.fromstring(zipfile.ZipFile(path).read("Contents/section0.xml"))
    order, out = {}, []
    for p in root.iter(P + "p"):
        if not inside_memo(p):
            order[p] = len(order)
    for fb in root.iter(P + "fieldBegin"):
        if not is_memo(fb):
            continue
        p = fb.getparent()
        while p is not None and p.tag != P + "p":
            p = p.getparent()
        text = " ".join("".join(t.itertext()) for t in fb.iter(P + "t")).strip()
        m = re.match(r"\[검토-([^\]]+)\]", text)
        out.append((order.get(p, -1), para_text(p) if p is not None else "", m.group(1) if m else "", text))
    return sorted(out)


def index(folder):
    found = {}
    for f in glob.glob(os.path.join(folder, "*_검토메모.hwpx")):
        found[os.path.basename(f).split("_")[0]] = f
    return found


def main():
    ap = argparse.ArgumentParser(description="모델별 검토 메모 비교")
    ap.add_argument("--base", default=os.path.join(HERE, "..", "오타점검"), help="기준 결과 폴더(기본: ..\\오타점검)")
    ap.add_argument("--other", required=True, help="비교할 결과 폴더(예: ..\\오타점검_qwen)")
    ap.add_argument("--name", required=True, help="결과 파일 이름에 붙일 모델 이름")
    ap.add_argument("--only", nargs="*", help="비교할 문서 번호(예: 07 13 61). 없으면 기준 폴더 전체")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    base, other = index(args.base), index(args.other)
    nums = args.only or sorted(set(base) | set(other))
    summary, detail = [], []
    tot = dict(b=0, o=0, same=0, near=0)
    for n in nums:
        bm = memos_of(base[n]) if n in base else []
        om = memos_of(other[n]) if n in other else []
        used = set()
        same = near = 0
        for bi, (bp, btxt, btype, bmemo) in enumerate(bm):
            best = None
            for oi, (op, *_rest) in enumerate(om):
                if oi in used:
                    continue
                d = abs(op - bp)
                if d <= NEAR and (best is None or d < best[1]):
                    best = (oi, d)
            if best:
                used.add(best[0])
                o = om[best[0]]
                kind = "같은 위치" if best[1] == 0 else "가까운 위치"
                same += best[1] == 0
                near += best[1] > 0
                detail.append([n, kind, bp, btxt[:60], btype, bmemo, o[0], o[2], o[3]])
            else:
                detail.append([n, "기준에만", bp, btxt[:60], btype, bmemo, "", "", ""])
        for oi, (op, otxt, otype, omemo) in enumerate(om):
            if oi not in used:
                detail.append([n, f"{args.name}에만", op, otxt[:60], "", "", op, otype, omemo])
        status = "" if n in other else "결과 파일 없음(0건이거나 미실행)"
        summary.append([n, len(bm), len(om), same, near, len(bm) - same - near, len(om) - same - near,
                        sum(1 for m in bm if m[2] == "수치"), sum(1 for m in om if m[2] == "수치"), status])
        tot["b"] += len(bm); tot["o"] += len(om); tot["same"] += same; tot["near"] += near

    s_path = os.path.join(HERE, f"비교_{args.name}_요약.csv")
    d_path = os.path.join(HERE, f"비교_{args.name}_상세.csv")
    with open(s_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["번호", "기준 메모", f"{args.name} 메모", "같은 위치", "가까운 위치(±2문단)",
                    "기준에만", f"{args.name}에만", "기준 수치 메모", f"{args.name} 수치 메모", "비고"])
        w.writerows(summary)
        w.writerow(["합계", tot["b"], tot["o"], tot["same"], tot["near"],
                    tot["b"] - tot["same"] - tot["near"], tot["o"] - tot["same"] - tot["near"], "", "", ""])
    with open(d_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["번호", "구분", "기준 문단 순번", "문단 글(앞 60자)", "기준 유형", "기준 메모",
                    f"{args.name} 문단 순번", f"{args.name} 유형", f"{args.name} 메모"])
        w.writerows(detail)
    matched = tot["same"] + tot["near"]
    print(f"문서 {len(nums)}개 | 기준 메모 {tot['b']} / {args.name} 메모 {tot['o']} | "
          f"같은 위치 {tot['same']}, 가까운 위치 {tot['near']} "
          f"(기준 대비 {matched / tot['b'] * 100 if tot['b'] else 0:.0f}%)")
    print(f"저장: {s_path}\n      {d_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

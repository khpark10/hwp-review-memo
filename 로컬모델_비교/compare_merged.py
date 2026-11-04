# -*- coding: utf-8 -*-
"""compare_merged.py — 사업 여러 개가 합쳐진 한 파일에서, 기준(Claude) 메모와 다른 모델 메모를 사업별로 맞대어 본다.

두 파일 모두 같은 원본에 메모만 붙였으므로 '본문 문단 순번'이 같다. 사업 경계는 사전검증사항 제목 문단으로 나눈다.
같은 사업 안에서 (문단 거리, 메모 속 숫자, 글 유사도)로 짝을 짓고, 짝이 없으면 '기준에만'(다른 모델이 놓침 후보) /
'<이름>에만'(오탐 또는 추가 발견 후보)으로 남긴다. 판정 열은 사람이(또는 Claude가) 채운다.

사용:
  python compare_merged.py --base "..\\특조92개_우선순위_검토메모1.hwpx" ^
      --other "..\\오타점검_gemma4-31b-nvfp4\\특조92개_우선순위_검토메모.hwpx" --name gemma
결과: 이 폴더에 비교92_<이름>_상세.csv, 비교92_<이름>_사업별.csv
"""
import argparse
import csv
import difflib
import json
import os
import re
import sys
import zipfile

from lxml import etree

P = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
HERE = os.path.dirname(os.path.abspath(__file__))
PRECHECK = "특별조정교부금신청사업사전검증사항"


def sq(s):
    return re.sub(r"\s+", "", s or "")


def is_memo(el):
    return el.tag == P + "fieldBegin" and (el.get("type") or "").upper() == "MEMO"


def para_text(p):
    out = []
    for run in p.findall(P + "run"):
        for ch in run:
            if ch.tag == P + "t":
                out.append((ch.text or "") + "".join(c.tail or "" for c in ch))
    return "".join(out).strip()


def load(path):
    """본문 문단 목록(메모 속 문단 제외)과 메모 목록 [(문단 순번, 유형, 내용)]."""
    root = etree.fromstring(zipfile.ZipFile(path).read("Contents/section0.xml"))
    in_memo = set()
    for fb in root.iter(P + "fieldBegin"):
        if is_memo(fb):
            in_memo.update(fb.iter(P + "p"))
    paras, order = [], {}
    for p in root.iter(P + "p"):
        if p not in in_memo:
            order[p] = len(paras)
            paras.append(para_text(p))
    memos = []
    for fb in root.iter(P + "fieldBegin"):
        if not is_memo(fb):
            continue
        p = fb.getparent()
        while p is not None and p.tag != P + "p":
            p = p.getparent()
        text = "".join("".join(t.itertext()) for t in fb.iter(P + "t")).strip()
        m = re.match(r"\[검토-([^\]]+)\]", text)
        memos.append({"pi": order.get(p, -1), "type": m.group(1) if m else "", "text": text})
    return paras, sorted(memos, key=lambda x: x["pi"])


def load_memos_json(path, paras):
    """llm_review의 memos.json(한글 삽입 전 판정 결과). 앵커는 문서 전체에서 유일하므로 그 문단을 찾는다."""
    items = json.load(open(path, encoding="utf-8"))
    sqp = [sq(t) for t in paras]
    out = []
    for it in items:
        a = it["anchor"]
        pi = next((i for i, t in enumerate(paras) if a in t), None)
        if pi is None:
            sa = sq(a)
            pi = next((i for i, t in enumerate(sqp) if sa and sa in t), -1)
        out.append({"pi": pi, "type": it.get("type", ""), "text": it["text"], "src": it.get("source", "")})
    return sorted(out, key=lambda x: x["pi"])


def block_starts(paras):
    st = [i for i, t in enumerate(paras) if sq(t) == PRECHECK]
    if st and st[0] > 0:
        st[0] = 0
    return st or [0]


def block_of(starts, pi):
    k = 0
    for i, s in enumerate(starts):
        if pi >= s:
            k = i
    return k + 1


def nums(s):
    """메모 속 의미 있는 숫자(쉼표 제거, 2자리 이상 또는 소수)."""
    out = set()
    for x in re.findall(r"\d[\d,]*(?:\.\d+)?", s):
        x = x.replace(",", "").rstrip(".")
        if len(x) >= 2 or "." in x:
            out.add(x.lstrip("0") or "0")
    return out


def body(s):
    return sq(re.sub(r"\[검토-[^\]]+\]", "", s))


def score(a, b):
    d = abs(a["pi"] - b["pi"])
    na, nb = nums(a["text"]), nums(b["text"])
    shared = len(na & nb)
    sim = difflib.SequenceMatcher(None, body(a["text"])[:200], body(b["text"])[:200]).ratio()
    s = 0.0
    s += 3 if d == 0 else 2 if d <= 2 else 1 if d <= 8 else 0
    s += min(shared, 3) * 1.5
    s += sim * 4
    if a["type"] == b["type"]:
        s += 0.5
    return s, d, shared, sim


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--other", required=True)
    ap.add_argument("--name", default="other")
    ap.add_argument("--orig", help="--other가 memos.json일 때 원본 파일(기준 파일에 목차 등이 추가된 경우 필요)")
    ap.add_argument("--titles", help="사업명 목록 json(없으면 사전검증사항 다음 문단에서 추정)")
    ap.add_argument("--min", type=float, default=4.0, help="짝으로 볼 최소 점수")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    bp, bm = load(args.base)
    if args.other.lower().endswith(".json"):
        # 앵커는 '원본'에서 유일하다. 기준 파일에 목차 등이 더 들어갔으면 원본에서 찾은 뒤 기준 문단 번호로 옮긴다.
        src = load(args.orig)[0] if args.orig else bp
        om = load_memos_json(args.other, src)
        if args.orig:
            sm = difflib.SequenceMatcher(None, src, bp, autojunk=False)
            shift = {}
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                if tag == "equal":
                    for k in range(i2 - i1):
                        shift[i1 + k] = j1 + k
            for m in om:
                m["pi"] = shift.get(m["pi"], -1) if m["pi"] >= 0 else -1
        op = bp
        lost = [m for m in om if m["pi"] < 0]
        if lost:
            print(f"주의: 원문에서 앵커를 못 찾은 메모 {len(lost)}건")
    else:
        op, om = load(args.other)
    if len(bp) != len(op):
        print(f"주의: 본문 문단 수가 다릅니다(기준 {len(bp)}, {args.name} {len(op)}). 문단 거리가 틀릴 수 있습니다.")
    starts = block_starts(bp)
    titles = {}
    if args.titles:
        titles = {int(k): v for k, v in json.load(open(args.titles, encoding="utf-8")).items()}
    for k, s in enumerate(starts, 1):
        if k not in titles:
            nxt = next((t for t in bp[s + 1:s + 60] if t and len(t) > 4 and PRECHECK not in sq(t)
                        and not t.startswith(("□", "○", "※", "구분", "사업명"))), "")
            titles[k] = nxt[:40]
    for m in bm:
        m["blk"] = block_of(starts, m["pi"])
    for m in om:
        m["blk"] = block_of(block_starts(op), m["pi"])

    # 사업마다 점수 높은 짝부터
    rows, used_b, used_o = [], set(), set()
    cand = []
    for i, a in enumerate(bm):
        for j, b in enumerate(om):
            if a["blk"] != b["blk"]:
                continue
            s, d, shared, sim = score(a, b)
            if s >= args.min:
                cand.append((s, i, j, d, shared, sim))
    cand.sort(reverse=True)
    pair = {}
    for s, i, j, d, shared, sim in cand:
        if i in used_b or j in used_o:
            continue
        used_b.add(i)
        used_o.add(j)
        pair[i] = (j, s, d, shared, sim)

    for i, a in enumerate(bm):
        if i in pair:
            j, s, d, shared, sim = pair[i]
            b = om[j]
            rows.append([a["blk"], titles.get(a["blk"], ""), "둘 다", a["type"], a["text"], b["type"], b["text"],
                         a["pi"], b["pi"], round(s, 1), bp[a["pi"]][:80] if a["pi"] >= 0 else "", b.get("src", "")])
        else:
            rows.append([a["blk"], titles.get(a["blk"], ""), "기준에만", a["type"], a["text"], "", "",
                         a["pi"], "", "", bp[a["pi"]][:80] if a["pi"] >= 0 else "", ""])
    for j, b in enumerate(om):
        if j not in used_o:
            rows.append([b["blk"], titles.get(b["blk"], ""), f"{args.name}에만", "", "", b["type"], b["text"],
                         "", b["pi"], "", op[b["pi"]][:80] if b["pi"] >= 0 else "", b.get("src", "")])
    rows.sort(key=lambda r: (r[0], r[7] if r[7] != "" else r[8]))

    det = os.path.join(HERE, f"비교92_{args.name}_상세.csv")
    with open(det, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["사업", "사업명", "구분", "기준 유형", "기준 메모", f"{args.name} 유형", f"{args.name} 메모",
                    "기준 문단", f"{args.name} 문단", "짝 점수", "메모가 붙은 문단", f"{args.name} 출처"])
        w.writerows(rows)

    per = {}
    for r in rows:
        d = per.setdefault(r[0], {"title": r[1], "둘 다": 0, "기준에만": 0, f"{args.name}에만": 0})
        d[r[2]] += 1
    summ = os.path.join(HERE, f"비교92_{args.name}_사업별.csv")
    with open(summ, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["사업", "사업명", "둘 다", "기준에만", f"{args.name}에만"])
        for k in sorted(per):
            d = per[k]
            w.writerow([k, d["title"], d["둘 다"], d["기준에만"], d[f"{args.name}에만"]])

    nb, no = len(bm), len(om)
    both = len(pair)
    print(f"사업 {len(starts)}개 | 기준 메모 {nb} | {args.name} 메모 {no} | 둘 다 {both} | 기준에만 {nb - both} | "
          f"{args.name}에만 {no - both}")
    print("→", det)
    print("→", summ)


if __name__ == "__main__":
    main()

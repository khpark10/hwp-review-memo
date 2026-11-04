# -*- coding: utf-8 -*-
"""check_numbers.py — 숫자 오류 '후보'를 기계적으로 뽑는다(한글을 열지 않음).

1) 산식 재계산: 한 줄(셀 안 한 문단) 안의 `a × b … = c` / `≒ c` 를 다시 계산해
   결과가 맞지 않으면 보고한다. 천원·백만원·원·만원, %, 1.17 같은 계수를 처리한다.
2) 재원계획표 점검: 머리글에 '총사업비'와 '기 투 자'가 있는 표에서
   계 = 재원별 합 = 공정별 합, 행마다 총사업비 = 기투자 + 소요액 + 향후투자,
   소요액 = 확보 + 미확보 인지 본다. 빈 '계' 행, 머리글 연도도 보고한다.

출력은 후보일 뿐이다. 반올림·올림 관례, 의도된 생략, 단위 표기를 원문에서 확인한 뒤
근거가 분명한 것만 메모로 옮긴다. 모델이 암산하지 않도록 돕는 도구다.

사용:
  python check_numbers.py "문서.hwpx"            # .hwp면 --workdir에 변환본을 만든다
  python check_numbers.py "_review/full.txt"      # 이미 만든 덤프를 바로 점검
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
UNIT = r"백만원|백만|천원|만원|원|%"
OP = r"[×xX*✕]"
# 숫자 + 단위 + 단위 뒤 꼬리(/㎡, m(양방향) 등). 꼬리에 숫자가 들어가면
# '(100W):2,500천원'처럼 앞 괄호의 숫자를 식에 끌어들이므로 숫자는 뺀다.
TERM = rf"(?:{NUM})\s*(?:{UNIT})?[^\s\d×xX*✕÷=≒~]{{0,10}}"
# 숫자(+단위)와 곱셈/나눗셈 연산자가 이어진 왼쪽 식 + '=' 또는 '≒' + 결과
EXPR = re.compile(
    rf"(?P<lhs>{TERM}(?:\s*(?:{OP}|÷)\s*\(?{TERM}\)?)+)\s*(?P<eq>=|≒)\s*(?P<rhs>{NUM})\s*(?P<runit>{UNIT})?")
TOKEN = re.compile(rf"(÷)?\s*\(?(?P<n>{NUM})\s*(?P<u>{UNIT})?")

SCALE = {"원": 1, "만원": 1e4, "천원": 1e3, "백만원": 1e6, "백만": 1e6}


def to_float(s):
    return float(s.replace(",", ""))


def evaluate(lhs):
    """왼쪽 식의 값과 금액 단위(가장 먼저 나온 원 단위)를 돌려준다."""
    value, money = 1.0, None
    for m in TOKEN.finditer(lhs):
        n = to_float(m.group("n"))
        u = m.group("u")
        if u == "%":
            n /= 100
        elif u in SCALE and money is None:
            money = u
        value = value / n if m.group(1) else value * n
    return value, money


def check_formulas(lines, tol=0.02):
    out = []
    for no, line in enumerate(lines, 1):
        for seg in re.split(r"\s*(?:⏎|↵|\|)\s*", line):
            for m in EXPR.finditer(seg):
                lhs, rhs = m.group("lhs"), to_float(m.group("rhs"))
                if len(TOKEN.findall(lhs)) < 2:
                    continue
                val, money = evaluate(lhs)
                runit = m.group("runit")
                if runit in SCALE and money:
                    cands = [val * SCALE[money] / SCALE[runit]]
                elif money and not runit:
                    # 결과에 단위가 없으면(예: '375천원×60㎡×1.17 = 26') 흔한 단위를 모두 시험한다
                    cands = [val * SCALE[money] / SCALE[u] for u in ("원", "천원", "백만원")]
                else:
                    cands = [val]
                if rhs == 0 or not any(cands):
                    continue
                val = min(cands, key=lambda c: abs(c - rhs))
                rel = abs(val - rhs) / max(abs(rhs), 1e-9)
                # 1 단위 미만 차이는 올림·반올림 관례로 보고 넘긴다
                if rel > tol and abs(val - rhs) >= 1:
                    out.append((no, m.group(0).strip(), val, rhs, runit or ""))
    return out


# ── 산출내역서(합계·소계·산식 칸 ↔ 사업비 칸) ─────────────────────────────
PRODUCT = re.compile(rf"^{TERM}(?:\s*(?:{OP}|÷)\s*\(?{TERM}\)?)+$")


def table_blocks(lines):
    """(머리글 앞 3줄, [(행번호, 셀목록)]) 목록."""
    blocks, i = [], 0
    while i < len(lines):
        if lines[i].strip().startswith("┌표"):
            rows, j = [], i + 1
            while j < len(lines) and lines[j].strip().startswith("│"):
                rows.append((j + 1, [c.strip() for c in lines[j].strip()[1:].split("|")]))
                j += 1
            blocks.append(("\n".join(lines[max(0, i - 3):i]), rows))
            i = j
        else:
            i += 1
    return blocks


def breakdown_tables(lines):
    """산출내역서 표만 고르고, 쪽이 바뀌며 둘로 나뉜 표(뒤쪽에 합계 행이 없음)는 앞 표에 잇는다."""
    merged = []
    for before, rows in table_blocks(lines):
        if not rows or not any("산출기초" in c for c in rows[0][1]):
            continue
        has_total = any(cells and norm(cells[0]) == "합계" for _, cells in rows[1:])
        if merged and not has_total:
            merged[-1][1].extend(rows[1:])
        else:
            merged.append((before, list(rows)))
    return merged


def check_breakdown(lines, tol=0.02):
    out = []
    for before, rows in breakdown_tables(lines):
        hdr = rows[0][1]
        vcol = next((k for k, c in enumerate(hdr) if "사업비" in c), None)
        fcol = next((k for k, c in enumerate(hdr) if "산출기초" in c), None)
        if vcol is None:
            continue
        unit = "천원" if "천원" in before else "백만원"
        total, subs, items, cur = None, [], [], None
        for no, cells in rows[1:]:
            if vcol >= len(cells):
                continue
            v = cell_num(cells[vcol])
            if norm(cells[0]) in ("합계",):
                total = (no, v)
                continue
            if len(cells) > 1 and norm(cells[1]) == "소계":
                cur = [no, v, []]
                subs.append(cur)
                continue
            if len(cells) > 1 and cells[1] == "←" and subs:
                # '예비비 | ← |'처럼 소계 없이 한 칸짜리 대분류: 소계와 같은 층으로 센다
                subs.append([no, v, []])
                cur = None
                continue
            if v is None:
                continue
            items.append(v)
            if cur is not None:
                cur[2].append(v)
            # 산식 칸에 결과 없이 식만 있으면 사업비 칸과 비교
            if fcol is not None and fcol < len(cells):
                cell = cells[fcol]
                if "=" in cell or "≒" in cell:
                    continue
                exprs = [s.strip("• ∙·-") .strip() for s in cell.split("⏎")]
                exprs = [s for s in exprs if PRODUCT.match(s) and len(TOKEN.findall(s)) >= 2]
                if len(exprs) == 1:
                    val, money = evaluate(exprs[0])
                    if money:
                        val = val * SCALE[money] / SCALE[unit]
                        if abs(val - v) >= 1 and abs(val - v) / max(v, 1e-9) > tol:
                            out.append((no, f"{exprs[0]} = {val:,.1f}{unit} 인데 사업비 칸은 {v:g}"))
        for no, v, its in subs:
            if v is None:
                out.append((no, "소계 칸이 비어 있음"))
            elif its and abs(sum(its) - v) >= 1:
                out.append((no, f"소계 {v:g} ≠ 아래 항목 합 {sum(its):g}"))
        if total and total[1] is not None:
            parts = [v for _, v, _ in subs] if subs else items
            if parts and all(p is not None for p in parts) and abs(sum(parts) - total[1]) >= 1:
                out.append((total[0], f"합계 {total[1]:g} ≠ {'소계' if subs else '항목'} 합 {sum(parts):g}"))
        elif total:
            out.append((total[0], "합계 칸이 비어 있음"))
    return out


# ── 재원계획표 ────────────────────────────────────────────────────────────
FUND = ["국비", "특별교부세", "도비", "특별조정교부금", "시군비", "기타"]
PROC = ["설계비", "보상비", "공사비", "감리비", "부대비"]
COLS = ["총사업비", "기투자", "소요액계", "확보", "미확보", "향후투자"]


def norm(s):
    return re.sub(r"\s+", "", s)


def cell_num(c):
    c = c.strip().replace(",", "")
    if c in ("", "-", "↑", "←", "0"):
        return 0.0 if c == "0" else None
    try:
        return float(c)
    except ValueError:
        return None


def check_finance(lines):
    out = []
    i = 0
    while i < len(lines):
        L = lines[i].strip()
        if L.startswith("│") and "총사업비" in L and ("기 투 자" in L or "기투자" in L):
            hdr = [c.strip() for c in L[1:].split("|")]
            year = next((h for h in hdr if "소요액" in h), "")
            rows, j = {}, i + 1
            while j < len(lines) and lines[j].strip().startswith("│"):
                cells = [c.strip() for c in lines[j].strip()[1:].split("|")]
                if len(cells) > 2:
                    lab = "계" if norm(cells[0]) == "계" and cells[1] in ("←", "") else norm(cells[1])
                    if lab in ["계"] + FUND + PROC and lab not in rows:
                        vals = [cell_num(c) for c in cells[2:8]]
                        if not (lab == "계" and norm(cells[1]) in ("확보", "미확보")):
                            rows[lab] = vals
                j += 1
            if not any(lab in FUND + PROC for lab in rows):
                # 머리글만 같고 재원·공정 행이 없는 표(예: 분야별 총괄표 '구분|사업수|총사업비|기투자|…')는
                # 재원계획표가 아니다. 그대로 보면 '계 행이 비어 있음'이 거짓으로 뜬다.
                i = j
                continue
            out.append((i + 1, f"재원계획표 머리글: {year}"))
            tot = rows.get("계")
            if tot is None or all(v is None for v in tot):
                out.append((i + 1, "재원계획표 '계' 행이 비어 있음"))
            else:
                for k, col in enumerate(COLS):
                    t = tot[k] or 0
                    for name, group in (("재원별", FUND), ("공정별", PROC)):
                        vals = [rows[g][k] for g in group if g in rows and k < len(rows[g])]
                        if any(v is not None for v in vals):
                            s = sum(v or 0 for v in vals)
                            if abs(s - t) > 1e-6:
                                out.append((i + 1, f"{col}: 계 {t:g} ≠ {name} 합 {s:g}"))
            blank_sum = []   # 소요액 '계' 칸은 비었는데 확보·미확보에만 값이 있는 행
            blank_split = []  # 소요액은 있는데 확보·미확보가 모두 빈 행
            for lab, v in rows.items():
                v = (v + [None] * 6)[:6]
                g = [x or 0 for x in v]
                if not any(x is not None for x in v):
                    continue
                if v[2] is None and (g[3] or g[4]):
                    blank_sum.append(lab)
                    g[2] = g[3] + g[4]   # 같은 원인으로 아래 검사가 줄줄이 뜨지 않게 채워서 본다
                if abs(g[0] - (g[1] + g[2] + g[5])) > 1e-6:
                    out.append((i + 1, f"[{lab}] 총사업비 {g[0]:g} ≠ 기투자 {g[1]:g} + 소요 {g[2]:g} + 향후 {g[5]:g}"))
                if v[3] is None and v[4] is None and g[2]:
                    blank_split.append(lab)
                elif abs(g[2] - (g[3] + g[4])) > 1e-6:
                    out.append((i + 1, f"[{lab}] 소요액 계 {g[2]:g} ≠ 확보 {g[3]:g} + 미확보 {g[4]:g}"))
            if blank_sum:
                out.append((i + 1, "소요액 '계' 칸이 비고 확보·미확보에만 금액이 있는 행: " + ", ".join(blank_sum)))
            if blank_split and blank_split != ["계"]:
                out.append((i + 1, "소요액은 있는데 확보·미확보 칸이 모두 빈 행: " + ", ".join(blank_split)))
            i = j
        else:
            i += 1
    return out


def main():
    ap = argparse.ArgumentParser(description="숫자 오류 후보 점검")
    ap.add_argument("source", help="문서(.hwp/.hwpx) 또는 full.txt")
    ap.add_argument("--workdir", default=None, help=".hwp 변환본을 둘 폴더")
    ap.add_argument("--tol", type=float, default=0.02, help="산식 허용 오차 비율(기본 2%%)")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.source.lower().endswith(".txt"):
        with open(args.source, encoding="utf-8-sig") as f:
            text = f.read()
    else:
        import hwpx_doc
        from extract import ensure_hwpx
        src = os.path.abspath(args.source)
        hwpx = ensure_hwpx(src, args.workdir or os.path.dirname(src))
        text = hwpx_doc.dump_with_tables(hwpx)
    lines = text.split("\n")

    print("## 산식 재계산 (원문 결과 ≠ 다시 계산한 값)")
    found = check_formulas(lines, args.tol)
    for no, expr, val, rhs, unit in found:
        print(f"  {no:4d}행  {expr}   → 다시 계산 {val:,.3f}{unit} / 적힌 값 {rhs:,g}{unit}")
    if not found:
        print("  (후보 없음)")
    print("\n## 산출내역서 (합계·소계, 산식 칸 ↔ 사업비 칸)")
    for no, msg in check_breakdown(lines, args.tol) or [(0, "(후보 없음)")]:
        print(f"  {no:4d}행  {msg}")
    print("\n## 재원계획표")
    for no, msg in check_finance(lines) or [(0, "(재원계획표 없음)")]:
        print(f"  {no:4d}행  {msg}")
    print("\n※ 후보 목록이다. 올림·반올림 관례와 원문을 확인한 뒤 근거가 분명한 것만 메모로 쓴다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

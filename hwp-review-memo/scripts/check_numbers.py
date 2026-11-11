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

try:
    import table_tree           # 라벨 칸 위치로 합계 구조(위/아래 합계) 판별
except ImportError:
    table_tree = None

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


# ── 일반 표 합계(계·소계 행 ↔ 아래 행 합, 계 열 ↔ 오른쪽 열 합) ─────────────
TOT_RANK = {"총계": 0, "합계": 0, "계": 1, "소계": 2}
SKIP_HDR = ("률", "율", "%", "비고", "비율", "대수", "단가", "면적", "길이", "증감", "인원", "단위")


def vnum(c):
    """셀 첫 줄의 수(△는 음수). '921 ⏎ (445)'는 921, 글자면 None, '-'는 0."""
    s = (c or "").split("⏎")[0].strip().replace("⍽", "").replace(",", "")
    s = re.sub(r"\s+", "", s).rstrip("%")
    if s in ("-", "−"):
        return 0.0
    neg = s.startswith("△")
    s = s.lstrip("△")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        return None
    v = float(s)
    return -v if neg else v


def _decimals(cells):
    d = 0
    for c in cells:
        m = re.match(r"\s*[△-]?[\d,]+\.(\d+)", (c or "").split("⏎")[0])
        if m:
            d = max(d, len(m.group(1)))
    return d


def _off(diff, n, dec):
    """반올림으로 설명되지 않는 차이인가. 정수는 1 이상, 소수는 항목 수만큼의 반올림 오차를 넘을 때."""
    if dec == 0:
        return abs(diff) >= 1
    return abs(diff) > 0.5 * 10 ** -dec * max(n, 1) + 1e-9


def _row_rank(cells):
    """계·소계 행이면 (순위, 라벨 칸). 총계·합계 0, 계 1, 소계 2."""
    for k in (0, 1):
        if k < len(cells) and norm(cells[k]) in TOT_RANK:
            if k == 1 and vnum(cells[0]) is not None:
                return None, None
            return TOT_RANK[norm(cells[k])], k
    return None, None


def _blank(cells):
    """빈 구분 줄(한 칸이 가로로 합쳐진 빈 행 포함)."""
    return all(x.strip() in ("", "←", "↑") for x in cells)


def _has_num(cells, start=0):
    return any(vnum(x) is not None for x in cells[start:])


def _level(cells):
    """표 안 계층 수준(작을수록 위). 계·소계 행, 그리고 '대분류 | ← | 숫자'처럼
    라벨이 두 칸에 걸친 묶음 행에 수준을 준다. 그 밖의 세부 행은 None."""
    r, k = _row_rank(cells)
    if r is not None:
        # '기초생활보장 | 계', '도시공사 | 소계', '↑ | 소계'처럼 둘째 칸 라벨은 묶음 안이므로 한 단계 아래
        if k == 1:
            return r + 1
        return r
    if (len(cells) > 2 and cells[1] == "←" and cells[0] not in ("", "↑", "←")
            and vnum(cells[0]) is None and _has_num(cells, 2)):
        return 2
    return None


def _collapse(vals):
    """라벨 없는 계층 정리: 바로 아래 연속한 2개 이상 행의 합과 같은 행이 있으면
    그 아래 행들을 하위로 보고 뺀다(안쪽부터 반복). 남은 행 값 목록을 돌려준다."""
    alive = [v is not None for v in vals]
    changed = True
    while changed:
        changed = False
        for i in range(len(vals) - 1, -1, -1):
            if not alive[i] or vals[i] is None:
                continue
            s, kids = 0.0, []
            for j in range(i + 1, len(vals)):
                if not alive[j] or vals[j] is None:
                    continue
                s += vals[j]
                kids.append(j)
                if len(kids) >= 2 and abs(s - vals[i]) < 0.5:
                    for kk in kids:
                        alive[kk] = False
                    changed = True
                    break
                if s > abs(vals[i]) + 0.5 and vals[i] >= 0:
                    break
    return [v for v, a in zip(vals, alive) if a and v is not None]


def _is_label(h):
    """가로 점검 머리글로 쓸 수 있는 칸: 글자이거나 연도(2024 등)."""
    v = vnum(h)
    return v is None or (v == int(v) and 1990 <= v <= 2100)


def check_table_sums(lines):
    out = []
    for before, rows in table_blocks(lines):
        if len(rows) < 3:
            continue
        hdr_text = {}
        first_tot = next((i for i, (_, c) in enumerate(rows)
                          if _row_rank(c)[0] is not None and _has_num(c)), None)
        for _, cells in rows[:first_tot or 0]:
            for j, c in enumerate(cells):
                hdr_text[j] = hdr_text.get(j, "") + norm(c)
        # 1) 세로: 계·소계 행 = 바로 아래 하위 행들의 합
        vert = []
        for i, (no, cells) in enumerate(rows):
            rank, lk = _row_rank(cells)
            if rank is None or not _has_num(cells, lk + 1):
                continue
            lev = _level(cells)
            # '의존 | 소계'처럼 앞 칸에 묶음 이름이 있으면, 그 칸이 '↑'인 행까지만 묶음이다
            grouped = lk == 1 and cells[0] not in ("", "↑", "←")
            body = []
            for no2, c2 in rows[i + 1:]:
                if _blank(c2):
                    break                      # 빈 줄 아래는 다른 내용(공원수·면적 등)
                if grouped and c2 and c2[0] != "↑":
                    break
                l2 = _level(c2)
                if l2 is not None and l2 <= lev:
                    break
                body.append((l2, c2))
            direct, seen = [], []
            for l2, c2 in body:
                if l2 is None:
                    if not seen:
                        direct.append(c2)
                elif not any(s < l2 for s in seen):
                    direct.append(c2)
                    seen.append(l2)
                else:
                    seen.append(l2)
            if len(direct) < 2:
                continue
            labeled = any(_level(c) is not None for c in direct)
            for j in range(lk + 1, len(cells)):
                t = vnum(cells[j])
                if t is None or any(w in hdr_text.get(j, "") for w in ("률", "율", "단가", "비고")):
                    continue
                col = [c[j] if j < len(c) else "" for c in direct]
                vals = [vnum(x) for x in col]
                nums = [v for v in vals if v is not None]
                if len(nums) < 2:
                    continue
                s = sum(nums)
                dec = _decimals([cells[j]] + col)
                if not _off(t - s, len(nums), dec):
                    continue
                # 구조를 달리 읽어도 맞으면 넘긴다: ①계·소계 행을 뺀 모든 행의 합,
                # ②라벨 없는 계층(대분류 = 바로 아래 세부 합)을 접은 합
                flat = [vnum(c[j]) if j < len(c) else None
                        for l2, c in body if _row_rank(c)[0] is None]
                alts = [flat, _collapse(flat)]
                if not labeled:
                    alts.append(_collapse(vals))
                if any(len([v for v in a if v is not None]) >= 2
                       and not _off(t - sum(v for v in a if v is not None), len(a), dec) for a in alts):
                    continue
                if t and round(s / t) >= 2 and abs(s / t - round(s / t)) < 0.01:
                    continue       # 대분류·중분류·세부가 모두 더해진 것
                vert.append((no, j, f"'{cells[lk]}' 행 {j + 1}열: 적힌 값 {t:,.{dec}f} / 아래 {len(nums)}행 합 {s:,.{dec}f} (차 {t - s:,.{dec}f})"))
        # 1-2) 라벨 칸 위치(깊이)로 판별한 합계 구조로 다시 본다. 합계가 내역 위/아래 어디에
        #      오든, '통합재정'처럼 '계' 글자 없는 묶음 행이든 같은 방식으로 점검하고,
        #      이 구조로 맞는 것이 확인된 칸의 후보(엉뚱한 행과 맞춘 것)는 지운다.
        verified, seen_cells = set(), set()
        try:
            tree = table_tree.analyze([c for _, c in rows]) if table_tree else None
        except Exception as e:      # 판별 실패가 다른 점검을 막지 않게 한다
            print(f"  (합계 구조 판별 실패, 줄 {rows[0][0]}: {e})", file=sys.stderr)
            tree = None
        if tree:
            where = "내역 위 합계" if tree["layout"] == "top" else "내역 아래 합계"
            for r, ks, res in tree["checks"]:
                no = rows[r.idx][0]
                for j, t, s, dec, good in res:
                    if good:
                        verified.add((no, j))
                        continue
                    seen_cells.add((no, j))
                    rng = ",".join(str(rows[x.idx][0]) for x in ks) if len(ks) <= 4 else \
                        f"{rows[ks[0].idx][0]}~{rows[ks[-1].idx][0]}"
                    out.append((no, f"'{r.label}' 행 {j + 1}열: 적힌 값 {table_tree._fmt(t, dec)} / "
                                    f"하위 {len(ks)}행(줄 {rng}) 합 {table_tree._fmt(s, dec)} "
                                    f"(차 {table_tree._fmt(t - s, dec)}) [{where}]"))
            for d in tree["diffs"]:
                for r, v, want, dec in d["bad"]:
                    how = f"{d['a'] + 1}열−{d['b'] + 1}열" if d["signed"] else f"{d['a'] + 1}열과 {d['b'] + 1}열의 차"
                    out.append((rows[r.idx][0], f"'{r.label}' 행 {d['col'] + 1}열 '{d['name']}': 적힌 값 "
                                f"{table_tree._fmt(v, dec)} / {how} {table_tree._fmt(want, dec)}"))
        out.extend((no, msg) for no, j, msg in vert
                   if (no, j) not in verified and (no, j) not in seen_cells)
        # 2) 가로: 머리글의 '계' 열 = 오른쪽에 이어진 항목 열의 합
        for i, (no, cells) in enumerate(rows):
            for j, c in enumerate(cells):
                if norm(c) not in ("계", "합계"):
                    continue
                group = []
                for k in range(j + 1, len(cells)):
                    h = cells[k]
                    if h == "←" and group:
                        group.append(k)        # 위 머리글이 가로로 합쳐진 칸(아래 행에 세부 열)
                        continue
                    if h in ("", "↑", "←") or not _is_label(h) or any(w in norm(h) for w in SKIP_HDR):
                        break
                    group.append(k)
                if len(group) < 2:
                    continue
                for r2, (no2, c2) in enumerate(rows[i + 1:], i + 1):
                    if j < len(c2) and norm(c2[j]) in ("계", "합계"):
                        break                  # 다음 머리글
                    if _blank(c2):
                        break
                    if max(group) >= len(c2):
                        continue
                    nxt = rows[r2 + 1][1] if r2 + 1 < len(rows) else []
                    if any(k < len(nxt) and nxt[k] == "↑" for k in [j] + group):
                        continue               # 세로로 합쳐진 칸(두 행 몫)이 섞인 행
                    t = vnum(c2[j])
                    raw = [c2[k] for k in group if c2[k] != "←"]
                    parts = [vnum(x) for x in raw]
                    if t is None or len(parts) < 2 or any(p is None for p in parts):
                        continue
                    dec = _decimals([c2[j]] + raw)
                    if _off(t - sum(parts), len(parts), dec):
                        out.append((no2, f"'{c}' 열 {j + 1}열: 적힌 값 {t:,.{dec}f} / 오른쪽 {len(parts)}열 합 {sum(parts):,.{dec}f} (차 {t - sum(parts):,.{dec}f})"))
                break
    return out



# ── 비율·증감률 열 재계산, 표 사이 금액 대조 ────────────────────────────────
def _pct_cell(c, bare=False):
    """'59.3%' → 59.3. bare=True 면 머리글이 '%' 인 열이므로 접미사 없이도 숫자를 받는다."""
    s = (c or "").split("⏎")[0].strip().replace(" ", "")
    if s.endswith("%"):
        s = s[:-1]
    elif not bare:
        return None
    s = s.lstrip("△").replace(",", "")
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        return None
    v = float(s)
    return v


def check_rates(lines):
    """'%' 머리글 열을 금액에서 다시 계산하고, 비율 열 합이 100인지 본다.

    (1) 증감률: 증감 ÷ 전년도
    (2) 구성비: 항목 ÷ 같은 표의 계(총액)
    (3) 구성비 열의 합이 100에서 크게 벗어나는지
    """
    out = []
    for before, rows in table_blocks(lines):
        if len(rows) < 3:
            continue
        # 머리글은 첫 '데이터' 행 앞까지 본다. 첫 총계행이 곧 데이터이므로 그 앞 1~2행이 머리글이다.
        first_tot = next((i for i, (_, c) in enumerate(rows) if _row_rank(c)[0] is not None), 1)
        ncol = max(len(c) for _, c in rows)
        head = [""] * ncol
        for _, hc in rows[:max(first_tot, 1)]:
            for j, c in enumerate(hc):
                head[j] = (head[j] + norm(c))
        rate_cols = [j for j, h in enumerate(head) if h in ("%", "비율", "증감률")
                     or h.endswith("%") or "비율" in h or "증감률" in h]
        for j in rate_cols:
            h = head[j]
            bare = h in ("%", "비율", "증감률")
            vals = []                      # (no, 라벨, 표기값, 그 행의 숫자들)
            for no, cells in rows[1:]:
                if j >= len(cells):
                    continue
                p = _pct_cell(cells[j], bare=bare)
                if p is None:
                    continue
                nums = [vnum(cells[k]) for k in range(len(cells)) if k != j]
                nums = [v for v in nums if v is not None]
                if nums:
                    vals.append((no, cells[0], p, nums))
            if len(vals) < 2:
                continue

            # 열의 성격을 값의 성질로 판단한다.
            #  · 구성비(점유율): 첫 행이 '계 = 100'이고, 모든 값이 0~100
            #  · 증감률        : 그 밖. 100을 넘거나 부호가 섞이고, 첫 행이 100이 아님
            mags = [abs(v[2]) for v in vals]
            first_lab, first_p = vals[0][1], vals[0][2]
            has_hundred_top = norm(first_lab) in TOT_RANK and abs(first_p - 100) < 0.6
            looks_share = (has_hundred_top and max(mags) <= 100.5)

            # (A) 구성비: 금액 ÷ 그 열의 '계' 행 금액.
            # 기준 금액은 '바로 왼쪽 금액 열'(구성비는 금액 오른쪽에 붙는 것이 보통)을 먼저 본다.
            if looks_share:
                cand_cols = [k for k in range(j - 1, -1, -1) if k < ncol]
                base_col = None
                for k in cand_cols:
                    tot = 0.0
                    seen_tot = False
                    for no, cells in rows[1:]:
                        if k < len(cells) and norm(cells[0]) in TOT_RANK:
                            v = vnum(cells[k])
                            if v:
                                tot, seen_tot = v, True
                                break
                    if seen_tot:
                        base_col = k
                        break
                base = None
                if base_col is not None:
                    for no, cells in rows[1:]:
                        if norm(cells[0]) in TOT_RANK:
                            base = vnum(cells[base_col]) if base_col < len(cells) else None
                            break
                if base and base > 0:
                    s = 0.0
                    for cno, cells in rows[1:]:
                        if j >= len(cells):
                            continue
                        p2 = _pct_cell(cells[j], bare=bare)
                        if p2 is None:
                            continue
                        a = vnum(cells[base_col]) if base_col < len(cells) else None
                        if a is None:
                            continue
                        s += p2
                        calc = a / base * 100
                        if not (abs(round(calc, 1) - p2) <= 0.051
                                or abs(round(calc, 2) - p2) <= 0.006):
                            out.append((cno, f"'{cells[0]}' {j + 1}열 표기 {p2:g}% / 다시 계산 {calc:,.1f}% "
                                             f"(기준 {base:,.0f})"))
                    if abs(s - 100) > 0.6 and 90 < s < 110:
                        out.append((vals[0][0],
                                    f"이 열의 비율 합이 {s:,.1f}% (100 이어야 함) — 위 항목 중 값이 틀렸다"))
                    continue

            # (B) 증감률: (당해 - 전년) ÷ 전년. 부호 규약(△/마이너스/절댓값)이 표마다 달라
            #     절댓값으로도 비교하고, 방향(△)은 오류로 보지 않는다.
            for no, lab, p, nums in vals:
                cands = []
                for a, b in zip(nums, nums[1:]):
                    if b:
                        cands.append((a - b) / b * 100)
                for c in cands:
                    if (abs(round(c, 1) - p) <= 0.051 or abs(round(c, 2) - p) <= 0.006
                            or abs(round(abs(c), 1) - abs(p)) <= 0.051):
                        break
                else:
                    if cands:
                        out.append((no, f"'{lab}' {j + 1}열 표기 {p:g}% / 다시 계산 "
                                        + " · ".join(f"{c:,.2f}%" for c in cands)))
    return out


PAIR_SKIP = ("↑", "←", "", "소계", "계", "합계", "총계")


def check_cross_tables(lines):
    """같은 사업명이 여러 표에 나오면 금액이 같은지 본다(요약표 ↔ 상세표 ↔ 부록)."""
    def norm_name(s):
        s = re.split(r"⏎", s or "")[0]
        s = re.sub(r"\([^)]*\)", "", s)
        return re.sub(r"[\s\[\]·‧,]", "", s)

    # 사업명처럼 보이는 칸: 한글이 2자 이상이고 예산과목 괄호가 아닌 것
    # 예산과목·부서명은 사업명이 아니므로 대조 대상에서 뺀다
    NOT_A_PROJECT = ("사무관리비", "공공운영비", "행사운영비", "행사실비지원금", "행사실비보상금",
                     "시설비", "재료비", "자산및물품취득비", "자산취득비", "민간위탁금",
                     "민간경상사업보조", "민간자본사업보조", "민간행사사업보조",
                     "사회보장적수혜금", "기타보상금", "전산개발비", "연구용역비", "수선유지비",
                     "공기관등에대한경상적위탁사업비", "공기관등에대한자본적위탁사업비",
                     "자치단체간부담금", "출연금", "기타자본이전", "시설공사보상비", "기본경비")

    def name_like(c):
        s = re.split(r"⏎", c or "")[0].strip()
        if not s or s.startswith("(") or s.startswith("【"):
            return False
        n = norm_name(s)
        if n in PAIR_SKIP or n.endswith("과") or n.endswith("관") or n.endswith("소"):
            return False          # 부서명(…과/…관/…소)
        if any(n == x or n.startswith(x) for x in NOT_A_PROJECT):
            return False
        return len(re.findall(r"[가-힣]", s)) >= 3

    rows = []
    for no, line in enumerate(lines, 1):
        if not line.strip().startswith("│"):
            continue
        body = line.strip()[1:]
        cells = [c.strip() for c in body.split("|")]
        if len(cells) < 3:
            continue
        # 사업명은 2열(부서명이 앞에 있는 표) 또는 1열. 예산과목('공기관등에대한…')은 제외한다.
        for pick in (1, 0):
            if pick >= len(cells) or not name_like(cells[pick]):
                continue
            name = norm_name(cells[pick])
            if len(name) < 6:
                continue
            num_cells = cells[pick + 1:]
            nums = [vnum(c) for c in num_cells]
            nums = [v for v in nums if v is not None]
            if len(nums) < 2:
                continue
            prefix = norm_name(cells[0]) if pick == 1 else ""
            rows.append((no, name, nums, prefix))
            break

    # 구(區) 이름이 1열에 붙은 표는 같은 이름이라도 구별로 다른 사업이다
    AREA = ("장안", "권선", "팔달", "영통")
    seen = {}
    for no, name, nums, prefix in rows:
        area = prefix if prefix in AREA else ""
        seen.setdefault((name, area), []).append((no, nums))
    out = []
    for (name, _area), hits in seen.items():
        if len(hits) < 2:
            continue
        # 공통 금액은 '서로 다른 행'에 함께 나올 때만 공통이다.
        # 한 행 안에서 같은 값이 두 번 나오는 것(예: 요구=검토)은 공통이 아니다.
        groups = {}
        for no, nums in hits:
            for v in set(nums):
                groups.setdefault(v, set()).add(no)
        # 0·1 같은 경계값은 어디에나 나오므로 공통 판정에서 뺀다
        shared = {v for v, where in groups.items() if len(where) >= 2 and abs(v) > 1}
        if shared:
            continue
        # 한쪽만 0 이고 나머지가 같은 경우는 미반영 사업이라 정상이다
        nonzero = [set(v for v in nums if abs(v) > 1) for _, nums in hits]
        common_nz = set.intersection(*nonzero) if all(nonzero) else set()
        if common_nz:
            continue
        best = max(hits, key=lambda h: max(h[1]))
        out.append((best[0], f"'{name[:26]}' 이(가) {len(hits)}곳에 금액이 서로 다르게 나옴 — "
                             + " / ".join(f"{no}행 {nums[0]:,g}" for no, nums in hits[:4])))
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
    print("\n## 일반 표 합계 (계·소계·묶음 행 ↔ 하위 행 합(합계가 위/아래 어디든), 증감 열 ↔ A−B, '계' 열 ↔ 오른쪽 열 합 — 칸 안의 표 포함)")
    for no, msg in check_table_sums(lines) or [(0, "(후보 없음)")]:
        print(f"  {no:4d}행  {msg}")
    print("\n## 비율·증감률 열 (금액에서 다시 계산)")
    for no, msg in check_rates(lines) or [(0, "(후보 없음)")]:
        print(f"  {no:4d}행  {msg}")
    print("\n## 표 사이 금액 대조 (같은 사업명이 여러 표에 나올 때)")
    for no, msg in check_cross_tables(lines) or [(0, "(후보 없음)")]:
        print(f"  {no:4d}행  {msg}")
    print("\n※ 후보 목록이다. 올림·반올림 관례와 원문을 확인한 뒤 근거가 분명한 것만 메모로 쓴다.")
    print("※ 후보를 버릴 때는 원문 행을 직접 확인한다(라벨 계층·중첩표 때문이라고 넘겨짚지 말 것).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

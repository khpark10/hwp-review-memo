# -*- coding: utf-8 -*-
"""table_tree.py — 표에서 '어느 행이 어느 행들의 합인지'를 칸 위치(깊이)로 판별한다.

예산서 표는 두 배치가 섞여 있다.

  위 합계형                         아래 합계형
  총    계 | ← | 4,214              |  사업A | 10
  통합재정 | ← | 3,311              ↑  사업B | 20
     | TOTA  | 2,450                소    계 | ← | 30
     ↑ KKK   |   861
  소    계 | ← |   476
     | AAA   |     8 …

라벨 글자가 들어 있는 가장 안쪽 칸의 열 번호를 그 행의 깊이로 본다(위 예에서 '총 계'·
'통합재정'·'소계'는 0, 'TOTA'·'AAA'는 1). 깊이가 더 깊은 행이 바로 붙어 있으면 그 행들이
하위 내역이고, 같은 깊이의 계·소계는 같은 깊이 형제 행들의 합이다. 하위 내역이 합계 행
아래에 오는지 위에 오는지는 표마다 다르므로, 두 배치로 모두 맞춰 보고 숫자가 더 많이
맞는 쪽을 그 표의 배치로 고른다.

check_numbers.py(후보 점검)와 hwpx_doc.dump_with_tables(full.txt의 '┆ 합계 구조' 줄)가
같이 쓴다. 작은 모델이 소계 위치를 잘못 읽어 '476 ≠ 2,450+861' 같은 엉뚱한 지적을 하지
않도록, 판별 결과와 검산 결과를 문장으로 풀어 준다.
"""
import re

EMPTY = ("", "↑", "←")
TOT_RANK = {"총계": 0, "합계": 0, "총합계": 0, "계": 1, "소계": 2}
# 세로 합을 내면 안 되는 열(비율·단가·비고 등). '증감' 열은 합이 맞아야 하므로 뺀다.
SKIP_COL = ("률", "율", "%", "비고", "비율", "단가")
DIFF_HDR = re.compile(r"\(\s*([A-Za-z가-하])\s*[-−－]\s*([A-Za-z가-하])\s*\)")
LETTER_HDR = re.compile(r"\(\s*([A-Za-z가-하])\s*\)\s*$")


def norm(s):
    return re.sub(r"\s+", "", s or "")


def vnum(c):
    """셀 첫 줄의 수(△는 음수). 글자면 None, '-'는 0."""
    s = (c or "").split("⏎")[0].strip().replace("⍽", "").replace(",", "")
    s = re.sub(r"\s+", "", s).rstrip("%")
    if s in ("-", "−", "–"):
        return 0.0
    neg = s.startswith("△") or s.startswith("▲") or s.startswith("-")
    s = s.lstrip("△▲-")
    if not re.fullmatch(r"\d+(?:\.\d+)?", s):
        return None
    v = float(s)
    return -v if neg else v


def _is_year(c):
    s = (c or "").split("⏎")[0].strip()
    return bool(re.fullmatch(r"(19|20)\d\d", s))


def _decimals(cells):
    d = 0
    for c in cells:
        m = re.match(r"\s*[△▲-]?[\d,]+\.(\d+)", (c or "").split("⏎")[0])
        if m:
            d = max(d, len(m.group(1)))
    return d


def _off(diff, n, dec):
    """반올림으로 설명되지 않는 차이인가(check_numbers와 같은 기준)."""
    if dec == 0:
        return abs(diff) >= 1
    return abs(diff) > 0.5 * 10 ** -dec * max(n, 1) + 1e-9


def _fmt(v, dec):
    s = f"{abs(v):,.{dec}f}"
    return ("△" + s) if v < 0 else s


class Row:
    __slots__ = ("idx", "cells", "depth", "label", "rank", "outer")

    def __init__(self, idx, cells, depth, label, outer):
        self.idx, self.cells, self.depth, self.label, self.outer = idx, cells, depth, label, outer
        self.rank = TOT_RANK.get(norm(label))


def _header_text(grid, nhead):
    """열마다 머리글 글자(가로로 합쳐진 칸은 왼쪽 글자를 이어 받는다)."""
    ncol = max((len(r) for r in grid), default=0)
    out = [""] * ncol
    for r in grid[:nhead]:
        last = ""
        for j in range(ncol):
            c = r[j] if j < len(r) else ""
            if c == "←":
                c = last
            elif c == "↑":
                c = ""
            else:
                last = c
            if c and c not in out[j]:
                out[j] = (out[j] + " " + c).strip()
    return out


def analyze(grid, num=None, head=None):
    """grid: 행마다 셀 글자 목록(병합은 ←/↑). 판별 결과 dict, 표가 아니면 None.

    결과: layout('top'|'bottom'), head(머리글 행 수), cols(합계 점검 열), header(열 머리글),
    checks[(부모 Row, [자식 Row], [(열, 적힌 값, 합, 소수자리, 맞음)])], diffs(증감 열 점검).
    """
    num = num or vnum
    grid = [["" if c is None else str(c).strip() for c in r] for r in grid]
    if len(grid) < 3:
        return None
    ncol = max(len(r) for r in grid)
    grid = [r + [""] * (ncol - len(r)) for r in grid]

    # 머리글: 연도 말고는 숫자가 하나도 없는 앞쪽 행
    nhead = 0
    for r in grid:
        if any(num(c) is not None and not _is_year(c) for c in r):
            break
        nhead += 1
    if head is not None:
        nhead = head                      # 호출한 쪽이 머리글 행 수를 이미 알 때
    data = grid[nhead:]
    if len(data) < 2:
        return None
    header = _header_text(grid, nhead)

    # 숫자 열: 데이터 행의 절반 이상(최소 2행)이 숫자인 열. 그 앞까지가 라벨 영역.
    num_cols = []
    for j in range(ncol):
        filled = [r[j] for r in data if r[j] not in EMPTY]
        nums = [c for c in filled if num(c) is not None]
        if len(nums) >= 2 and len(nums) * 2 >= len(filled):
            num_cols.append(j)
    if not num_cols:
        return None
    label_end = num_cols[0]
    if label_end == 0:
        return None
    # 구성비·비중은 계 행 = 항목 합(100)이 맞아야 하므로 남기고, 증감률·단가 등은 뺀다
    cols = [j for j in num_cols if not any(w in norm(header[j]) for w in SKIP_COL)
            or re.search(r"구성비|비중|점유율", header[j])]

    # 행마다 깊이 = 라벨 영역에서 글자가 있는 가장 안쪽 칸의 열 번호
    segs, cur = [], []
    for k, r in enumerate(data):
        lab = r[:label_end]
        if all(c in EMPTY for c in r):
            if cur:
                segs.append(cur)
            cur = []
            continue
        texts = [j for j, c in enumerate(lab) if c not in EMPTY]
        if not texts:
            continue                      # 라벨이 위 행과 세로로 합쳐진 줄(두 줄짜리 항목 등)
        d = texts[-1]
        outer = any(lab[j] not in EMPTY for j in range(d))
        cur.append(Row(nhead + k, r, d, re.sub(r"\s+", " ", lab[d].replace("⏎", " ")).strip(), outer))
    if cur:
        segs.append(cur)

    def block(rows, i, direction):
        """합계 행 i가 direction(위 합계형이면 아래쪽, 아래 합계형이면 위쪽)으로 덮는 행들.
        더 깊은 행이 바로 붙어 있으면 그 행들, 아니면(계·소계만) 같은 깊이 형제 행들까지."""
        r = rows[i]
        d = r.depth
        seq = rows[i + 1:] if direction == "top" else list(reversed(rows[:i]))
        deeper = []
        for x in seq:
            if x.depth <= d:
                break
            deeper.append(x)
        if deeper:
            return deeper
        if r.rank is None:
            return []
        out = []
        for x in seq:
            if x.depth < d:
                break
            if x.depth == d:
                if x.rank is not None and x.rank <= r.rank:
                    break
                if direction == "top" and x.outer and d > 0:
                    break                 # 다음 묶음의 시작
            out.append(x)
            if direction == "bottom" and x.depth == d and x.outer and d > 0:
                break                     # 이 묶음의 첫 행
        return out

    def make_kids(layout):
        """배치 layout으로 읽었을 때 행마다 직접 하위 행. 블록 안에 다른 합계 행이 있으면
        그 합계 행의 하위는 빼고 합계 행만 센다(이중 계산 방지). 합계 행 쪽으로 덮을 것이
        없으면(위 합계형 표의 맨 아래 총계 등) 반대쪽을 본다."""
        memo = {}

        def kids(rows, i, flip=True, busy=()):
            key = (id(rows), i, flip)
            if key in memo:
                return memo[key]
            if i in busy:
                return []
            blk = block(rows, i, layout)
            if not blk and flip:
                blk = block(rows, i, "bottom" if layout == "top" else "top")
            if not blk:
                memo[key] = []
                return []
            pos = {x.idx: k for k, x in enumerate(rows)}
            owned = set()
            for x in blk:
                if x.rank is not None or x.depth == min(y.depth for y in blk):
                    for y in kids(rows, pos[x.idx], False, busy + (i,)):
                        owned.add(y.idx)
            base = min(x.depth for x in blk)
            direct = sorted((x for x in blk if x.depth == base and x.idx not in owned), key=lambda x: x.idx)
            if rows[i].rank is None and len(direct) < 2:
                direct = []               # 이름만 있는 묶음 행은 하위가 둘 이상일 때만 합으로 본다
            memo[key] = direct
            return direct

        return kids

    def run(layout, flip):
        kids = make_kids(layout)
        checks, pairs, ok, bad = [], [], 0, 0
        for rows in segs:
            for i, r in enumerate(rows):
                ks = kids(rows, i, flip)
                if not ks:
                    continue
                pairs.append((r, ks))
                res = []
                for j in cols:
                    t = num(r.cells[j])
                    vals = [num(x.cells[j]) for x in ks]
                    nums = [v for v in vals if v is not None]
                    if t is None or not nums:
                        continue
                    s = sum(nums)
                    dec = _decimals([r.cells[j]] + [x.cells[j] for x in ks])
                    good = not _off(t - s, len(nums), dec)
                    res.append((j, t, s, dec, good))
                    ok += good
                    bad += not good
                if res:
                    checks.append((r, ks, res))
        return checks, ok, bad, pairs

    # 배치는 합계 행 쪽으로만 덮어(반대쪽 보충 없이) 숫자가 더 많이 맞는 쪽으로 고른다
    top, bottom = run("top", False), run("bottom", False)
    if top[1] != bottom[1]:
        layout = "top" if top[1] > bottom[1] else "bottom"
    elif top[2] != bottom[2]:
        layout = "top" if top[2] < bottom[2] else "bottom"
    else:
        first = segs[0][0] if segs and segs[0] else None
        layout = "top" if first is not None and first.rank is not None else "bottom"
    other_layout = "bottom" if layout == "top" else "top"
    chosen, other = run(layout, True), run(other_layout, True)

    # 고른 배치로는 안 맞는데 반대 배치로는 맞는 칸은 그 부분만 배치가 다른 것으로 본다
    other_ok = {(r.idx, j) for r, _, res in other[0] for j, _, _, _, g in res if g}
    checks = []
    for r, ks, res in chosen[0]:
        res = [(j, t, s, dec, g or (r.idx, j) in other_ok) for j, t, s, dec, g in res]
        checks.append((r, ks, res))

    return {"layout": layout, "head": nhead, "cols": cols, "header": header,
            "checks": checks, "ok": chosen[1], "bad": chosen[2],
            "pairs": chosen[3], "rows": [r for rows in segs for r in rows],
            "diffs": _diff_checks(grid, nhead, header, segs, num_cols, num)}


def _diff_checks(grid, nhead, header, segs, num_cols, num=vnum):
    """증감 열 = (A) − (B). 머리글에 '(A-B)'가 있으면 그 글자의 열로, 없으면
    '증감' 열 바로 왼쪽 두 열로 계산한다(이때는 부호를 가리지 않는다)."""
    letters = {}
    for j, h in enumerate(header):
        m = LETTER_HDR.search(h.replace("⏎", " "))
        if m and not DIFF_HDR.search(h):
            letters.setdefault(m.group(1).upper(), j)
    specs = []
    for j, h in enumerate(header):
        if j not in num_cols:
            continue
        hn = norm(h)
        m = DIFF_HDR.search(h)
        if m and m.group(1).upper() in letters and m.group(2).upper() in letters:
            specs.append((j, letters[m.group(1).upper()], letters[m.group(2).upper()], True))
        elif "증감" in hn and not any(w in hn for w in ("률", "율", "%")):
            left = [k for k in num_cols if k < j][-2:]
            if len(left) == 2 and not any(any(w in norm(header[k]) for w in SKIP_COL) for k in left):
                specs.append((j, left[1], left[0], False))
    out = []
    for j, a, b, signed in specs:
        name = re.sub(r"\s+", " ", header[j].replace("⏎", " ")).strip() or f"{j + 1}열"
        bad, n = [], 0
        for rows in segs:
            for r in rows:
                v, va, vb = num(r.cells[j]), num(r.cells[a]), num(r.cells[b])
                if v is None or va is None or vb is None:
                    continue
                n += 1
                dec = _decimals([r.cells[j], r.cells[a], r.cells[b]])
                want = va - vb
                if _off(v - want, 2, dec) and (signed or _off(v + want, 2, dec)):
                    bad.append((r, v, want, dec))
        out.append({"col": j, "a": a, "b": b, "signed": signed, "name": name, "n": n, "bad": bad})
    return out


def _span(ks):
    labels = [x.label for x in ks]
    if len(labels) <= 4:
        names = ", ".join(labels)
    else:
        names = f"{labels[0]}, {labels[1]} … {labels[-1]}"
    a, b = ks[0].idx + 1, ks[-1].idx + 1
    if a == b:
        rng = f"{a}행"
    elif b - a + 1 == len(ks):
        rng = f"{a}~{b}행"
    elif len(ks) <= 6:
        rng = "·".join(str(x.idx + 1) for x in ks) + "행"
    else:
        rng = f"{a}~{b}행 중 {len(ks)}행"
    return f"{rng}({names}{'' if len(ks) <= 4 else f', {len(ks)}행'})"


def describe(grid, ind=""):
    """full.txt에 표 바로 뒤에 붙일 '┆' 줄. 판별할 것이 없으면 빈 목록."""
    try:
        a = analyze(grid)
    except Exception:            # 덤프 자체를 막지 않는다
        return []
    if not a or (not a["checks"] and not any(d["n"] for d in a["diffs"])):
        return []
    p = ind + "┆ "
    kind = ("합계 행이 내역 '위'에 오는 표: 계·소계 바로 아래 행들이 그 내역"
            if a["layout"] == "top" else "합계 행이 내역 '아래'에 오는 표: 계·소계 바로 위 행들이 그 내역")
    out = [p + f"합계 구조(라벨 칸 위치로 자동 판별 · {kind})"]
    names = [f"{j + 1}열={a['header'][j].replace('⏎', ' ').strip() or '?'}" for j in a["cols"]]
    if names:
        out.append(p + "열: " + ", ".join(re.sub(r"\s+", " ", n) for n in names))
    for r, ks, res in a["checks"]:
        vals = ", ".join(f"{j + 1}열 {_fmt(t, dec)} " + ("✓" if g else f"✗(내역 합 {_fmt(s, dec)}, 차 {_fmt(t - s, dec)})")
                         for j, t, s, dec, g in res)
        out.append(p + f"{r.idx + 1}행 '{r.label}' = {_span(ks)} 합 → {vals}")
    for d in a["diffs"]:
        if not d["n"]:
            continue
        how = (f"{d['a'] + 1}열 − {d['b'] + 1}열" if d["signed"]
               else f"{d['a'] + 1}열과 {d['b'] + 1}열의 차")
        if not d["bad"]:
            out.append(p + f"{d['col'] + 1}열 '{d['name']}' = {how}: {d['n']}행 모두 일치 ✓")
        for r, v, want, dec in d["bad"]:
            out.append(p + f"{d['col'] + 1}열 '{d['name']}' {r.idx + 1}행 '{r.label}': 적힌 값 {_fmt(v, dec)} / {how} {_fmt(want, dec)} ✗")
    out.append(p + "✓는 이미 맞는 합계다. ✗만 원문 행을 열어 확인한다. 이 '┆' 줄은 앵커로 쓰지 않는다.")
    return out

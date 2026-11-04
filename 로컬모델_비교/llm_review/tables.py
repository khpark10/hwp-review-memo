# -*- coding: utf-8 -*-
"""표의 '계' 검산 — 서식에 묶이지 않은 일반 규칙.

full.txt의 표(┌표 … └, 칸은 ' | ', 병합 칸은 ←/↑)에서 두 가지를 다시 더한다.
  ① 열 방향: 머리글이 '계·합계·소계·총계'인 열 = 같은 상위 머리글 아래 나머지 열의 합
     (예: '연도별 투입계획' 아래 계 = 기투자 + '26 + '27 + …)
  ② 행 방향: 구분 칸이 '계'인 행 = 바로 아래, 왼쪽 칸이 그 행과 병합(↑)된 행들의 합
     (예: 계 = 국 + 도 + 시 + 기타)
값을 백만원 등으로 반올림해 적은 표가 많아, 더한 개수의 절반(최소 1단위)까지의 차이는 넘긴다.
특조금 재원계획표·산출내역서는 check_numbers가 따로 보므로 여기서는 건너뛴다.
"""
import math
import re

SUMS = {"계", "합계", "소계", "총계"}
NUM = re.compile(r"^-?\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^-?\d+(?:\.\d+)?$")
MAX_PER_TABLE = 12


def sq(s):
    return re.sub(r"\s+", "", s or "")


def cell_num(c):
    """숫자 칸이면 (값, 소수 자릿수), 빈칸·'-'면 (0, 0), 그 밖은 None."""
    c = (c or "").strip()
    if c in ("", "-", "–"):
        return 0.0, 0
    if not NUM.match(c):
        return None
    dec = len(c.split(".")[1]) if "." in c else 0
    return float(c.replace(",", "")), dec


def parse_tables(lines):
    """[(첫 행 줄번호, [행 칸 목록]), …] — 같은 들여쓰기의 표만(표 속 표는 따로)."""
    out, i = [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)┌표 \d+행x\d+열", lines[i])
        if not m:
            i += 1
            continue
        pre = m.group(1) + "│ "
        rows, nos, j = [], [], i + 1
        while j < len(lines) and lines[j].strip() != "└":
            if lines[j].startswith(pre):
                rows.append(lines[j][len(pre):].split(" | "))
                nos.append(j)
            j += 1
        width = max((len(r) for r in rows), default=0)
        rows = [r + [""] * (width - len(r)) for r in rows]
        out.append((i, nos, rows))
        i = j + 1
    return out


def header_count(rows):
    """숫자 칸이 둘 이상인 첫 행 앞까지를 머리글로 본다(최대 6행)."""
    for k, r in enumerate(rows[:8]):
        if sum(1 for c in r if cell_num(c) and c.strip() not in ("", "-")) >= 2:
            return min(k, 6)
    return 0


def header_paths(rows, h):
    """열마다 머리글 경로 [1행 이름, 2행 이름, …] (← ↑ 를 풀어서)."""
    width = len(rows[0]) if rows else 0
    grid = [[c.strip() for c in r] for r in rows[:h]]
    for a in range(h):
        for b in range(width):
            if grid[a][b] == "←" and b > 0:
                grid[a][b] = grid[a][b - 1]
            elif grid[a][b] == "↑" and a > 0:
                grid[a][b] = grid[a - 1][b]
    return [[grid[a][b] for a in range(h)] for b in range(width)]


def tolerance(n, dec):
    return max(1, math.ceil(n / 2)) * 10 ** (-dec) + 1e-9


def row_label(row, upto, last):
    """그 행이 무엇의 행인지(사업명 등): 앞 칸 중 처음 나오는 글. ↑면 위에서 이어받는다."""
    for k in range(upto):
        c = row[k].strip()
        if c and c not in ("↑", "←") and cell_num(c) is None:
            return re.sub(r"\s*⏎\s*", " ", c)[:30]
        if c == "↑" and last.get(k):
            return last[k]
    return ""


def fmt(v, dec):
    return f"{v:,.{dec}f}"


def check_table(nos, rows):
    h = header_count(rows)
    if h == 0 or len(rows) - h < 2:
        return []
    head = "".join(sq(c) for r in rows[:h] for c in r)
    if ("총사업비" in head and "기투자" in head) or "산출기초" in head:
        return []      # check_numbers.check_finance / check_breakdown 몫
    paths = header_paths(rows, h)
    width = len(paths)
    out = []

    # ① 열 방향: '계' 머리글 열 = 같은 상위 머리글 아래 다른 열의 합
    col_rules = []
    for j, p in enumerate(paths):
        for lv in range(h):
            if sq(p[lv]) in SUMS and (lv == h - 1 or all(sq(p[x]) == sq(p[lv]) for x in range(lv, h))):
                if lv == 0:
                    break          # 상위 묶음이 없는 '계' 열은 어디까지가 구성인지 알 수 없다
                parts = [k for k in range(width) if k != j and paths[k][:lv] == p[:lv] and paths[k][lv] != p[lv]]
                if len(parts) >= 2:
                    col_rules.append((j, parts, " ".join(dict.fromkeys(x for x in p[:lv] if x))))
                break
    last = {}
    for r_i in range(h, len(rows)):
        row = rows[r_i]
        name = row_label(row, width, last)
        for k, c in enumerate(row):
            c = c.strip()
            if c and c not in ("↑", "←") and cell_num(c) is None:
                last[k] = re.sub(r"\s*⏎\s*", " ", c)[:30]
        for j, parts, group in col_rules:
            tot = cell_num(row[j])
            vals = [cell_num(row[k]) for k in parts]
            if tot is None or any(v is None for v in vals) or row[j].strip() in ("", "-"):
                continue
            if all(row[k].strip() in ("", "-") for k in parts):
                continue           # 구성 칸을 아예 안 채운 행
            dec = max([tot[1]] + [v[1] for v in vals])
            s = sum(v[0] for v in vals)
            n = sum(1 for k in parts if row[k].strip() not in ("", "-"))
            if abs(tot[0] - s) > tolerance(n, dec):
                # '계' 열 바로 앞의 글 칸(구분: 국·도·시 등)을 함께 밝힌다
                kind = next((re.sub(r"\s*⏎\s*", " ", row[k].strip())[:12] for k in range(j - 1, -1, -1)
                             if row[k].strip() not in ("", "↑", "←") and cell_num(row[k]) is None), "")
                who = f"{name} {kind}" if kind and kind != name else name
                out.append((abs(tot[0] - s), nos[r_i],
                            f"표 '{group}'의 {who} 행: 계 {fmt(tot[0], dec)} ≠ 나머지 {len(parts)}칸 합 "
                            f"{fmt(s, dec)} (차이 {fmt(tot[0] - s, dec)})"))

    # ② 행 방향: 구분 칸이 '계'인 행 = 아래로 이어지는 같은 묶음 행들의 합
    for r_i in range(h, len(rows)):
        row = rows[r_i]
        for c in range(1, width):
            if sq(row[c]) not in SUMS:
                continue
            keep = [k for k in range(c) if row[k].strip()]
            members, x = [], r_i + 1
            while x < len(rows):
                nxt = rows[x]
                if all(nxt[k].strip() == "↑" for k in range(c, width)):
                    x += 1         # 값 없이 병합 칸만 있는 행(앞 칸만 나뉜 행)은 건너뛴다
                    continue
                lab = sq(nxt[c])
                if not lab or lab in ("↑", "←") or lab in SUMS or any(nxt[k].strip() != "↑" for k in keep):
                    break
                members.append(x)
                x += 1
            if len(members) < 2:
                continue
            name = row_label(row, c, {})
            for j in range(c + 1, width):
                tot = cell_num(row[j])
                vals = [cell_num(rows[m][j]) for m in members]
                if tot is None or row[j].strip() in ("", "-") or any(v is None for v in vals):
                    continue
                if all(rows[m][j].strip() in ("", "-") for m in members):
                    continue
                dec = max([tot[1]] + [v[1] for v in vals])
                s = sum(v[0] for v in vals)
                n = sum(1 for m in members if rows[m][j].strip() not in ("", "-"))
                if abs(tot[0] - s) > tolerance(n, dec):
                    col = " ".join(dict.fromkeys(x for x in paths[j] if x)) or f"{j + 1}번째 열"
                    labels = "+".join(sq(rows[m][c]) for m in members)
                    out.append((abs(tot[0] - s), nos[r_i],
                                f"표의 {name} [{col}] 열: 계 {fmt(tot[0], dec)} ≠ {labels} 합 {fmt(s, dec)} "
                                f"(차이 {fmt(tot[0] - s, dec)})"))
            break
    out.sort(key=lambda x: -x[0])
    return [(no, msg) for _, no, msg in out[:MAX_PER_TABLE]]


def sum_candidates(lines):
    """[(줄번호0, 설명)] — 반올림 허용치를 넘는 '계' 불일치."""
    found = []
    for _, nos, rows in parse_tables(lines):
        found += check_table(nos, rows)
    return found

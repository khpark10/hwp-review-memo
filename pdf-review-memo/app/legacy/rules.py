# -*- coding: utf-8 -*-
"""결정론적 점검. LLM 없이 확정할 수 있는 것은 여기서 끝내고,
판단이 필요한 것(숫자 후보의 의미, 두 곳 표기가 같은 뜻인지)은 '판단 요청'으로 넘긴다."""
import csv
import io
import re
from decimal import Decimal

from . import check_numbers as cn  # 스킬의 scripts/check_numbers.py
from . import tables

PRECHECK_TITLE = "특별조정교부금신청사업사전검증사항"
REVIEW_TITLE = "사업계획검토의견서"


def sq(s):
    return re.sub(r"\s+", "", s)


def finding(src, typ, line, text, quote=None):
    return {"src": src, "type": typ, "line": line, "quote": quote, "text": f"[검토-{typ}] {text}"}


# ── 문서 구조 ──────────────────────────────────────────────────────────────
def blocks(lines):
    """한 파일에 사업이 여러 개 묶인 경우(사전검증사항 표가 여러 번)를 사업 단위로 나눈다."""
    starts = [i for i, l in enumerate(lines) if sq(l) == PRECHECK_TITLE]
    if not starts:
        return [(0, len(lines))]
    if starts[0] > 0:
        starts[0] = 0
    return [(s, starts[k + 1] if k + 1 < len(starts) else len(lines)) for k, s in enumerate(starts)]


def precheck_range(lines, s, e):
    """블록 첫머리의 사전검증사항 표(서식) 범위. 이 줄들은 검토하지 않는다.

    첫머리에 표가 있다고 다 서식 표는 아니다(표 하나로 된 문서도 있다). 서식 문구로 확인한다.
    """
    for i in range(s, min(e, s + 4)):
        if lines[i].strip().startswith("┌표"):
            for j in range(i, e):
                if lines[j].strip() == "└":
                    head = "".join(sq(l) for l in lines[i:min(j, i + 12)])
                    if "신청제외대상" in head or "신청가능요건" in head:
                        return i, j
                    return None
    return None


def review_index(lines, s, e):
    for i in range(s, e):
        if sq(lines[i]) == REVIEW_TITLE:
            return i
    return None


def title_of(lines, s, e):
    # 사업명을 사전검증사항 제목 바로 밑(표 앞)에 적은 사업도 있다
    if sq(lines[s]) == PRECHECK_TITLE and s + 1 < e:
        t = lines[s + 1].strip()
        if t and not t.startswith(("│", "┌", "└", "□", "[")):
            return t, s + 1
    pr = precheck_range(lines, s, e)
    start = pr[1] + 1 if pr else s
    for i in range(start, min(e, start + 6)):
        t = lines[i].strip()
        if t and not t.startswith(("│", "┌", "└", "□", "[")):
            return t, i
    return "", None


# ── 서식 잔존 문구·작성 중 메모 ────────────────────────────────────────────
TEMPLATE = [
    (re.compile(r"아래 표의 재원, 공정 등 삭제, 수정 금지"), "서식 안내 문구('아래 표의 재원, 공정 등 삭제, 수정 금지')가 남아 있으니 지워 주세요."),
    (re.compile(r"반드시 작성\."), "서식 안내 문구('반드시 작성.')가 남아 있으니 지워 주세요."),
    (re.compile(r"※\s*1식 금지"), "서식 안내 문구('※ 1식 금지')가 남아 있습니다. 지우고 단가×수량 근거를 적어 주세요."),
    (re.compile(r"사업의 필요성 및 기대효과를 구체적으로 기재"), "서식 작성 안내 문구('사업의 필요성 및 기대효과를 구체적으로 기재')가 그대로 남아 있으니 지워 주세요."),
    (re.compile(r"기타 시군 재정여건 기재 및 검토의견을 상세히 기재"), "서식 작성 안내 문구('기타 시군 재정여건 기재 및 검토의견을 상세히 기재')가 그대로 남아 있으니 지워 주세요."),
    (re.compile(r"\(\s*\S*소유\s*/\s*국유\s*/\s*사유\s*\)"), "위치의 소유 구분이 서식 예시('…소유 / 국유 / 사유')대로 남아 있습니다. 실제 소유 구분을 적어 주세요."),
    (re.compile(r"공사비, 보상비 등 세부사업별로 자세히 작성하고"), "산출내역서 작성 요령 각주(1)~3))가 남아 있으니 지우고 단가 근거를 적어 주세요."),
    (re.compile(r"원자료"), "작성 중 메모로 보이는 '원자료' 표현이 남아 있습니다. 확인된 근거로 고쳐 쓰거나 지워 주세요."),
    (re.compile(r"※[^|⏎]{0,40}확인 필요"), "작성 중 메모('… 확인 필요')가 문서에 남아 있습니다. 확인 후 지워 주세요."),
]


def template_leftovers(lines, skip):
    out = []
    for i, l in enumerate(lines):
        if i in skip:
            continue
        for pat, msg in TEMPLATE:
            m = pat.search(l)
            if m:
                out.append(finding("규칙:서식잔존", "구성", i, msg, quote=m.group(0)))
                break
    return out


# ── 같은 낱말 반복 ─────────────────────────────────────────────────────────
DUP = re.compile(r"(?<![가-힣])([가-힣]{2,})\s+\1(?![가-힣])")
DUP_JOSA = re.compile(r"(?<=[가-힣])(와|과|을|를|은|는|의|에) \1(?=\s)")


def duplicate_words(lines, skip):
    out = []
    for i, l in enumerate(lines):
        if i in skip:
            continue
        m = DUP.search(l) or DUP_JOSA.search(l)
        if m:
            w = m.group(1)
            out.append(finding("규칙:반복", "문장", i, f"'{w}'이(가) 두 번 반복되었습니다({m.group(0)}). 하나를 지워 주세요.",
                               quote=l[max(0, m.start() - 6):m.end() + 6]))
    return out


# ── 재원계획표 읽기 ────────────────────────────────────────────────────────
def parse_finance(lines, s, e):
    for i in range(s, e):
        L = lines[i].strip()
        if L.startswith("│") and "총사업비" in L and ("기 투 자" in L or "기투자" in L):
            hdr = [c.strip() for c in L[1:].split("|")]
            year = next((m.group(1) for h in hdr for m in [re.search(r"(\d{4})\s*소요액", h)] if m), None)
            rows, j = {}, i + 1
            while j < e and lines[j].strip().startswith("│"):
                cells = [c.strip() for c in lines[j].strip()[1:].split("|")]
                if len(cells) > 2:
                    lab = "계" if cn.norm(cells[0]) == "계" and cells[1] in ("←", "") else cn.norm(cells[1])
                    if lab in ["계"] + cn.FUND + cn.PROC and lab not in rows and cn.norm(cells[1]) not in ("확보", "미확보"):
                        rows[lab] = [cn.cell_num(c) for c in cells[2:8]]
                j += 1
            return {"line": i, "year": year, "rows": rows}
    return None


def year_mismatch(lines, s, e, fin, rv):
    if not fin or not fin["year"]:
        return []
    y = fin["year"]
    out = []
    for i in range(s, e):
        l = lines[i]
        m = re.search(r"(\d{4})년도\s*소요\s*사업비", l)
        if m and m.group(1) != y:
            where = "종합검토의견" if rv is not None and i > rv else "건의사항"
            out.append(finding("규칙:연도", "수치", i,
                               f"재원계획표 머리글은 '{y} 소요액'인데 {where}은 '{m.group(1)}년도 소요사업비'로 되어 있습니다. 같은 연도로 통일해 주세요.",
                               quote=m.group(0)))
    return out


def siguni_check(lines, s, e, fin, rv):
    """검토의견서 '총사업비 : N백만원(시군비 N)'인데 재원표는 특조금 N인 경우."""
    if not fin or rv is None:
        return []
    sj = (fin["rows"].get("특별조정교부금") or [None])[0]
    sg = (fin["rows"].get("시군비") or [None])[0]
    out = []
    for i in range(rv, e):
        m = re.search(r"총\s*사업비\s*[:：]\s*([\d,]+)\s*백만원\s*\(\s*시군비\s*([\d,]+)\s*\)", lines[i])
        if m and sj and float(m.group(2).replace(",", "")) == sj and not sg:
            v = m.group(2)
            out.append(finding("규칙:재원표기", "수치", i,
                               f"검토의견서에는 총사업비가 '시군비 {v}'으로 되어 있지만 재원계획표는 특별조정교부금 {v}입니다. '(특조금 {v})'으로 맞춰 주세요.",
                               quote=m.group(0)))
    return out


# ── 사업개요 ↔ 검토의견서 항목 대조(뜻이 같은지는 LLM이 판단) ─────────────
FIELD = re.compile(r"^\s*(?:[○o]|\d+\.)\s*(사\s*업\s*명|위\s*치|사\s*업\s*량(?:\s*\(내용\))?|사업내용|사업기간|총\s*사업비)\s*[:：]\s*(.*)$")
CONT = re.compile(r"^\s*(?:-|･|∙|•|⦁|ㆍ)\s*\S")


def _fields(lines, a, b):
    out = {}
    i = a
    while i < b:
        m = FIELD.match(lines[i])
        if m:
            key = sq(m.group(1)).replace("(내용)", "")
            key = {"사업내용": "사업량"}.get(key, key)
            val, j = m.group(2).strip(), i + 1
            while j < b and CONT.match(lines[j]) and not FIELD.match(lines[j]):
                val += " / " + lines[j].strip()
                j += 1
            out.setdefault(key, (val, i))
            i = j
        else:
            i += 1
    return out


def field_pairs(lines, s, e, rv):
    if rv is None:
        return [], []
    ov, re_ = _fields(lines, s, rv), _fields(lines, rv, e)
    title, tline = title_of(lines, s, e)
    if title:
        ov["사업명"] = (title, tline)
    pairs, out = [], []
    for key in ("사업명", "위치", "사업량", "사업기간"):
        if key in ov and key in re_ and ov[key][0] and re_[key][0] and sq(ov[key][0]) != sq(re_[key][0]):
            pairs.append({"field": key, "a": ov[key][0], "b": re_[key][0], "line": re_[key][1]})
    # 총사업비 금액은 숫자만 비교(괄호 안 재원 표기는 siguni_check가 본다)
    if "총사업비" in ov and "총사업비" in re_:
        na = re.search(r"(?<![\d.])([\d,]+(?:\.\d+)?)\s*백만원", ov["총사업비"][0])
        nb = re.search(r"(?<![\d.])([\d,]+(?:\.\d+)?)\s*백만원", re_["총사업비"][0])
        if na and nb and Decimal(na.group(1).replace(',', '')) != Decimal(nb.group(1).replace(',', '')):
            out.append(finding("규칙:개요대조", "수치", re_["총사업비"][1],
                               f"검토의견서의 총사업비({nb.group(1)}백만원)가 사업개요({na.group(1)}백만원)와 다릅니다. 맞춰 주세요.",
                               quote=re_["총사업비"][0]))
    return pairs, out


# ── 외부 신청 목록 대조 ────────────────────────────────────────────────────
def load_list(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    delim = "\t" if text.count("\t") > text.count(",") else ","
    out = []
    for r in csv.reader(io.StringIO(text), delimiter=delim):
        r = [c.strip() for c in r]
        if len(r) > 3 and r[0].isdigit():
            try:
                out.append({"num": int(r[0]), "name": r[1], "total": float(r[2].replace(",", "")),
                            "req": float(r[3].replace(",", ""))})
            except ValueError:
                pass
    return out


def list_check(lines, s, e, entries, file_num):
    if not entries:
        return []
    title, _ = title_of(lines, s, e)
    t = sq(re.sub(r"[()·,]", "", title))
    cand = [x for x in entries if len(sq(x["name"])) >= 4 and
            (sq(re.sub(r"[()·,]", "", x["name"])) in t or (t and t in sq(re.sub(r"[()·,]", "", x["name"]))))]
    if not cand and file_num is not None:
        cand = [x for x in entries if x["num"] == file_num]
    if len(cand) != 1:
        return []
    x = cand[0]
    for i in range(s, e):
        m = re.search(r"총\s*사업비\s*[:：]\s*([\d,]+)\s*백만원\s*\(\s*특별조정교부금\s*신청액\s*([\d,]+)", lines[i])
        if m:
            tot, req = float(m.group(1).replace(",", "")), float(m.group(2).replace(",", ""))
            if tot != x["total"] or req != x["req"]:
                return [finding("규칙:신청목록", "수치", i,
                                f"신청서의 총사업비·신청액은 {m.group(1)}/{m.group(2)}백만원인데 신청 목록({x['num']}번)에는 "
                                f"{x['total']:,.0f}/{x['req']:,.0f}백만원입니다. 목록과 신청서 중 하나를 바로잡아 주세요.",
                                quote=m.group(0))]
            return []
    return []


# ── 숫자 후보(판단은 LLM) ──────────────────────────────────────────────────
def numeric_candidates(lines, tol=0.02):
    out = []
    for no, expr, val, rhs, unit in cn.check_formulas(lines, tol):
        out.append({"line": no - 1, "quote": expr,
                    "fact": f"산식 '{expr}'을 다시 계산하면 {val:,.3f}{unit}이다(문서에 적힌 값 {rhs:,g}{unit})."})
    for no, msg in cn.check_breakdown(lines, tol):
        # 산식 칸 문제는 그 칸에, 합계·소계 문제는 산출내역서 제목에 메모를 붙인다
        m = re.match(r"(.+?) = [\d,.]+\S* 인데 사업비 칸은", msg)
        out.append({"line": no - 1, "quote": m.group(1) if m else None, "fact": f"산출내역서: {msg}",
                    "title": None if m else r"산출내역서|산출내역"})
    for no, msg in cn.check_finance(lines):
        if msg.startswith("재원계획표 머리글"):
            continue
        out.append({"line": no - 1, "quote": None, "fact": f"재원계획표: {msg}", "title": r"재원계획"})
    # 서식에 묶이지 않은 표의 '계' 검산(재원계획표·산출내역서는 위에서 이미 봤다)
    seen = {c["line"] for c in out}
    for no, msg in tables.sum_candidates(lines):
        if no not in seen:
            out.append({"line": no, "quote": None, "fact": f"표 검산: {msg}", "title": None})

    # 비율·증감률 열 재계산 — 표 안의 % 열이 금액과 맞는지
    #   check_numbers 가 구버전(--skill 로 옛 사본을 쓸 때)이면 함수가 없으므로 건너뛴다
    if hasattr(cn, "check_rates"):
        seen = {c["line"] for c in out}
        for no, msg in cn.check_rates(lines):
            if no - 1 not in seen:
                out.append({"line": no - 1, "quote": None,
                            "fact": f"비율 검산: {msg}", "title": None})

    # 표 사이 금액 대조 — 같은 사업명이 여러 표에 다른 금액으로 나오는지
    #   정밀도가 낮으므로(실측 17%) LLM 에 '후보'로만 넘기고, 판정은 LLM 이 한다
    if hasattr(cn, "check_cross_tables"):
        for no, msg in cn.check_cross_tables(lines):
            out.append({"line": no - 1, "quote": None,
                        "fact": f"표 사이 대조: {msg}", "title": None})
    return out

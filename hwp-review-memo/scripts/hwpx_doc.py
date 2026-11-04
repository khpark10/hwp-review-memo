# -*- coding: utf-8 -*-
"""hwpx_doc.py — HWPX 구조 파싱/재작성 유틸.

한글 메모는 section0.xml 안에서 <hp:fieldBegin type="MEMO"> ... </hp:fieldBegin>
로 표현되고, 메모 본문은 그 안의 <hp:subList> 아래 문단들에 들어간다.
메모 위치는 fieldBegin이 들어 있는 run 바로 다음의 <hp:t> 텍스트(=앵커 문구)로
식별할 수 있다.
"""
import math
import os
import re
import shutil
import zipfile

from lxml import etree

P = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
H = "{http://www.hancom.co.kr/hwpml/2011/head}"
C = "{http://www.hancom.co.kr/hwpml/2011/core}"

# ── 한글 메모 상자의 실제 규격 (HWP 11.0 실측) ──────────────────────────────
MEMO_HORZ = 42520       # 메모 영역 폭 (HWPUNIT)
MEMO_VERT = 900          # 한 줄 높이
MEMO_VERTPOS_STEP = 1172  # 줄 간격 (vertpos 증가량)
MEMO_BASELINE = 765
MEMO_SPACING = 272
CAPACITY = MEMO_HORZ * 0.97   # 줄바꿈 여유 3%


def read_json_any(path):
    """memos.json을 인코딩에 관계없이 읽는다.

    Windows PowerShell 5.1에서 모델이 파일을 쓰면 UTF-16(Out-File/>)이나
    CP949(Set-Content)로 저장되기 쉽다. BOM을 보고 판별하고, 없으면 UTF-8 → CP949 순으로 시도한다.
    """
    import json
    raw = open(path, "rb").read()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp949")
    return json.loads(text)


def localname(e):
    return etree.QName(e).localname


def check_review_scope(path, for_insert=False):
    """현재 삽입 엔진이 지원하는 범위를 확인한다. 조용한 부분 처리를 막는다."""
    with zipfile.ZipFile(path) as z:
        sections = [n for n in z.namelist()
                    if re.fullmatch(r"Contents/section\d+\.xml", n)]
        if sections != ["Contents/section0.xml"]:
            raise ValueError("현재 엔진은 section0.xml 단일 구역만 지원합니다. "
                             "여러 구역 문서를 전체 검토한 것으로 처리할 수 없습니다.")
        if for_insert:
            root = etree.fromstring(z.read(sections[0]))
            if iter_memos(root):
                raise ValueError("기존 메모가 있는 문서의 추가 삽입은 지원하지 않습니다. "
                                 "기존 메모를 보존하고, 메모가 없는 원본에서 다시 실행하세요.")


def body_text(path):
    """메모 내용만 제외한 본문 문자열. 같은 글자 수의 내용 변경도 검출한다."""
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("Contents/section0.xml"))
    for field in iter_memos(root):
        field.getparent().remove(field)
    return "".join(t_text(t) for t in root.iter(P + "t"))


def t_text(t):
    """<hp:t>의 보이는 글자. <hp:tab/>·<hp:fwSpace/>·<hp:lineBreak/> 뒤 글자(tail)도 포함한다."""
    return (t.text or "") + "".join(ch.tail or "" for ch in t)


def paragraph_texts(path):
    """문단마다 자기 run의 글자만 이어 붙인 목록. 앵커 유일성은 이것으로 센다.

    한글 찾기는 문단 경계와 탭·고정폭 빈칸·강제 줄바꿈을 건너지 못하므로
    이런 제어문자와 표·그림 같은 개체 자리는 NUL 문자로 끊어 둔다.
    full_text()로 세면 두 문단에 걸친 문구도 '유일'로 통과해 삽입 단계에서 실패한다.
    """
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("Contents/section0.xml"))
    out = []
    for p in root.iter(P + "p"):
        s = []
        for run in p.findall(P + "run"):
            for ch in run:
                if ch.tag == P + "t":
                    s.append(ch.text or "")
                    for sub in ch:
                        s.append("\x00")
                        s.append(sub.tail or "")
                else:
                    s.append("\x00")
        out.append("".join(s))
    return out


def count_in_paragraphs(paras, anchor):
    return sum(p.count(anchor) for p in paras) if anchor else 0


# ── 줄바꿈 추정 ─────────────────────────────────────────────────────────────
_char_cache = {}


def _char_width(ch):
    """HWPUNIT 기준 글자 폭. 실측: 한글 833.7, 영문 442.9."""
    key = ch
    w = _char_cache.get(key)
    if w is not None:
        return w
    o = ord(ch)
    if ch == "\t":
        w = 442.9 * 4
    elif o < 0x1100:
        w = 442.9 * 0.55 if ch == " " else 442.9
    else:
        w = 833.7          # 한글·한자·전각
    _char_cache[key] = w
    return w


def count_visual_lines(text):
    """메모 텍스트가 몇 줄로 표시될지 추정."""
    if not text:
        return 1
    lines = 1
    w = 0.0
    for ch in text:
        cw = _char_width(ch)
        if w + cw > CAPACITY:
            lines += 1
            w = cw
        else:
            w += cw
    return lines


def line_breaks(text):
    """줄이 시작하는 글자 위치 목록(0부터). count_visual_lines와 동일 규칙."""
    if not text:
        return [0]
    starts = [0]
    w = 0.0
    for i, ch in enumerate(text):
        cw = _char_width(ch)
        if w + cw > CAPACITY:
            starts.append(i)
            w = cw
        else:
            w += cw
    return starts


def build_linesegarray(text):
    """메모 문단 하나에 대한 <hp:linesegarray> 생성."""
    starts = line_breaks(text)
    lsa = etree.Element(P + "linesegarray")
    for i, pos in enumerate(starts):
        ls = etree.SubElement(lsa, P + "lineseg")
        ls.set("textpos", str(pos))
        ls.set("vertpos", str(i * MEMO_VERTPOS_STEP))
        ls.set("vertsize", str(MEMO_VERT))
        ls.set("textheight", str(MEMO_VERT))
        ls.set("baseline", str(MEMO_BASELINE))
        ls.set("spacing", str(MEMO_SPACING))
        ls.set("horzpos", "0")
        ls.set("horzsize", str(MEMO_HORZ))
        ls.set("flags", "393216")
    return lsa


# ── 압축 파일 입출력 ────────────────────────────────────────────────────────
def rewrite_hwpx(src, dst, mutate):
    """section0.xml을 mutate(root)로 고친 뒤 다시 묶는다."""
    tmp = dst + ".tmp"
    zin = zipfile.ZipFile(src)
    root = etree.fromstring(zin.read("Contents/section0.xml"))
    mutate(root)

    zout = zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED)
    # mimetype은 첫 항목 + 무압축이어야 한글이 안정적으로 인식
    zout.writestr(zipfile.ZipInfo("mimetype"), zin.read("mimetype"),
                  compress_type=zipfile.ZIP_STORED)
    for name in zin.namelist():
        if name == "mimetype":
            continue
        if name == "Contents/section0.xml":
            data = etree.tostring(root, xml_declaration=True,
                                  encoding="UTF-8", standalone=True)
            data = data.replace(b"?>\n<", b"?><")
            zout.writestr(name, data)
        else:
            zout.writestr(name, zin.read(name))
    zin.close()
    zout.close()
    if os.path.exists(dst):
        os.remove(dst)
    os.replace(tmp, dst)


# ── 메모 위치/내용 다루기 ───────────────────────────────────────────────────
def anchor_after(field):
    """메모 필드 바로 뒤에 오는 본문 텍스트(= 앵커)."""
    ctrl = field.getparent()
    if ctrl is None:
        return ""
    run = ctrl.getparent()
    if run is None:
        return ""
    kids = list(run)
    try:
        i = kids.index(ctrl)
    except ValueError:
        return ""
    def in_sublist(t, top):
        if t is top:      # top 자신이 <hp:t>면 위로 올라가면 표 셀의 subList를 만난다
            return False
        a = t.getparent()
        while a is not None and a is not top:
            if a.tag == P + "subList":
                return True
            a = a.getparent()
        return False

    def plain(el):
        # 뒤따르는 다른 메모의 내용(subList)은 본문이 아니므로 뺀다
        return "".join(t_text(t) for t in el.iter(P + "t") if not in_sublist(t, el))

    # 앵커가 서식이 다른 여러 run에 걸칠 수 있으므로 문단 끝까지 이어 붙인다
    # (예: '□ ' + '사업개요'). 첫 run에서 멈추면 내용 기록이 실패한다.
    out = ""
    for ch in kids[i + 1:]:
        out += plain(ch)
    para = run.getparent()
    if para is None:
        return out
    pk = list(para)
    try:
        j = pk.index(run)
    except ValueError:
        return out
    for ch in pk[j + 1:]:
        out += plain(ch)
    return out


def memo_paragraphs(field):
    return field.findall(f"{P}subList/{P}p")


def memo_text(field):
    return "".join("".join(t.text or "" for t in p.iter(P + "t"))
                   for p in memo_paragraphs(field))


def iter_memos(root):
    """문서 순서대로 메모 필드 목록."""
    return [e for e in root.iter(P + "fieldBegin") if e.get("type") == "MEMO"]


def set_memo_text(field, text, char_pr="1"):
    """메모 내용을 통째로 교체(문단 1개 + 정확한 lineseg)."""
    sl = field.find(P + "subList")
    if sl is None:
        sl = etree.SubElement(field, P + "subList")
        sl.set("id", "")
        sl.set("textDirection", "HORIZONTAL")
        sl.set("lineWrap", "BREAK")
        sl.set("vertAlign", "TOP")
    for p in sl.findall(P + "p"):
        sl.remove(p)

    p = etree.SubElement(sl, P + "p")
    p.set("id", "0")
    p.set("paraPrIDRef", "1")
    p.set("styleIDRef", "0")
    p.set("pageBreak", "0")
    p.set("columnBreak", "0")
    p.set("merged", "0")
    run = etree.SubElement(p, P + "run")
    run.set("charPrIDRef", char_pr)
    t = etree.SubElement(run, P + "t")
    t.text = text
    p.append(build_linesegarray(text))


def memo_pairing(root):
    """메모 필드마다 시작(fieldBegin) 바로 다음 필드 표시가 자기 끝(fieldEnd)인지 센다.

    짝이 어긋난 파일은 한글이 다시 저장하거나 메모를 지운 뒤 저장하면 손상된다.
    """
    seq = [el for el in root.iter(P + "fieldBegin", P + "fieldEnd")]
    memos = [b for b in seq if b.tag == P + "fieldBegin" and b.get("type") == "MEMO"]
    paired = 0
    for i, el in enumerate(seq[:-1]):
        nxt = seq[i + 1]
        if (el.get("type") == "MEMO" and el.tag == P + "fieldBegin"
                and nxt.tag == P + "fieldEnd" and nxt.get("beginIDRef") == el.get("id")):
            paired += 1
    numbers = [int(ip.text) for fb in memos for ip in fb.iter(P + "integerParam")
               if ip.get("name") == "Number" and (ip.text or "").isdigit()]
    return {"memos": len(memos), "paired": paired,
            "numbers_in_order": numbers == sorted(numbers)}


def renumber_memos(root):
    """사용하지 않는다(2026-11-02).

    한글은 메모를 만든 순서로 Number/ID/Command를 매기고 그 값으로 시작·끝을 잇는다.
    XML에서 이 값을 문서 순서로 고쳐 쓰면, 한글이 다시 저장할 때 fieldEnd를 다른 메모에
    붙여 짝이 어긋나고(메모 삭제 후 저장 시 손상, 큰 문서는 재저장만으로 안 열림),
    번호를 문서 순서로 맞추려면 메모를 문서 순서대로 만든다(insert_memo.insert_memos).
    """
    n = 0
    for fb in iter_memos(root):
        n += 1
        for ip in fb.iter(P + "integerParam"):
            if ip.get("name") == "Number":
                ip.text = str(n)
        for sp in fb.iter(P + "stringParam"):
            if sp.get("name") == "ID":
                sp.text = f"memo{n}"
            elif sp.get("name") == "Command":
                parts = (sp.text or "").split("/")
                if len(parts) > 3:
                    parts[2] = str(n)
                    sp.text = "/".join(parts)
    return n


def document_stats(path):
    """보존 검증용 통계.

    메모가 붙으면 문단 수·글자 수가 늘어나는 것이 정상이므로,
    메모 영역(subList)을 제외한 '본문' 기준 수치도 함께 돌려준다.
    """
    z = zipfile.ZipFile(path)
    sec = etree.fromstring(z.read("Contents/section0.xml"))
    # 제어문자 뒤 글자(tail)도 센다. 한글이 메모를 넣으며 다시 저장하면 tail이던 글자가
    # 새 <hp:t>의 text로 옮겨지므로, t.text만 세면 본문이 같아도 글자 수가 달라진다.
    text = "".join(t_text(t) for t in sec.iter(P + "t"))

    memo_chars = 0
    memo_paras = 0
    for fb in iter_memos(sec):
        for p in memo_paragraphs(fb):
            memo_paras += 1
            memo_chars += len("".join(t_text(t) for t in p.iter(P + "t")))

    return {
        "memo": len(iter_memos(sec)),
        "pic": len(list(sec.iter(P + "pic"))),
        "tbl": len(list(sec.iter(P + "tbl"))),
        "eq": len(list(sec.iter(P + "equation"))),
        "paragraphs": len(list(sec.iter(P + "p"))),
        "text_chars": len(text),
        # 메모를 뺀 순수 본문 — 이 값이 변하면 본문이 훼손된 것
        "body_paragraphs": len(list(sec.iter(P + "p"))) - memo_paras,
        "body_chars": len(text) - memo_chars,
        "files": len(z.namelist()),
    }


def full_text(path):
    z = zipfile.ZipFile(path)
    sec = etree.fromstring(z.read("Contents/section0.xml"))
    return "".join(t.text or "" for t in sec.iter(P + "t"))


def build_paragraph_model(path):
    """LLM이 읽을 문단 모델(스타일 이름·캡션 포함)."""
    z = zipfile.ZipFile(path)
    hdr = etree.fromstring(z.read("Contents/header.xml"))
    sec = etree.fromstring(z.read("Contents/section0.xml"))
    styles = {s.get("id"): s.get("name") for s in hdr.iter(H + "style")}

    out = []

    def text_of(p):
        parts = []
        for run in p.findall(P + "run"):
            for ch in run:
                ln = localname(ch)
                if ln == "t":
                    parts.append(ch.text or "")
                elif ln == "ctrl":
                    for sub in ch:
                        s = localname(sub)
                        if s == "autoNum":
                            parts.append("{NUM}")
                        elif s == "pic":
                            parts.append("{PIC}")
                        elif s == "tbl":
                            parts.append("{TBL}")
        return "".join(parts)

    def caption_of(obj):
        cap = obj.find(P + "caption")
        if cap is None:
            return None
        return " | ".join(text_of(x).strip() for x in cap.findall(".//" + P + "p"))

    def walk(container, depth=0):
        for p in container.findall(P + "p"):
            rec = {
                "idx": len(out),
                "depth": depth,
                "style": styles.get(p.get("styleIDRef"), "?"),
                "paraPr": p.get("paraPrIDRef"),
                "text": text_of(p).replace("\u200b", ""),
                "objects": [],
            }
            for pic in p.iter(P + "pic"):
                rec["objects"].append({"kind": "pic", "caption": caption_of(pic)})
            for tbl in p.iter(P + "tbl"):
                rec["objects"].append({"kind": "tbl",
                                       "rows": len(tbl.findall(P + "tr")),
                                       "caption": caption_of(tbl)})
            out.append(rec)
            for sl in p.findall(P + "subList"):
                walk(sl, depth + 1)

    walk(sec)
    return out


# ── 표 셀까지 펼친 읽기용 덤프(full.txt) ────────────────────────────────────
_MARK = {"fwSpace": "⍽", "tab": "⇥", "lineBreak": "↵", "nbSpace": "⍽"}


def _para_line(p):
    out = []
    for run in p.findall(P + "run"):
        for ch in run:
            n = localname(ch)
            if n == "t":
                out.append(ch.text or "")
                for sub in ch:
                    out.append(_MARK.get(localname(sub), "¤"))
                    out.append(sub.tail or "")
            elif n == "tab":
                out.append("⇥")
    return "".join(out)


def _cell_text(tc):
    parts = []
    for sub in tc.findall(P + "subList"):
        for p in sub.findall(P + "p"):
            t = _para_line(p).strip()
            if t:
                parts.append(t)
    return " ⏎ ".join(parts)


def _table_lines(tbl, depth):
    rows = tbl.findall(P + "tr")
    ncol = int(tbl.get("colCnt") or 1)
    nrow = int(tbl.get("rowCnt") or len(rows))
    grid = [[None] * ncol for _ in range(max(nrow, len(rows)))]
    for tr in rows:
        for tc in tr.findall(P + "tc"):
            a, sp = tc.find(P + "cellAddr"), tc.find(P + "cellSpan")
            r0, c0 = int(a.get("rowAddr")), int(a.get("colAddr"))
            rs, cs = (int(sp.get("rowSpan")), int(sp.get("colSpan"))) if sp is not None else (1, 1)
            for rr in range(r0, r0 + rs):
                for cc in range(c0, c0 + cs):
                    while rr >= len(grid):
                        grid.append([None] * ncol)
                    while cc >= len(grid[rr]):
                        grid[rr].append(None)
                    grid[rr][cc] = (_cell_text(tc) if (rr, cc) == (r0, c0)
                                    else ("↑" if rr > r0 else "←"))
    ind = "  " * depth
    lines = [f"{ind}┌표 {len(grid)}행x{ncol}열"]
    lines += [ind + "│ " + " | ".join("" if c is None else c for c in row) for row in grid]
    lines.append(ind + "└")
    return lines


def dump_with_tables(path):
    """본문 문단과 표(행·열 격자, 병합 셀은 ←/↑)를 읽는 순서대로 펼친다.

    model.txt에는 표 셀 내용이 빠지므로 수치 검토는 이 덤프로 한다.
    """
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(z.read("Contents/section0.xml"))
    lines = []

    def walk(container, depth):
        for p in container.findall(P + "p"):
            t = _para_line(p)
            if t.strip():
                lines.append("  " * depth + t.rstrip())
            for run in p.findall(P + "run"):
                for obj in run:
                    n = localname(obj)
                    if n == "tbl":
                        lines.extend(_table_lines(obj, depth))
                    elif n in ("pic", "ole", "container"):
                        lines.append("  " * depth + f"[{n}]")
                    elif n in ("rect", "ellipse", "polygon", "curve"):
                        for sub in obj.iter(P + "subList"):
                            lines.append("  " * depth + "[글상자]")
                            walk(sub, depth + 1)
                            break
    walk(root, 0)
    return "\n".join(lines)

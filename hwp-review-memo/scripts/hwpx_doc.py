# -*- coding: utf-8 -*-
"""hwpx_doc.py — HWPX 구조 파싱/재작성 유틸.

본문은 구역마다 Contents/section0.xml, section1.xml … 로 나뉘어 있다(용지 방향·쪽 번호
등을 바꾸면 구역이 늘어난다). 읽기·쓰기는 모든 구역을 번호 순서대로 이어 한 문서로 다룬다
(Sections). 한글 찾기도 구역을 건너 문서 전체를 훑으므로 앵커 유일성도 문서 전체로 센다.

한글 메모는 구역 XML 안에서 <hp:fieldBegin type="MEMO"> ... </hp:fieldBegin>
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

try:    # 표의 합계 구조 판별(같은 폴더). 없으면 full.txt에 '┆' 줄만 빠진다.
    import table_tree
except ImportError:
    try:
        from . import table_tree
    except ImportError:
        table_tree = None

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


# ── 구역(section) ─────────────────────────────────────────────────────────
_SECTION = re.compile(r"Contents/section(\d+)\.xml")


def section_names(z):
    """압축 안의 구역 XML 이름을 문서 순서(번호 순)로."""
    return sorted((n for n in z.namelist() if _SECTION.fullmatch(n)),
                  key=lambda n: int(_SECTION.fullmatch(n).group(1)))


class Sections:
    """여러 구역의 루트를 문서 순서대로 이어 한 루트처럼 쓴다.

    이 모듈의 함수들이 루트에 쓰는 iter()·findall()만 흉내 낸다. 구역이 하나면
    예전처럼 section0.xml 하나를 다루는 것과 결과가 같다.
    """

    def __init__(self, names, roots):
        self.names = list(names)
        self.roots = list(roots)

    def iter(self, *tags):
        for r in self.roots:
            yield from r.iter(*tags)

    def findall(self, path):
        return [e for r in self.roots for e in r.findall(path)]


def read_sections(path):
    with zipfile.ZipFile(path) as z:
        names = section_names(z)
        return Sections(names, [etree.fromstring(z.read(n)) for n in names])


def check_review_scope(path, for_insert=False):
    """현재 삽입 엔진이 지원하는 범위를 확인한다. 조용한 부분 처리를 막는다."""
    with zipfile.ZipFile(path) as z:
        if not section_names(z):
            raise ValueError("본문 구역(Contents/section*.xml)이 없는 HWPX입니다.")
    if for_insert and iter_memos(read_sections(path)):
        raise ValueError("기존 메모가 있는 문서의 추가 삽입은 지원하지 않습니다. "
                         "기존 메모를 보존하고, 메모가 없는 원본에서 다시 실행하세요.")


def body_text(path):
    """메모 내용만 제외한 본문 문자열. 같은 글자 수의 내용 변경도 검출한다."""
    root = read_sections(path)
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
    root = read_sections(path)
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


def reading_order(path):
    """paragraph_texts()의 (문단 번호, 글자 위치)를 실제 읽는 순서의 정렬 키로 바꾸는 함수를 돌려준다.

    XML 순서(문단 → 그 안의 표 셀)는 읽는 순서와 다르다. 한 문단에 [표, '□ 제목']처럼
    표가 글자보다 앞에 있으면 화면에서는 표 셀이 먼저다. 메모를 이 순서로 만들어야
    한글이 매기는 메모 번호가 문서 순서와 맞는다(memo_pairing의 numbers_in_order).
    """
    root = read_sections(path)
    index = {p: i for i, p in enumerate(root.iter(P + "p"))}
    pieces = {}            # 문단 번호 -> [(그 문단 글자 위치, 읽는 순번)]
    seq = [0]

    def owner(el):
        a = el.getparent()
        while a is not None and a.tag != P + "p":
            a = a.getparent()
        return a

    def walk(p):
        i = index[p]
        pieces.setdefault(i, []).append((0, seq[0]))
        seq[0] += 1
        off = 0          # paragraph_texts()와 같은 규칙으로 글자 위치를 센다
        for run in p.findall(P + "run"):
            for ch in run:
                if ch.tag == P + "t":
                    off += len(ch.text or "")
                    for sub in ch:
                        off += 1 + len(sub.tail or "")
                    continue
                off += 1
                inner = [q for q in ch.iter(P + "p") if owner(q) is p]
                for q in inner:
                    walk(q)
                if inner:   # 표·글상자 뒤에 이어지는 이 문단의 글자는 그 안쪽보다 뒤다
                    pieces[i].append((off, seq[0]))
                    seq[0] += 1

    for p in root.findall(P + "p"):
        walk(p)

    def key(i, k):
        best = None
        for off, s in pieces.get(i, ()):
            if off <= k:
                best = s
        return (best if best is not None else seq[0] + i, k)
    return key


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
    """모든 구역을 mutate(root)로 고친 뒤 다시 묶는다. root는 구역을 이은 Sections."""
    tmp = dst + ".tmp"
    zin = zipfile.ZipFile(src)
    names = section_names(zin)
    root = Sections(names, [etree.fromstring(zin.read(n)) for n in names])
    mutate(root)
    by_name = dict(zip(names, root.roots))

    zout = zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED)
    # mimetype은 첫 항목 + 무압축이어야 한글이 안정적으로 인식
    zout.writestr(zipfile.ZipInfo("mimetype"), zin.read("mimetype"),
                  compress_type=zipfile.ZIP_STORED)
    for name in zin.namelist():
        if name == "mimetype":
            continue
        if name in by_name:
            data = etree.tostring(by_name[name], xml_declaration=True,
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
    with zipfile.ZipFile(path) as z:
        n_files = len(z.namelist())
    sec = read_sections(path)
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
        "files": n_files,
        "sections": len(sec.roots),
    }


def full_text(path):
    sec = read_sections(path)
    return "".join(t.text or "" for t in sec.iter(P + "t"))


def build_paragraph_model(path):
    """LLM이 읽을 문단 모델(스타일 이름·캡션 포함)."""
    with zipfile.ZipFile(path) as z:
        hdr = etree.fromstring(z.read("Contents/header.xml"))
    sec = read_sections(path)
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


def _cell_text(tc, inner=None):
    """칸의 글자. 칸 안의 표는 자리에 ▦를 찍고 inner에 모은다(표 뒤에 따로 펼친다)."""
    parts = []
    for sub in tc.findall(P + "subList"):
        for p in sub.findall(P + "p"):
            t = _para_line(p).strip()
            tbls = [o for run in p.findall(P + "run") for o in run if o.tag == P + "tbl"]
            if tbls and inner is not None:
                inner.extend(tbls)
                t = (t + " " if t else "") + "▦" * len(tbls)
            if t:
                parts.append(t)
    return " ⏎ ".join(parts)


def _table_lines(tbl, depth, where=None):
    """표 하나를 행·열 격자로. 칸 안의 표(세부내역·산출내역 등)는 이 표 바로 뒤에
    한 단계 들여 써서 같은 형식으로 이어 펼친다. where는 바깥 표에서의 위치."""
    rows = tbl.findall(P + "tr")
    ncol = int(tbl.get("colCnt") or 1)
    nrow = int(tbl.get("rowCnt") or len(rows))
    grid = [[None] * ncol for _ in range(max(nrow, len(rows)))]
    nested = []          # (행, 열, [칸 안의 표])
    for tr in rows:
        for tc in tr.findall(P + "tc"):
            a, sp = tc.find(P + "cellAddr"), tc.find(P + "cellSpan")
            r0, c0 = int(a.get("rowAddr")), int(a.get("colAddr"))
            rs, cs = (int(sp.get("rowSpan")), int(sp.get("colSpan"))) if sp is not None else (1, 1)
            inner = []
            text = _cell_text(tc, inner)
            if inner:
                nested.append((r0 + 1, c0 + 1, inner))
            for rr in range(r0, r0 + rs):
                for cc in range(c0, c0 + cs):
                    while rr >= len(grid):
                        grid.append([None] * ncol)
                    while cc >= len(grid[rr]):
                        grid[rr].append(None)
                    grid[rr][cc] = (text if (rr, cc) == (r0, c0)
                                    else ("↑" if rr > r0 else "←"))
    ind = "  " * depth
    lines = [f"{ind}┌표 {len(grid)}행x{ncol}열" + (f" ▦ {where}" if where else "")]
    lines += [ind + "│ " + " | ".join("" if c is None else c for c in row) for row in grid]
    lines.append(ind + "└")
    if table_tree is not None:
        # 어느 행이 어느 행들의 합인지(합계가 위/아래 어디에 오는 표인지)와 검산 결과
        lines.extend(table_tree.describe(grid, ind))
    for r, c, inner in nested:
        for t in inner:
            lines.extend(_table_lines(t, depth + 1, f"바깥 표 {r}행 {c}열 칸 안"))
    return lines


def dump_with_tables(path):
    """본문 문단과 표(행·열 격자, 병합 셀은 ←/↑)를 읽는 순서대로 펼친다.

    model.txt에는 표 셀 내용이 빠지므로 수치 검토는 이 덤프로 한다.
    표 칸 안의 표는 칸에 ▦를 찍고 바깥 표 바로 뒤에 들여 써서 펼친다.
    """
    root = read_sections(path)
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

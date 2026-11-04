# -*- coding: utf-8 -*-
"""insert_memo.py — 검토 의견을 한글 '메모'로 본문에 삽입.

핵심 설계 (이번 작업에서 검증된 방식)
  · 본문은 절대 수정하지 않는다. 메모만 추가한다.
  · 메모 위치는 '앵커 문구'로 잡는다. COM의 RepeatFind로 앵커를 찾은 뒤
    InsertFieldMemo를 실행하면 그 지점에 빈 메모 필드가 생긴다.
  · 메모 내용은 COM 타이핑으로 넣지 않는다. 두 번째 메모부터 커서가 앞 메모
    내부에 머무는 문제가 있어서, XML 후처리로 subList에 직접 써 넣는다.
  · 메모는 문서 순서대로 만든다. 한글이 만든 순서로 번호를 매기므로 번호가 저절로
    문서 순서가 된다. XML에서 번호(Number/ID/Command)를 고쳐 쓰면 한글이 다시 저장할 때
    메모 시작·끝 짝이 어긋나 파일이 손상되므로 절대 고치지 않는다(2026-11-02 확인).
"""
import json
import os
import re
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwp_core
import hwpx_doc
from lxml import etree

P = hwpx_doc.P


# ── 앵커 유일성 검사 ───────────────────────────────────────────────────────
def check_anchor(text, anchor):
    """문서 전체 텍스트에서 앵커가 정확히 1회 나오는지."""
    if not anchor:
        return 0
    return text.count(anchor)


# ── 같은 문단에서 겹치는 앵커 합치기 ─────────────────────────────────────
def merge_overlapping(memos, paras):
    """한 문단 안에서 앵커 범위가 겹치는 메모를 앞 메모 하나로 합친다.

    한글은 찾은 문구 전체를 메모 범위로 잡는다. 범위가 겹치면 메모 안에 메모가 생겨
    시작·끝 짝이 어긋나고(다시 저장·메모 삭제 시 손상 위험), 일부만 겹치면 앞 메모의
    끝 표시가 뒤 앵커를 갈라 한글 찾기가 실패해 메모가 빠진다(unplanted).
    Returns (합친 메모 목록, [{"into": 앞 앵커, "merged": 뒤 앵커}])
    """
    def pos(m):
        a = (m.get("anchor") or "").strip()
        if not a or hwpx_doc.count_in_paragraphs(paras, a) != 1:
            return None          # 없거나 여러 번 나오는 앵커는 뒤에서 따로 보고한다
        for i, p in enumerate(paras):
            k = p.find(a)
            if k >= 0:
                return (i, k, k + len(a))
        return None

    keyed = [(pos(m), n, m) for n, m in enumerate(memos)]
    absorbed = {}            # 뒤 메모 번호 -> 합쳐질 앞 메모 번호
    head = None
    for p, n, m in sorted((x for x in keyed if x[0]), key=lambda x: (x[0][0], x[0][1], x[1])):
        if head and head[0][0] == p[0] and p[1] < head[0][2]:
            absorbed[n] = head[1]
            continue
        head = (p, n)
    if not absorbed:
        return list(memos), []

    out, merged = [], []
    for p, n, m in keyed:
        if n in absorbed:
            continue
        extra = sorted((k for k, h in absorbed.items() if h == n), key=lambda k: keyed[k][0][1])
        if extra:
            m = dict(m)
            m["text"] = " / ".join([m["text"].strip()] + [memos[k]["text"].strip() for k in extra])
            merged += [{"into": m["anchor"], "merged": memos[k]["anchor"]} for k in extra]
        out.append(m)
    return out, merged


# ── COM: 빈 메모 필드만 심기 ──────────────────────────────────────────────
def plant_memo_fields(hwpx, anchors, save=True, try_fallback=True):
    """앵커마다 빈 메모 필드를 만든다. 성공한 앵커 목록을 돌려준다.

    try_fallback=True 이면 한글이 못 찾은 앵커에 대해 더 짧은 대체 앵커를
    자동으로 시도한다(앞 60% → 앞 40%). 반환값의 두 번째 항목은
    {원래앵커: 실제로 찾은 문자열} 매핑이다.
    """
    # Save() 시 파일 접근 확인창이 뜨므로 구간 전체에 워커를 걸어 둔다
    paras = hwpx_doc.paragraph_texts(hwpx)
    worker = hwp_core._DialogWorker().start()
    planted = []
    used = {}
    try:
        hwp, ok = hwp_core.open_hwp(hwpx, "HWPX", visible=True, own_worker=False)
        if not ok:
            hwp_core.close_hwp(hwp)
            raise RuntimeError("한글에서 문서를 열지 못했습니다.")
        try:
            for i, anchor in enumerate(anchors, 1):
                tried = [anchor]
                if try_fallback:
                    n = len(anchor)
                    for cut in (int(n * 0.6), int(n * 0.4)):
                        if 8 <= cut < n and hwpx_doc.count_in_paragraphs(paras, anchor[:cut]) == 1:
                            tried.append(anchor[:cut])
                hit = None
                for cand in tried:
                    hwp.HAction.Run("MoveDocBegin")
                    fp = hwp.HParameterSet.HFindReplace
                    hwp.HAction.GetDefault("RepeatFind", fp.HSet)
                    fp.FindString = cand
                    fp.Direction = 1
                    fp.IgnoreMessage = 1
                    if hwp.HAction.Execute("RepeatFind", fp.HSet):
                        hit = cand
                        break
                    time.sleep(0.02)
                if hit is None:
                    continue
                time.sleep(0.05)
                if hwp.HAction.Run("InsertFieldMemo"):
                    planted.append(anchor)
                    used[anchor] = hit
                time.sleep(0.05)
            if save:
                # 일부 한글 버전은 인수 없는 Save()를 '매개 변수 개수 오류'로 거부한다
                hwp.SaveAs(hwpx, "HWPX", "")
        finally:
            hwp_core.close_hwp(hwp)
    finally:
        time.sleep(0.3)
        worker.stop()
    time.sleep(0.3)
    return planted, used


# ── XML: 메모 내용 채우기 ────────────────────────────────────────────────
def fill_memo_texts(hwpx, mapping, char_pr="1"):
    """앵커 -> 메모 내용 매핑으로 subList를 채운다.

    Returns (채운 개수, 매칭 실패 앵커 목록)
    """
    from collections import defaultdict
    by_anchor = defaultdict(list)
    for anchor, text in mapping:
        by_anchor[anchor].append(text)

    result = {"filled": 0, "unmatched": []}
    used = set()

    def mutate(root):
        for fb in hwpx_doc.iter_memos(root):
            after = hwpx_doc.anchor_after(fb)
            hit = None
            for anchor, texts in by_anchor.items():
                if anchor in used:
                    continue
                if after.startswith(anchor):
                    hit = anchor
                    break
            if hit is None:
                continue
            # 여러 메모가 같은 앵커를 쓰는 경우 앞에서부터 소비
            queue = by_anchor[hit]
            if not queue:
                continue
            text = queue.pop(0)
            hwpx_doc.set_memo_text(fb, text, char_pr=char_pr)
            result["filled"] += 1
            if not queue:
                used.add(hit)

    hwpx_doc.rewrite_hwpx(hwpx, hwpx, mutate)
    result["unmatched"] = [a for a in by_anchor if a not in used]
    return result


def renumber(hwpx):
    def mutate(root):
        hwpx_doc.renumber_memos(root)
    hwpx_doc.rewrite_hwpx(hwpx, hwpx, mutate)


def _replace_retry(src, dst, tries=20, delay=0.25):
    """한글이 파일 핸들을 놓는 데 시간이 걸리므로 재시도하며 교체."""
    for i in range(tries):
        try:
            os.replace(src, dst)
            return True
        except PermissionError:
            time.sleep(delay)
    return False


# ── 한글 왕복(정규화 + 호환 검증) ────────────────────────────────────────
def roundtrip(hwpx):
    # SaveAs 시에도 파일 접근 확인창이 뜨므로 구간 전체에 워커를 걸어 둔다
    worker = hwp_core._DialogWorker().start()
    tmp = hwpx + ".rt.hwpx"
    try:
        hwp, ok = hwp_core.open_hwp(hwpx, "HWPX", visible=True, own_worker=False)
        if not ok:
            hwp_core.close_hwp(hwp)
            return False
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
            hwp.SaveAs(tmp, "HWPX", "")
        finally:
            hwp_core.close_hwp(hwp)
    finally:
        time.sleep(0.3)
        worker.stop()
    time.sleep(0.3)
    if os.path.exists(tmp):
        return _replace_retry(tmp, hwpx)
    return False


# ── 앵커 기준 검증 ────────────────────────────────────────────────────────
def verify(hwpx, mapping):
    import zipfile
    z = zipfile.ZipFile(hwpx)
    root = etree.fromstring(z.read("Contents/section0.xml"))
    got = []
    for fb in hwpx_doc.iter_memos(root):
        got.append((hwpx_doc.anchor_after(fb), hwpx_doc.memo_text(fb)))

    def norm(s):
        return "".join(s.split())

    ok = 0
    details = []
    for anchor, text in mapping:
        found = None
        for a, t in got:
            if a.startswith(anchor):
                found = t
                break
        same = found is not None and norm(found) == norm(text)
        ok += same
        details.append({"anchor": anchor, "ok": same,
                        "expected_len": len(text),
                        "got_len": len(found) if found else -1})
    return ok, len(mapping), details


def _copy_retry(src, dst, tries=20, delay=0.25):
    for i in range(tries):
        try:
            shutil.copy(src, dst)
            return True
        except PermissionError:
            time.sleep(delay)
    return False


def insert_memos(src_hwpx, memos, workdir, roundtrip_save=True):
    """전체 파이프라인. memos = [{"anchor":.., "text":..}, ...]

    한글은 다음 두 번만 연다.
      1) plant_memo_fields — 메모 필드 삽입
      2) roundtrip — 호환 검증/정규화 (roundtrip_save=False면 생략)
    """

    os.makedirs(workdir, exist_ok=True)
    work = os.path.join(workdir, "_memo_work.hwpx")
    if os.path.normcase(os.path.realpath(src_hwpx)) == os.path.normcase(os.path.realpath(work)):
        raise ValueError("원본과 작업 파일 경로가 같습니다. 다른 workdir를 지정하세요.")
    if os.path.exists(work):
        for _ in range(20):
            try:
                os.remove(work)
                break
            except PermissionError:
                time.sleep(0.25)
    if not _copy_retry(src_hwpx, work):
        raise RuntimeError("작업 파일을 만들지 못했습니다(파일이 잠겨 있음).")

    paras = hwpx_doc.paragraph_texts(work)
    memos, merged = merge_overlapping(memos, paras)
    report = {"total": len(memos), "unique_ok": 0, "duplicate": [],
              "missing": [], "planted": 0, "filled": 0, "verified": 0,
              "details": [], "merged_overlap": merged}

    # 1) 앵커 검증
    usable = []
    for m in memos:
        anchor = (m.get("anchor") or "").strip()
        text = (m.get("text") or "").strip()
        if not anchor or not text:
            report["missing"].append(anchor)
            continue
        # 한글 찾기는 문단 경계·탭·강제 줄바꿈을 넘지 못하므로 문단 단위로 센다
        c = hwpx_doc.count_in_paragraphs(paras, anchor)
        if c == 0:
            report["missing"].append(anchor)
            continue
        if c > 1:
            report["duplicate"].append({"anchor": anchor, "count": c})
            continue
        report["unique_ok"] += 1
        usable.append((anchor, text))

    if not usable:
        return None, report

    # 문서 순서대로 만든다: 한글 메모 번호가 생성 순서를 따르므로 번호를 따로 고칠 필요가 없다
    def doc_pos(item):
        for i, p in enumerate(paras):
            k = p.find(item[0])
            if k >= 0:
                return (i, k)
        return (len(paras), 0)
    usable.sort(key=doc_pos)

    # 2) 빈 메모 필드 심기 (한글을 딱 1회만 연다. 못 찾은 앵커는 자동 재시도)
    planted, used = plant_memo_fields(work, [a for a, _ in usable])
    report["planted"] = len(planted)
    report["fallback"] = {k: v for k, v in used.items() if k != v}
    report["unplanted"] = [a for a, _ in usable if a not in planted]

    # 메모 필드는 '한글이 실제로 찾은 문자열' 뒤에 붙으므로 그 기준으로 채운다
    fill_map = [(used.get(a, a), t) for a, t in usable if a in planted]
    usable = fill_map

    # 3) 내용 채우기
    res = fill_memo_texts(work, usable)
    report["filled"] = res["filled"]
    report["unmatched"] = res["unmatched"]

    # 4) 한글 왕복 (호환 검증 + 정규화). 번호는 고치지 않는다(renumber 금지).
    report["roundtrip"] = roundtrip(work) if roundtrip_save else "skipped"

    # 5) 검증: 내용 + 메모 시작·끝 짝(어긋나면 재저장·메모 삭제 시 손상)
    import zipfile
    with zipfile.ZipFile(work) as z:
        report["pairing"] = hwpx_doc.memo_pairing(etree.fromstring(z.read("Contents/section0.xml")))
    ok, total, details = verify(work, usable)
    report["verified"] = ok
    report["verify_total"] = total
    report["details"] = details
    # 검증은 실제 검색 문자열로 하고, 보고서는 원래 앵커로 입력 메모와 연결한다.
    original_by_used = {actual: original for original, actual in used.items()}
    for detail in details:
        detail["used_anchor"] = detail["anchor"]
        detail["anchor"] = original_by_used.get(detail["anchor"], detail["anchor"])
    report["stats"] = hwpx_doc.document_stats(work)
    report["body_unchanged"] = hwpx_doc.body_text(src_hwpx) == hwpx_doc.body_text(work)
    return work, report

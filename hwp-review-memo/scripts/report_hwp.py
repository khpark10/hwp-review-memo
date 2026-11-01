# -*- coding: utf-8 -*-
"""report_hwp.py — 검토 결과보고서를 한글 문서(.hwpx)로 만든다.

.md 대신 한글 문서로 내보내면 바로 열어 보고 인쇄·공유할 수 있다.
한글 COM으로 새 문서를 만들어 쓰고, 스타일은 '본문'을 쓴다.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwp_core


def _insert_text(hwp, text):
    act = hwp.CreateAction("InsertText")
    ps = act.CreateSet()
    act.GetDefault(ps)
    ps.SetItem("Text", text)
    act.Execute(ps)


def _break_para(hwp):
    act = hwp.CreateAction("BreakPara")
    ps = act.CreateSet()
    act.GetDefault(ps)
    act.Execute(ps)


def _set_style(hwp, style_id):
    """문단 스타일 지정."""
    act = hwp.CreateAction("Style")
    ps = act.CreateSet()
    act.GetDefault(ps)
    ps.SetItem("Style", style_id)
    act.Execute(ps)


def _make_table(hwp, rows, cols):
    act = hwp.CreateAction("TableCreate")
    ps = act.CreateSet()
    act.GetDefault(ps)
    ps.SetItem("Rows", rows)
    ps.SetItem("Cols", cols)
    ps.SetItem("Width", 42000)
    act.Execute(ps)


def build_report(stats, rep, memos, orig_name, out_hwpx):
    """검토 결과 한글 문서 생성."""
    # 저장 시에도 파일 접근 확인창이 뜨므로 워커를 켜 둔다
    worker = hwp_core._DialogWorker().start()
    hwp, ok = hwp_core.open_hwp_empty()
    if not ok:
        worker.stop()
        raise RuntimeError("한글 새 문서를 만들지 못했습니다.")

    try:
        # ── 제목 ──
        _insert_text(hwp, "문서 검토 결과")
        _break_para(hwp)
        _insert_text(hwp, f"대상: {orig_name}")
        _break_para(hwp)
        _insert_text(hwp, "검토일: " + time.strftime("%Y-%m-%d"))
        _break_para(hwp)
        _break_para(hwp)

        # ── 요약 ──
        _insert_text(hwp, "1. 요약")
        _break_para(hwp)
        summary = [
            f"입력 메모 {rep['total']}건 / 앵커 확인 {rep['unique_ok']}건 / "
            f"메모 삽입 {rep['filled']}건 / 내용 검증 {rep.get('verified', 0)}건",
            "한글 재저장 검증: " + ("성공" if rep.get("roundtrip") is True else
                                   "생략(--fast)" if rep.get("roundtrip") == "skipped" else "실패"),
            "본문 문자열 비교: " + ("일치" if rep.get("body_unchanged") is True else "불일치"),
        ]
        for s in summary:
            _insert_text(hwp, "  · " + s)
            _break_para(hwp)
        _break_para(hwp)

        # ── 보존 확인 ──
        _insert_text(hwp, "2. 원본 보존 확인")
        _break_para(hwp)
        rows = [
            ("그림", stats["pic"], stats.get("pic_result", stats["pic"])),
            ("표", stats["tbl"], stats.get("tbl_result", stats["tbl"])),
            ("수식", stats["eq"], stats.get("eq_result", stats["eq"])),
            ("본문 문단", stats["body_paragraphs"], stats.get("body_paragraphs_result", stats["body_paragraphs"])),
            ("본문 글자", stats["body_chars"], stats.get("body_chars_result", stats["body_chars"])),
            ("메모", stats["memo"], stats.get("memo_result", stats["memo"])),
        ]
        for label, before, after in rows:
            mark = "동일" if before == after else f"{after}"
            _insert_text(hwp, f"  · {label}: {before} → {mark}")
            _break_para(hwp)
        _break_para(hwp)

        # ── 메모 목록 ──
        _insert_text(hwp, "3. 메모 목록")
        _break_para(hwp)
        for i, m in enumerate(memos, 1):
            text = (m.get("text") or "").strip()
            # "[검토-오류] 본문" -> 유형과 본문 분리
            if text.startswith("[") and "]" in text:
                head, body = text.split("]", 1)
                kind = head.strip("[").split("-")[-1]
                body = body.strip()
            else:
                kind, body = (m.get("type") or "기타"), text
            _insert_text(hwp, f"{i}. [{kind}] {body}")
            _break_para(hwp)
            _break_para(hwp)

        # ── 주의사항 ──
        _insert_text(hwp, "※ 메모는 한글에서 '보기 → 메모'(Ctrl+Alt+M)로 확인합니다.")
        _break_para(hwp)
        _insert_text(hwp, "※ 메모는 인쇄에 포함되지 않습니다(한글 기본 설정).")
        _break_para(hwp)

        if os.path.exists(out_hwpx):
            os.remove(out_hwpx)
        ok = hwp.SaveAs(out_hwpx, "HWPX", "")
        return bool(ok)
    finally:
        time.sleep(0.3)
        worker.stop()
        hwp_core.close_hwp(hwp)


if __name__ == "__main__":
    print("report_hwp module")

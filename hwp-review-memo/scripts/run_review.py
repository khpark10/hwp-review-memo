# -*- coding: utf-8 -*-
"""run_review.py — 검토 메모 삽입 파이프라인 CLI.

memos.json 형식:
  [ {"anchor": "본문에서 유일한 문구", "text": "[검토-오류] 지적 내용", "type": "오류"},
    ... ]
  type 은 선택(결과 보고서 분류용).

사용:
  python run_review.py "문서.hwpx" memos.json --apply
  python run_review.py "문서.hwpx" memos.json           # 모의 실행(검증만)
"""
import argparse
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hwp_core
import hwpx_doc
from insert_memo import insert_memos, merge_overlapping
from extract import ensure_hwpx


def validate_memos(data):
    """LLM 입력 오류는 한글 실행 전에 설명하고 중단한다."""
    if isinstance(data, dict) and "memos" in data:
        data = data["memos"]
    if not isinstance(data, list):
        raise ValueError('memos.json은 배열 또는 {"memos": [...]} 형식이어야 합니다.')
    seen = set()
    for i, memo in enumerate(data, 1):
        if not isinstance(memo, dict):
            raise ValueError(f"메모 {i}: 객체가 아닙니다.")
        for key in ("anchor", "text"):
            if not isinstance(memo.get(key), str) or not memo[key].strip():
                raise ValueError(f"메모 {i}: {key}는 비어 있지 않은 문자열이어야 합니다.")
            memo[key] = memo[key].strip()
        if "type" in memo and not isinstance(memo["type"], str):
            raise ValueError(f"메모 {i}: type은 문자열이어야 합니다.")
        if memo["anchor"] in seen:
            raise ValueError(f"메모 {i}: 같은 앵커의 의견은 하나로 합치세요.")
        seen.add(memo["anchor"])
    return data


def review_complete(rep, orig_stats, roundtrip_required=True):
    """성공한 부분만의 n/n 검증을 전체 완료로 오인하지 않는다."""
    total = rep["total"]
    count_keys = ("unique_ok", "planted", "filled", "verified", "verify_total")
    preserved_keys = ("pic", "tbl", "eq", "body_paragraphs", "body_chars")
    return (all(rep.get(k) == total for k in count_keys)
            and not any(rep.get(k) for k in ("duplicate", "missing", "unplanted", "unmatched"))
            and rep.get("body_unchanged") is True
            and all(orig_stats.get(k) == rep.get("stats", {}).get(k) for k in preserved_keys)
            and rep.get("pairing", {}).get("paired") == total
            and rep.get("pairing", {}).get("numbers_in_order") is True
            and (not roundtrip_required or rep.get("roundtrip") is True))


def roundtrip_label(value):
    return "성공" if value is True else ("생략(--fast)" if value == "skipped" else "실패")


def check_text_only(hwpx, memos):
    """한글을 열지 않고 XML 텍스트만으로 앵커를 점검한다."""
    full = hwpx_doc.full_text(hwpx)
    paras = hwpx_doc.paragraph_texts(hwpx)
    rep = {"unique_ok": 0, "duplicate": [], "missing": [], "crossing": []}
    for m in memos:
        a = (m.get("anchor") or "").strip()
        if not a:
            rep["missing"].append(a)
            continue
        c = hwpx_doc.count_in_paragraphs(paras, a)
        if c == 0 and full.count(a):
            # 이어 붙인 전체 글에는 있지만 한 문단 안에는 없음 → 한글 찾기가 실패한다
            rep["missing"].append(a)
            rep["crossing"].append(a)
        elif c == 0:
            rep["missing"].append(a)
        elif c > 1:
            rep["duplicate"].append({"anchor": a, "count": c})
        else:
            rep["unique_ok"] += 1
    return rep


def fmt_stats(a, b):
    """본문 보존 여부를 정확히 보여준다.

    메모가 붙으면 전체 문단/글자 수는 늘어나는 것이 정상이다.
    '메모를 뺀 본문' 수치가 같아야 본문이 훼손되지 않은 것이다.
    """
    rows = [
        ("그림", "pic", True),
        ("표", "tbl", True),
        ("수식", "eq", True),
        ("본문 문단", "body_paragraphs", True),
        ("본문 글자", "body_chars", True),
        ("전체 문단", "paragraphs", False),
        ("전체 글자", "text_chars", False),
        ("메모", "memo", False),
    ]
    lines = []
    for label, key, must_match in rows:
        va, vb = a.get(key, 0), b.get(key, 0)
        if must_match:
            mark = "OK" if va == vb else "★변경"
        else:
            mark = "증가" if vb > va else ("동일" if vb == va else "감소")
        lines.append(f"  {label:<9} 원본 {va:>7}  결과 {vb:>7}  {mark}")
    return "\n".join(lines)


def write_report(path, src, out, rep, memos, orig_stats):
    types = {}
    for m in memos:
        t = m.get("type") or "기타"
        types[t] = types.get(t, 0) + 1

    L = []
    L.append("# 문서 검토 결과\n")
    L.append(f"- 원본: `{os.path.basename(src)}`")
    L.append(f"- 메모본: `{os.path.basename(out)}`\n")
    L.append("## 요약\n")
    L.append(f"| 항목 | 값 |")
    L.append(f"|---|---|")
    L.append(f"| 입력 메모 | {rep['total']}건 |")
    L.append(f"| 앵커 유일 확인 | {rep['unique_ok']}건 |")
    L.append(f"| 메모 필드 생성 | {rep['planted']}건 |")
    L.append(f"| 내용 기록 | {rep['filled']}건 |")
    L.append(f"| 최종 검증 일치 | {rep.get('verified', 0)}/{rep.get('verify_total', 0)}건 |")
    L.append(f"| 한글 왕복 저장 | {roundtrip_label(rep.get('roundtrip'))} |")
    L.append(f"| 본문 문자열 일치 | {'일치' if rep.get('body_unchanged') is True else '불일치'} |\n")
    if rep.get("unplanted") or rep.get("unmatched"):
        L.append("### 삽입 또는 내용 기록 실패\n")
        for anchor in rep.get("unplanted", []) + rep.get("unmatched", []):
            L.append(f"- `{anchor}`")
        L.append("")

    if rep["duplicate"]:
        L.append("### 앵커가 여러 번 등장 (수동 확인 필요)\n")
        for d in rep["duplicate"]:
            L.append(f"- `{d['anchor'][:60]}` … {d['count']}회")
        L.append("")
    if rep["missing"]:
        L.append("### 문서에서 찾지 못한 앵커\n")
        for a in rep["missing"]:
            L.append(f"- `{(a or '')[:60]}`")
        L.append("")

    L.append("## 보존 확인\n")
    L.append("```")
    L.append(fmt_stats(orig_stats, rep.get("stats", {})))
    L.append("```\n")

    L.append("## 메모 목록\n")
    L.append("| # | 유형 | 위치(앵커) | 내용 |")
    L.append("|---|---|---|---|")
    for i, m in enumerate(memos, 1):
        anchor = (m.get("anchor") or "").replace("|", "/")[:40]
        text = (m.get("text") or "").replace("|", "/")
        # 접두어 [검토-유형] 제거
        body = text.split("]", 1)[1].strip() if text.startswith("[") and "]" in text else text
        t = m.get("type") or (text.split("]")[0].replace("[", "").split("-")[-1]
                              if text.startswith("[") else "기타")
        L.append(f"| {i} | {t} | {anchor}… | {body} |")
    L.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def main():
    ap = argparse.ArgumentParser(description="HWP/HWPX 검토 메모 삽입")
    ap.add_argument("source", help="원본 문서(.hwp/.hwpx)")
    ap.add_argument("memos", help="memos.json")
    ap.add_argument("-o", "--outdir", default=None, help="산출물 폴더(기본: 원본 옆)")
    ap.add_argument("--suffix", default="_검토메모", help="출력 파일 접미어")
    ap.add_argument("--apply", action="store_true", help="실제 파일 생성")
    ap.add_argument("--workdir", default=None, help="중간 작업 폴더")
    ap.add_argument("--no-report", action="store_true",
                    help="검토 결과 한글 문서를 만들지 않음")
    ap.add_argument("--md", action="store_true",
                    help="검토 결과를 마크다운(.md)으로도 함께 저장")
    ap.add_argument("--fast", action="store_true",
                    help="한글 재저장(왕복 검증)을 생략해 한글을 1회만 연다")
    args = ap.parse_args()

    src = os.path.abspath(args.source)
    if not os.path.exists(src):
        raise SystemExit(f"파일 없음: {src}")
    try:
        memos = validate_memos(hwpx_doc.read_json_any(args.memos))
    except (ValueError, OSError) as e:
        raise SystemExit(f"메모 입력 오류: {e}")
    if not memos:
        print("입력 메모 0건: 삽입할 의견이 없어 파일을 만들지 않았습니다.")
        return 0

    outdir = args.outdir or os.path.dirname(src)
    workdir = args.workdir or os.path.join(os.path.dirname(src), "_review_work")
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(workdir, exist_ok=True)

    stem = os.path.splitext(os.path.basename(src))[0]
    outfile = os.path.join(outdir, stem + args.suffix + ".hwpx")
    report_hwp = os.path.join(outdir, stem + "_검토결과.hwpx")
    report_md = os.path.join(outdir, stem + "_검토결과.md")
    for target in (outfile, report_hwp, report_md, os.path.join(workdir, "_memo_work.hwpx")):
        same = os.path.normcase(os.path.realpath(src)) == os.path.normcase(os.path.realpath(target))
        if same or (os.path.exists(target) and os.path.samefile(src, target)):
            raise SystemExit("원본과 출력/작업 파일 경로가 같습니다. 다른 경로 또는 접미어를 지정하세요.")

    print(f"[1/3] 원본 준비: {os.path.basename(src)}")
    hwpx = ensure_hwpx(src, workdir)
    hwpx_doc.check_review_scope(hwpx, for_insert=True)
    orig_stats = hwpx_doc.document_stats(hwpx)
    print("      원본 통계:", orig_stats)
    # 한 문단에서 앵커가 겹치면 메모 안에 메모가 생겨 짝이 어긋나므로 앞 메모에 합친다
    memos, merged = merge_overlapping(memos, hwpx_doc.paragraph_texts(hwpx))
    for m in merged:
        print(f"      앵커 겹침 → 합침: '{m['merged'][:30]}' → '{m['into'][:30]}'")

    if not args.apply:
        # HWPX는 한글 없이 점검한다. HWP는 위에서 최초 변환이 필요하다.
        print(f"[2/3] 앵커 점검 {len(memos)}건 (한글 미실행)")
        rep = check_text_only(hwpx, memos)
        print(f"      유일확인 {rep['unique_ok']} / 중복 {len(rep['duplicate'])} / "
              f"본문에 없음 {len(rep['missing'])}")
        for d in rep["duplicate"]:
            print(f"      중복 {d['count']}회: {d['anchor'][:60]}")
        for a in rep["missing"]:
            why = "문단 경계/제어문자 걸침" if a in rep["crossing"] else "없음"
            print(f"      {why}: {(a or '')[:60]}")
        print("[3/3] 모의 실행. 파일을 만들지 않았습니다.")
        return 0 if not (rep["duplicate"] or rep["missing"]) else 2

    print(f"[2/3] 메모 {len(memos)}건 삽입")
    work, rep = insert_memos(hwpx, memos, workdir,
                             roundtrip_save=not args.fast)
    if work is None:
        print("      삽입 가능한 메모가 없습니다.")
        return 1

    print(f"      앵커유일 {rep['unique_ok']} / 필드생성 {rep['planted']} / "
          f"내용기록 {rep['filled']} / 검증 {rep.get('verified')}/{rep.get('verify_total')}")

    complete = review_complete(rep, orig_stats, roundtrip_required=not args.fast)
    with open(os.path.join(workdir, "insert_result.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    for key in ("missing", "unplanted", "unmatched"):
        for anchor in rep.get(key, []):
            print(f"      {key}: {anchor}")
    for item in rep.get("duplicate", []):
        print(f"      중복 {item['count']}회: {item['anchor']}")
    print(f"      왕복 검증: {roundtrip_label(rep.get('roundtrip'))}")
    pr = rep.get("pairing", {})
    print(f"      메모 시작·끝 짝: {pr.get('paired')}/{pr.get('memos')}"
          f" / 번호 순서 {'정상' if pr.get('numbers_in_order') else '어긋남'}")
    print(f"      본문 문자열: {'일치' if rep.get('body_unchanged') else '불일치'}")
    print(fmt_stats(orig_stats, rep.get("stats", {})))
    report_failed = False

    if args.apply:
        print("[3/3] 산출물 기록")
        if os.path.exists(outfile):
            os.remove(outfile)
        shutil.copy(work, outfile)
        print(f"      메모본: {outfile}")

        if not args.no_report:
            try:
                from report_hwp import build_report
                # 실제로 삽입된 메모만 보고서에 싣는다
                inserted_anchors = {d["anchor"] for d in rep.get("details", []) if d["ok"]}
                used_memos = [m for m in memos if (m.get("anchor") or "").strip() in inserted_anchors]
                stats_for_report = dict(orig_stats)
                stats_for_report.update({
                    "pic_result": rep["stats"].get("pic"),
                    "tbl_result": rep["stats"].get("tbl"),
                    "eq_result": rep["stats"].get("eq"),
                    "body_paragraphs_result": rep["stats"].get("body_paragraphs"),
                    "body_chars_result": rep["stats"].get("body_chars"),
                    "memo_result": rep["stats"].get("memo"),
                })
                if not build_report(stats_for_report, rep, used_memos,
                                    os.path.basename(src), report_hwp):
                    raise RuntimeError("한글 SaveAs가 실패했습니다.")
                print(f"      결과보고서(한글): {report_hwp}  ({len(used_memos)}건 수록)")
            except Exception as e:
                report_failed = True
                print(f"      결과보고서 생성 실패: {str(e)[:80]}")
                print("      (메모본은 별도로 저장되었습니다. 위 검증 결과를 확인하세요.)")

        if args.md:
            write_report(report_md, src, outfile, rep, memos, orig_stats)
            print(f"      결과보고서(md): {report_md}")
    else:
        print("[3/3] 모의 실행 (--apply 없음). 검증만 수행했습니다.")

    bad = [d for d in rep.get("details", []) if not d["ok"]]
    if bad:
        print(f"\n주의: 내용 불일치 {len(bad)}건")
        for d in bad[:5]:
            print(f"   - {d['anchor'][:40]} (기대 {d['expected_len']}자 / 실제 {d['got_len']}자)")
        return 2
    if not complete or report_failed:
        print("\n검토 미완료: 입력 전체의 삽입·내용·보존·보고서 검증 결과를 확인하세요.")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

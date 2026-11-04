"""Reproduce numeric-review gaps without contacting a model or opening Hancom.

Run from any directory: python -B audit/numeric_pipeline/verify.py
This is audit evidence for the current implementation, not a regression suite
asserting that these defects should remain. JSON is written beside this file.
"""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT / "로컬모델_비교" / "llm_review"),
    str(ROOT / "hwp-review-memo" / "scripts"),
]
import check_numbers as cn
import llm
import prompts
import review
import rules
import tables
from anchors import Anchors


def table(*rows):
    width = len(rows[0].split(" | "))
    return [f"┌표 {len(rows)}행x{width}열", *["│ " + r for r in rows], "└"]


class ModelStub:
    def __init__(self, mode):
        self.mode = mode
        self.calls = self.cached = self.failed = self.seconds = 0

    def chat_json(self, task, *args):
        self.calls += 1
        if self.mode == "invented_numeric_memo" and task == "숫자판정":
            return {"results": [{
                "id": 1, "is_issue": True,
                "memo": "정확한 계산 결과는 999천원입니다. 999천원으로 고쳐 주세요.",
            }]}
        if self.mode == "ungrounded_consistency" and task == "앞뒤모순":
            return {"findings": [{
                "confidence": "높음", "type": "수치", "line": 1,
                "quote": "사업량 : 40개",
                "problem": "40개에 2를 곱하면 999개입니다.",
                "suggestion": "999개로 고쳐 주세요.",
            }]}
        if task in ("숫자판정", "항목대조"):
            return {"results": []}
        return {"findings": []}


def run_pipeline(mode, text):
    # Keep the real candidate generation, orchestration, filtering, and anchoring.
    # Substitute only HWPX input and model transport; never call apply/COM.
    doc = SimpleNamespace(
        check_review_scope=lambda p: None,
        dump_with_tables=lambda p: text,
        paragraph_texts=lambda p: text.splitlines(),
    )
    ext = SimpleNamespace(ensure_hwpx=lambda src, wd: src)
    args = SimpleNamespace(no_apply=True, keep_medium=False, chunk_lines=60)
    with tempfile.TemporaryDirectory(prefix="hwp_numeric_audit_") as wd:
        with contextlib.redirect_stdout(io.StringIO()):
            summary = review.review_document(
                "sample.hwpx", args, lambda log: ModelStub(mode), [], wd, wd,
                (doc, ext, rules, Anchors, prompts),
            )
        memo_file = Path(wd) / "sample" / "memos.json"
        memos = json.loads(memo_file.read_text(encoding="utf-8"))
    summary.pop("sec", None)
    return {"summary": summary, "memos": memos}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cases = []

    def record(name, reproduced, actual, expectation):
        cases.append({"case": name, "gap_reproduced": bool(reproduced),
                      "expected": expectation, "actual": actual})

    normal = cn.check_formulas(["100천원 × 2 = 300천원"])
    assert normal and normal[0][2] == 200.0
    correct = cn.check_formulas(["100천원 × 2 = 200천원"])
    assert correct == []

    for text, expected in [
        ("100천원 × 2 = 0천원", "Flag nonzero product reported as zero."),
        ("100 × 2 = 201", "Do not silently allow 2% for an exact equation."),
        ("0.1 × 2 = 0.8", "Use displayed precision, not a universal 1-unit floor."),
        ("100 × (2 + 3) = 900", "Evaluate supported grammar or report unreviewed syntax."),
    ]:
        actual = cn.check_formulas([text])
        record("formula: " + text, not actual, actual, expected)

    try:
        cn.check_formulas(["100 ÷ 0 = 2", "100천원 × 2 = 300천원"])
        actual = {"exception": None}
    except Exception as exc:
        actual = {"exception": type(exc).__name__, "message": str(exc)}
    record("division_by_zero", actual["exception"] == "ZeroDivisionError", actual,
           "Record invalid equation and continue checking the rest of the document.")

    table_cases = [
        ("flat_total_column", table(
            "항목 | 계 | A | B", "사업가 | 999 | 40 | 60", "사업나 | 100 | 40 | 60")),
        ("flat_total_row", table(
            "항목 | 금액", "합계 | 999", "A | 40", "B | 60")),
        ("numeric_year_headers", table(
            "사업 | 연도별 계획 | ← | ←", "↑ | 계 | 2026 | 2027",
            "사업가 | 999 | 40 | 60", "사업나 | 100 | 40 | 60")),
        ("single_data_row", table(
            "사업 | 계획 | ← | ←", "↑ | 계 | A | B", "시설가 | 999 | 40 | 60")),
        ("exact_count_off_by_one", table(
            "사업 | 수량 | ← | ←", "↑ | 계 | A | B",
            "시설가 | 11 | 5 | 5", "시설나 | 10 | 5 | 5")),
    ]
    for name, lines in table_cases:
        actual = {"pipeline": rules.numeric_candidates(lines),
                  "standalone_general_checker": cn.check_table_sums(lines),
                  "detected_header_rows": tables.header_count(tables.parse_tables(lines)[0][2])}
        record(name, not actual["pipeline"], actual,
               "Find the deliberately incorrect total without requiring the LLM to calculate.")
    grouped = table("사업 | 계획 | ← | ←", "↑ | 계 | A | B",
                    "사업가 | 999 | 40 | 60", "사업나 | 100 | 40 | 60")
    assert rules.numeric_candidates(grouped), "Control: grouped-header path should work."

    for a, b, expected in [
        ("1,000백만원", "1000백만원", "Equal numeric amounts must not produce a discrepancy."),
        ("100.5백만원", "100.7백만원", "Compare complete decimals, not suffixes 5 and 7."),
    ]:
        lines = ["공원 정비사업", "○ 총사업비 : " + a,
                 "사업계획 검토의견서", "○ 총사업비 : " + b]
        _, actual = rules.field_pairs(lines, 0, len(lines), 2)
        record("amount_comparison: " + a + " / " + b, bool(actual), actual, expected)

    for mode, text in [
        ("invented_numeric_memo", "100천원 × 2 = 300천원"),
        ("missing_numeric_result", "100천원 × 2 = 300천원"),
        ("ungrounded_consistency", "사업량 : 40개"),
    ]:
        actual = run_pipeline(mode, text)
        if mode == "missing_numeric_result":
            reproduced = not actual["memos"] and actual["summary"]["llm_failed"] == 0
            expected = "Every candidate ID must receive a valid decision, or remain explicitly unreviewed."
        else:
            reproduced = any("999" in memo["text"] for memo in actual["memos"])
            expected = "Block arithmetic claims without program-verified provenance before writing memos."
        record(mode, reproduced, actual, expected)

    transport = llm.LLM("http://unused", "stub")
    transport._chat = lambda *args: ("{}", 0, 0, None, {})
    obj = transport.chat_json("숫자판정", "s", "u", prompts.NUMERIC_SCHEMA)
    record("invalid_schema_accepted", obj == {} and transport.failed == 0,
           {"response": obj, "failed": transport.failed},
           "Validate required properties and types locally, even if the backend promises a schema.")

    transport = llm.LLM("http://unused", "stub")
    partial = json.dumps({"results": [{"id": 1, "is_issue": False, "memo": ""}]})[:-2] + ","
    transport._chat = lambda *args: (partial, 0, 0, None, {})
    obj = transport.chat_json("숫자판정", "s", "u", prompts.NUMERIC_SCHEMA)
    record("truncated_batch_not_marked_incomplete", bool(obj.get("results")) and transport.failed == 0,
           {"response": obj, "failed": transport.failed},
           "Partial recovery must preserve an incomplete status and retry missing candidate IDs.")

    independent = [
        {"line": 10, "text": "공원 면적 100㎡가 누락되었습니다."},
        {"line": 12, "text": "장비 단가 100천원이 누락되었습니다."},
    ]
    actual = review.same_issue(*independent)
    record("unrelated_findings_deduplicated", actual, actual,
           "Deduplicate by entity, unit, source cells, and operation, not a shared number.")

    report = {"scope": "Repository code and synthetic inputs; no live model or COM calls.",
              "controls_passed": ["correct equation accepted", "large equation mismatch found",
                                  "grouped-header table mismatch found"],
              "cases": cases,
              "gap_count": sum(c["gap_reproduced"] for c in cases),
              "case_count": len(cases)}
    output = Path(__file__).with_name("results.json")
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"Controls passed: {len(report['controls_passed'])}")
    for case in cases:
        status = "REPRODUCED" if case["gap_reproduced"] else "NOT REPRODUCED"
        print(f"{status}: {case['case']}")
    print(f"Gaps reproduced: {report['gap_count']}/{len(cases)}")
    print(output)


if __name__ == "__main__":
    main()

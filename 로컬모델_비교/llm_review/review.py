# -*- coding: utf-8 -*-
"""hwp-review-memo 하이브리드 검토기 — 결정론적 처리는 프로그램이, 판단만 로컬 LLM(Ollama·vLLM·SGLang)이 한다.

  [프로그램] HWP/HWPX 분해(표 셀 포함) → 산식·합계·재원표 재계산 → 서식 잔존·반복·연도·재원 표기·신청목록 대조
  [LLM]      ① 문장 검토(오탈자·조사·주술) ② 숫자 후보가 실제 문제인지 판정 ③ 두 곳 표기가 같은 뜻인지 ④ 섹션 사이 모순
  [프로그램] LLM이 짚은 문구를 원문에서 확인 → 유일한 메모 위치 결정 → 스킬의 run_review.py로 메모 삽입·검증

사용:
  python review.py --only 07 13 84                          # 기본: gemma4:31b-nvfp4, 결과는 ..\\..\\오타점검_gemma4-31b-nvfp4
  python review.py --model qwen3.8:27b-nvfp4 --only 07
  python review.py --no-apply --only 07                     # 메모 삽입 없이 memos.json까지만
  python review.py --server http://host:8000 --model Qwen/Qwen3-32B --only 07   # vLLM·SGLang(종류는 자동 감지)
"""
import argparse
import difflib
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SRC = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SKILL = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")), ".claude", "skills", "hwp-review-memo")


def parse_args():
    ap = argparse.ArgumentParser(description="HWP 검토: 결정론적 처리 + 로컬 LLM 판단")
    ap.add_argument("source", nargs="?", default=DEFAULT_SRC, help="문서 폴더 또는 파일(기본: 사업설명서 보완 폴더)")
    ap.add_argument("--only", nargs="*", help="파일명이 이 번호로 시작하는 문서만(예: 07 13)")
    ap.add_argument("--model", default="gemma4:31b-nvfp4")
    ap.add_argument("--server", default="http://192.168.50.91:11434", help="LLM 서버 주소(/v1은 붙여도 되고 빼도 된다)")
    ap.add_argument("--backend", choices=["auto", "ollama", "openai"], default="auto",
                    help="서버 종류: ollama, openai(vLLM·SGLang 등 OpenAI 호환), auto(자동 감지). API 키는 환경변수 LLM_API_KEY")
    ap.add_argument("--out", help="결과 폴더(기본: <문서폴더>\\오타점검_<모델>)")
    ap.add_argument("--run", choices=["resume", "new"], default="resume",
                    help="resume: 가장 최근 결과 폴더에서 저장된 LLM 답을 재사용해 이어서(덮어씀). "
                         "new: 이전 결과를 두고 새 번호 폴더(_2, _3…)에 새로 묻는다")
    ap.add_argument("--work", help="작업 폴더(기본: <문서폴더>\\_review_<모델>)")
    ap.add_argument("--list", help="신청 목록 txt/csv(기본: 문서 폴더의 '*목록*.txt'가 하나면 사용)")
    ap.add_argument("--skill", default=DEFAULT_SKILL, help="hwp-review-memo 스킬 폴더")
    ap.add_argument("--think", nargs="?", const="on", default="off",
                    choices=["off", "on", "minimal", "low", "medium", "high", "xhigh", "max"],
                    help="LLM 생각 단계(effort). 값 없이 --think만 쓰면 on(모델 기본 단계). 높을수록 느리다")
    ap.add_argument("--keep-medium", action="store_true", help="LLM의 '보통' 확신 지적도 메모로 쓴다")
    ap.add_argument("--no-apply", action="store_true", help="memos.json까지만 만들고 한글 메모 삽입은 하지 않는다")
    ap.add_argument("--chunk-lines", type=int, default=60, help="문장 검토 한 번에 보낼 줄 수")
    return ap.parse_args()


# ── 대상 문서·결과 폴더 ──────────────────────────────────────────────────
def doc_files(src, only=None):
    """검토할 문서 목록. 폴더면 안의 HWP/HWPX, only가 있으면 그 번호로 시작하는 것만."""
    files = ([src] if os.path.isfile(src) else
             sorted(f for f in glob.glob(os.path.join(src, "*")) if f.lower().endswith((".hwp", ".hwpx"))))
    if only:
        files = [f for f in files if os.path.basename(f).startswith(tuple(f"{x}_" for x in only))]
    return files


def run_dirs(src, model, think="off", run="resume", out=None, work=None, only=None):
    """(결과 폴더, 작업 폴더, 실행 번호). webui도 이 함수로 경로를 보여 준다.

    같은 문서·모델·생각 단계로 다시 돌리면 번호를 붙인다: 오타점검_<태그>, _2, _3 …
    번호는 문서별로 센다(그 번호 폴더에 이 문서들의 결과가 있으면 '쓴 번호').
    resume은 가장 최근 번호(작업 폴더의 llm_cache.jsonl로 이어서), new는 다음 번호.
    --out/--work를 직접 주면 번호를 붙이지 않는다.
    """
    folder = src if os.path.isdir(src) else os.path.dirname(src)
    tag = tag_of(model, think)
    if out or work:
        return (os.path.abspath(out or os.path.join(folder, f"오타점검_{tag}")),
                os.path.abspath(work or os.path.join(folder, f"_review_{tag}")), None)
    stems = [os.path.splitext(os.path.basename(f))[0] for f in doc_files(src, only)]

    def paths(k):
        suf = "" if k == 1 else f"_{k}"
        return os.path.join(folder, f"오타점검_{tag}{suf}"), os.path.join(folder, f"_review_{tag}{suf}")

    last = 0
    for k in range(1, 1000):
        o, w = paths(k)
        if not (os.path.isdir(o) or os.path.isdir(w)):
            if k > last + 20:   # 번호가 비어 있어도 조금 더 본 뒤 멈춘다
                break
            continue
        if any(os.path.isdir(os.path.join(w, st)) or os.path.exists(os.path.join(o, st + "_검토메모.hwpx"))
               for st in stems):
            last = k
    k = last + 1 if run == "new" else max(last, 1)
    o, w = paths(k)
    return os.path.abspath(o), os.path.abspath(w), k


def run_label(run, k):
    if k is None:
        return "지정 폴더"
    return f"{'새로 실행' if run == 'new' else '이어서 실행'} {k}회차"


# ── 도우미 ────────────────────────────────────────────────────────────────
def ev(kind, **data):
    """웹 화면용 진행 이벤트. 한 줄 '@@EV {json}'으로 표준출력에 낸다(사람이 읽는 로그와 구분됨)."""
    print("@@EV " + json.dumps({"kind": kind, **data}, ensure_ascii=False), flush=True)


def brief(f):
    return {"src": f["src"], "type": f["type"], "text": re.sub(r"^\[검토-[^\]]+\]\s*", "", f["text"])[:160]}


def tag_of(model, think="off"):
    """결과·작업 폴더 이름. 생각을 켜면 단계를 붙여 끈 결과와 섞이지 않게 한다."""
    tag = re.sub(r"[^0-9A-Za-z.]+", "-", model).strip("-")
    return tag if think in ("off", None, False) else f"{tag}_think-{think}"


def md5(path):
    return hashlib.md5(open(path, "rb").read()).hexdigest()


def locate(lines, line, quote, radius=2):
    """LLM이 준 quote가 원문에 정말 있는지 확인한다. 공백 차이는 허용. (줄, 원문 그대로의 quote)"""
    if not quote:
        return None, None
    order = [line] + [line + d for r in range(1, radius + 1) for d in (-r, r)]
    for k in order:
        if 0 <= k < len(lines) and quote in lines[k]:
            return k, quote
    core = re.sub(r"[\s⍽⇥↵]+", "", quote)
    if len(core) < 2:
        return None, None
    # 모델에는 ⍽·⇥·↵를 빈칸으로 바꿔 보여 주므로, 원문과 맞출 때는 그 기호도 빈칸처럼 건너뛴다
    pat = re.compile(r"[\s⍽⇥↵]*".join(map(re.escape, core)))
    for k in order:
        if 0 <= k < len(lines):
            m = pat.search(lines[k])
            if m:
                return k, m.group(0)
    return None, None


def similar(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio() > 0.7


def numbers(text):
    """메모 속 숫자(2자리 이상) 집합 — 같은 문제를 두 판정이 따로 짚었는지 가릴 때 쓴다."""
    return {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if len(n.replace(",", "")) >= 2}


def same_issue(f, g):
    if abs(f["line"] - g["line"]) > 6:
        return False
    a, b = numbers(f["text"]), numbers(g["text"])
    if a and b and len(a & b) >= max(1, min(len(a), len(b)) - 0):
        return True
    return difflib.SequenceMatcher(None, f["text"], g["text"]).ratio() > 0.55


NOUN_END_FP = re.compile(r"서술어|개조식|명사로 끝|명사형")
CUT_ENDING = re.compile(r"(으로|로|고|며|서|는데|지만|여|,)\s*$")


def false_positive(f):
    """LLM의 흔한 오탐: 공문서 개조식(명사 끝맺음)을 '서술어 없음'으로 지적."""
    if f["src"].startswith("LLM") and f["type"] == "문장" and NOUN_END_FP.search(f["text"]):
        return not CUT_ENDING.search(f.get("quote") or "")
    return False


LREF = r"L\d+(?:\s*(?:,|~|-|과|와|및)\s*L\d+)*"


def tidy(s):
    """LLM이 흘린 내부 줄 번호(L12 등)를 지운다. 'L18(1,500㎡)'는 괄호 안 값만 남긴다."""
    s = s or ""
    s = re.sub(r"\s*\(\s*" + LREF + r"\s*\)", "", s)                     # 300백만원(L20, L31) → 300백만원
    s = re.sub(r"\b" + LREF + r"\(([^()]*)\)", r"\1", s)                  # L18(1,500㎡) → 1,500㎡
    s = re.sub(r"\b" + LREF + r"\s*(?:에서는|에서|에는|의|에|과|와|은|는|이|가)?\s*", "", s)   # L20과 L31에서는 → (삭제)
    s = re.sub(r"(?:\s*,)+\s*(?=[,.)]|으로|로\b)", "", s)                  # 지운 자리에 남은 쉼표
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s if not s or s.endswith((".", "요", "다", ")")) else s + "."


# ── 문서 하나 ──────────────────────────────────────────────────────────────
def review_document(src, args, llm_factory, entries, out_dir, work_root, mods):
    hwpx_doc, extract, rules, Anchors, prompts = mods
    stem = os.path.splitext(os.path.basename(src))[0]
    wd = os.path.join(work_root, stem)
    os.makedirs(wd, exist_ok=True)
    t0 = time.time()
    ev("stage", stage="분해")
    hwpx = extract.ensure_hwpx(src, wd)
    try:
        hwpx_doc.check_review_scope(hwpx)
    except ValueError as e:
        return {"file": stem, "status": f"범위 밖: {e}"}
    text = hwpx_doc.dump_with_tables(hwpx)
    with open(os.path.join(wd, "full.txt"), "w", encoding="utf-8-sig") as f:
        f.write(text)
    lines = text.split("\n")
    anchors = Anchors(hwpx_doc.paragraph_texts(hwpx))
    log_path = os.path.join(wd, "llm_log.jsonl")   # 실행마다 이어 쓴다(이어서 하기 대비)
    llm = llm_factory(log_path)
    llm.hook = lambda d: ev("llm", **d)
    ev("stage", stage="규칙")
    m = re.match(r"(\d+)_", os.path.basename(src))
    file_num = int(m.group(1)) if m else None

    findings, numeric, pairs = [], [], []
    skip = set()
    for s, e in rules.blocks(lines):
        pr = rules.precheck_range(lines, s, e)
        if pr:
            skip.update(range(pr[0], pr[1] + 1))
    findings += rules.template_leftovers(lines, skip)
    findings += rules.duplicate_words(lines, skip)
    blks = rules.blocks(lines)
    for s, e in blks:
        rv = rules.review_index(lines, s, e)
        fin = rules.parse_finance(lines, s, e)
        findings += rules.year_mismatch(lines, s, e, fin, rv)
        findings += rules.siguni_check(lines, s, e, fin, rv)
        prs, out = rules.field_pairs(lines, s, e, rv)
        pairs += prs
        findings += out
        findings += rules.list_check(lines, s, e, entries, file_num if len(blks) == 1 else None)
    numeric = rules.numeric_candidates(lines)

    say = (lambda msg: print("    " + msg, flush=True)) if len(blks) > 1 else (lambda msg: None)
    say(f"사업 {len(blks)}개, 숫자 후보 {len(numeric)}건, 항목 대조 {len(pairs)}건, 규칙 지적 {len(findings)}건")
    ev("plan", blocks=[{"i": k, "title": rules.title_of(lines, s, e)[0][:60], "lines": e - s}
                       for k, (s, e) in enumerate(blks, 1)],
       numeric=len(numeric), pairs=len(pairs), rule_findings=len(findings),
       numeric_batches=(len(numeric) + 11) // 12, pair_batches=(len(pairs) + 14) // 15)
    ev("findings", items=[brief(f) for f in findings if not f.get("drop")])

    # ② 숫자 후보 판정 — 12건씩 묶어 묻는다(LLM이 실패하면 후보를 확정하지 않는다)
    nb = (len(numeric) + 11) // 12
    ev("stage", stage="숫자판정", done=0, total=nb)
    for b0 in range(0, len(numeric), 12):
        mark = len(findings)
        batch = numeric[b0:b0 + 12]
        items = []
        for k, c in enumerate(batch, 1):
            lo, hi = max(0, c["line"] - 3), min(len(lines), c["line"] + 2)
            items.append({"id": k, "fact": c["fact"], "context": [(i, lines[i]) for i in range(lo, hi)]})
        try:
            res = llm.chat_json("숫자판정", prompts.SYSTEM, prompts.numeric_verify(items), prompts.NUMERIC_SCHEMA)
            byid = {r.get("id"): r for r in res.get("results", [])}
        except Exception as ex:
            byid = {}
            findings.append({"src": "오류", "type": "-", "line": 0, "quote": None, "text": f"숫자판정 실패: {ex}", "drop": True})
        for k, c in enumerate(batch, 1):
            r = byid.get(k)
            if r and r.get("is_issue") and r.get("memo"):
                findings.append({"src": "LLM:숫자판정", "type": "수치", "line": c["line"], "quote": c["quote"],
                                 "text": "[검토-수치] " + tidy(r["memo"]), "fact": c["fact"], "title": c.get("title")})
        ev("stage", stage="숫자판정", done=b0 // 12 + 1, total=nb)
        ev("findings", items=[brief(f) for f in findings[mark:] if not f.get("drop")])

    # ③ 같은 뜻 판정 — 15건씩
    npb = (len(pairs) + 14) // 15
    ev("stage", stage="항목대조", done=0, total=npb)
    for b0 in range(0, len(pairs), 15):
        mark = len(findings)
        batch = pairs[b0:b0 + 15]
        for k, p in enumerate(batch, 1):
            p["id"] = k
        try:
            res = llm.chat_json("항목대조", prompts.SYSTEM, prompts.same_meaning(batch), prompts.SAME_SCHEMA)
            byid = {r.get("id"): r for r in res.get("results", [])}
        except Exception:
            byid = {}
        for p in batch:
            r = byid.get(p["id"])
            if r and r.get("same_meaning") is False and r.get("memo"):
                findings.append({"src": "LLM:항목대조", "type": "일관성", "line": p["line"], "quote": p["b"][:40],
                                 "text": "[검토-일관성] " + tidy(r["memo"])})
        ev("stage", stage="항목대조", done=b0 // 15 + 1, total=npb)
        ev("findings", items=[brief(f) for f in findings[mark:] if not f.get("drop")])
    say(f"숫자·항목 판정 끝 (LLM {llm.calls}회, 저장된 답 {llm.cached}회, {time.time() - t0:.0f}초)")

    def llm_findings(task, user_prompt, valid_lines):
        try:
            res = llm.chat_json(task, prompts.SYSTEM, user_prompt, prompts.FINDINGS_SCHEMA)
        except Exception:
            return
        for f in res.get("findings", [])[:10]:
            conf = f.get("confidence")
            if conf != "높음" and not args.keep_medium:
                continue
            k, q = locate(lines, int(f.get("line", 0)) - 1, f.get("quote", ""))
            if k is None or k not in valid_lines:
                findings.append({"src": f"LLM:{task}", "type": f.get("type"), "line": 0, "quote": f.get("quote"),
                                 "text": f.get("problem", ""), "drop": True, "why": "원문에 없는 인용"})
                continue
            typ = f.get("type") if f.get("type") in ("문장", "일관성", "오류", "불일치", "수치", "구성") else "문장"
            findings.append({"src": f"LLM:{task}", "type": typ, "line": k, "quote": q,
                             "text": f"[검토-{typ}] {tidy(f.get('problem'))} {tidy(f.get('suggestion'))}".strip()})

    # ① 문장 검토 — 블록마다 나눠서
    tb = time.time()
    ev("stage", stage="사업별검토", done=0, total=len(blks))
    for bi, (s, e) in enumerate(blks, 1):
        mark = len(findings)
        ev("block", i=bi, state="run")
        if bi > 1:
            per = (time.time() - tb) / (bi - 1)
            say(f"[{bi}/{len(blks)}] {rules.title_of(lines, s, e)[0][:28]}  "
                f"(지적 {len(findings)}건, 남은 예상 {per * (len(blks) - bi + 1) / 60:.0f}분)")
        rows = [(i, lines[i]) for i in range(s, e)
                if i not in skip and lines[i].strip() and not lines[i].strip().startswith(("┌표", "└"))]
        step = max(10, args.chunk_lines)
        chunks = [rows[a:a + step] for a in range(0, len(rows), step - 2)]
        chunks = [c for j, c in enumerate(chunks) if not j or len(c) >= 3]   # 끝에 남은 1~2줄은 앞 묶음과 겹친다

        # ④ 섹션 사이 모순 — 핵심 줄만
        key = re.compile(r"사업기간|총\s*사업비|신\s*청\s*액|사업량|사\s*업\s*명|위\s*치|추진상황|사전절차|착공|완공|준공|"
                         r"종합진도|건의사항|미확보|확보|합\s*계|소계|\d{4}년|%|㎡|개소|세대|명\b|면적|연면적")
        core = [(i, lines[i]) for i in range(s, e)
                if i not in skip and lines[i].strip() and not lines[i].strip().startswith(("┌표", "└"))
                and (key.search(lines[i]) or lines[i].lstrip().startswith(("│ 계", "│ ↑ | 특별", "│ ↑ | 시 군")))]
        parts = len(chunks) + (1 if core else 0)
        for k, part in enumerate(chunks, 1):
            llm_findings("문장검토", prompts.text_review(part), {i for i, _ in part})
            ev("stage", stage="사업별검토", done=bi - 1, total=len(blks), part=k, parts=parts)
        if core:
            llm_findings("앞뒤모순", prompts.consistency(core[:160]), {i for i, _ in core})
        new = [f for f in findings[mark:] if not f.get("drop")]
        ev("block", i=bi, state="done", findings=len(new))
        ev("findings", items=[brief(f) for f in new])
        ev("stage", stage="사업별검토", done=bi, total=len(blks))

    ev("stage", stage="정리")
    # 메모 위치 결정 + 합치기 (규칙 지적을 먼저, 같은 문제를 다른 판정이 또 짚었으면 하나만)
    memos, dropped, kept = {}, [], []
    findings.sort(key=lambda f: (not f["src"].startswith("규칙"), f["src"] != "LLM:숫자판정"))
    for f in findings:
        if f.get("drop"):
            dropped.append(f)
            continue
        if false_positive(f):
            dropped.append({**f, "why": "개조식 문장(오탐)"})
            continue
        dup = next((g for g in kept if same_issue(f, g)), None)
        if dup:
            dropped.append({**f, "why": f"중복({dup['src']})"})
            continue
        kept.append(f)
        a, at = (anchors.build(f["quote"], hint=lines[f["line"]]), f["line"]) if f.get("quote") else (None, None)
        if not a and f.get("title"):
            a, at = anchors.near_title(lines, f["line"], f["title"])
        if not a:
            a, at = anchors.near_line(lines, f["line"])
            if a and at != f["line"] and f.get("quote"):
                # 같은 문구가 여러 번 있어 윗줄에 붙인 경우: 어느 부분 이야기인지 밝힌다
                f = {**f, "text": re.sub(r"^(\[검토-[^\]]+\]) ", rf"\1 (아래 '{f['quote'][:24]}' 부분) ", f["text"])}
        if not a:
            dropped.append({**f, "why": "유일한 메모 위치를 못 찾음"})
            continue
        ent = memos.setdefault(a, {"anchor": a, "types": [], "texts": [], "srcs": []})
        if any(similar(f["text"], t) for t in ent["texts"]):
            continue
        ent["types"].append(f["type"])
        ent["texts"].append(f["text"])
        ent["srcs"].append(f["src"])
    memo_list = [{"anchor": v["anchor"], "type": v["types"][0], "text": " / ".join(v["texts"]),
                  "source": ", ".join(v["srcs"])} for v in memos.values()]
    with open(os.path.join(wd, "memos.json"), "w", encoding="utf-8") as f:
        json.dump(memo_list, f, ensure_ascii=False, indent=1)
    with open(os.path.join(wd, "findings.json"), "w", encoding="utf-8") as f:
        json.dump({"used": findings, "dropped": dropped}, f, ensure_ascii=False, indent=1)
    ev("memos", file=stem, count=len(memo_list), dropped=len(dropped),
       items=[{"anchor": v["anchor"][:50], "type": v["type"], "source": v["source"], "text": v["text"][:300]}
              for v in memo_list[:400]])
    if memo_list and not args.no_apply:
        ev("stage", stage="메모삽입")

    summary = {"file": stem, "memos": len(memo_list), "dropped": len(dropped),
               "rule": sum(1 for v in memo_list if v["source"].startswith("규칙")),
               "llm_calls": llm.calls, "llm_failed": llm.failed, "llm_sec": round(llm.seconds),
               "sec": round(time.time() - t0)}
    summary.update(apply(src, wd, out_dir, args) if memo_list and not args.no_apply
                   else {"status": "메모 없음(메모본 미생성)" if not memo_list else "삽입 생략(--no-apply)"})
    if llm.failed:   # 판단 실패는 건너뛰고 진행하므로, 그 문서는 일부만 검토된 것이다
        summary["status"] += f" · LLM 판단 실패 {llm.failed}회(그 부분은 검토 안 됨, llm_log.jsonl 확인)"
    return summary


def apply(src, wd, out_dir, args):
    cmd = [sys.executable, os.path.join(args.skill, "scripts", "run_review.py"), src, os.path.join(wd, "memos.json"),
           "--apply", "-o", out_dir, "--workdir", os.path.join(wd, "_insert")]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    line = next((l.strip() for l in p.stdout.splitlines() if "앵커유일" in l), "")
    with open(os.path.join(wd, "apply_log.txt"), "w", encoding="utf-8") as f:
        f.write(p.stdout + p.stderr)
    return {"status": "완료" if p.returncode == 0 else f"삽입 확인 필요(rc={p.returncode})", "insert": line}


def main():
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, os.path.join(args.skill, "scripts"))
    sys.path.insert(0, HERE)
    import hwpx_doc                     # noqa: E402  (스킬)
    import extract                      # noqa: E402  (스킬)
    import rules                        # noqa: E402
    import prompts                      # noqa: E402
    from anchors import Anchors         # noqa: E402
    import llm as llm_mod               # noqa: E402

    src = os.path.abspath(args.source)
    folder = src if os.path.isdir(src) else os.path.dirname(src)
    files = doc_files(src, args.only)
    if args.backend == "auto":
        try:
            args.backend = llm_mod.detect(args.server)
        except llm_mod.LLMError as ex:
            raise SystemExit(f"LLM 서버 오류: {ex}")
    try:   # 판단 실패는 건너뛰며 진행하므로, 설정이 틀렸으면 폴더를 만들기 전에 멈춘다
        llm_mod.LLM(args.server, args.model, think=args.think, backend=args.backend).probe()
    except llm_mod.LLMError as ex:
        raise SystemExit(f"LLM 설정 오류(모델 {args.model}, 생각 {args.think}): {ex}")
    out_dir, work_root, run_no = run_dirs(src, args.model, args.think, args.run, args.out, args.work, args.only)
    if os.path.normcase(os.path.basename(out_dir)) == os.path.normcase("오타점검"):
        raise SystemExit("기준 결과 폴더(오타점검)에는 쓰지 않습니다. --out을 다른 이름으로 지정하세요.")
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_root, exist_ok=True)

    list_path = args.list
    if not list_path:
        found = glob.glob(os.path.join(folder, "*목록*.txt"))
        list_path = found[0] if len(found) == 1 else None
    entries = rules.load_list(list_path) if list_path else []

    print(f"모델 {args.model} @ {args.server} ({args.backend}) | 생각 {args.think} | {run_label(args.run, run_no)} | 문서 {len(files)}개 | 결과 {out_dir}")
    if list_path:
        print(f"신청 목록 대조: {os.path.basename(list_path)} ({len(entries)}건)")
    mods = (hwpx_doc, extract, rules, Anchors, prompts)
    cache = os.path.join(work_root, "llm_cache.jsonl")
    factory = lambda log: llm_mod.LLM(args.server, args.model, think=args.think, log_path=log,  # noqa: E731
                                      cache_path=cache, backend=args.backend)
    run_log = os.path.join(work_root, "run_log.jsonl")
    seen = {}
    ev("run", files=[os.path.basename(f) for f in files], model=args.model, server=args.server, backend=args.backend, think=args.think,
       run=args.run, run_no=run_no,
       out=out_dir, work=work_root, list=list_path)
    for i, f in enumerate(files, 1):
        h = md5(f)
        name = os.path.basename(f)
        ev("file", i=i, n=len(files), name=name)
        if h in seen:   # 같은 내용의 파일은 다시 검토하지 않고 같은 메모를 넣는다
            wd = os.path.join(work_root, os.path.splitext(name)[0])
            os.makedirs(wd, exist_ok=True)
            with open(os.path.join(seen[h], "memos.json"), encoding="utf-8") as a, \
                    open(os.path.join(wd, "memos.json"), "w", encoding="utf-8") as b:
                b.write(a.read())
            res = {"file": name, "status": f"같은 파일({os.path.basename(seen[h])[:10]}…) 메모 재사용"}
            if not args.no_apply:
                res.update(apply(f, wd, out_dir, args))
        else:
            try:
                res = review_document(f, args, factory, entries, out_dir, work_root, mods)
                seen[h] = os.path.join(work_root, os.path.splitext(name)[0])
            except Exception as ex:
                res = {"file": name, "status": f"오류: {type(ex).__name__}: {ex}"}
        with open(run_log, "a", encoding="utf-8") as lg:
            lg.write(json.dumps(res, ensure_ascii=False) + "\n")
        ev("file_done", i=i, **res)
        print(f"[{i}/{len(files)}] {res.get('file', name)[:40]}  메모 {res.get('memos', '-')}"
              f" (규칙 {res.get('rule', '-')}) | LLM {res.get('llm_calls', '-')}회 {res.get('llm_sec', '-')}초"
              f" | {res.get('status')} {res.get('insert', '')}", flush=True)
    ev("end")
    return 0


if __name__ == "__main__":
    sys.exit(main())

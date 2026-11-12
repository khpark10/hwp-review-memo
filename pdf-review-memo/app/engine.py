from concurrent.futures import ThreadPoolExecutor
import copy
import re

from .config import ReviewOptions
from .legacy import prompts, rules
from .llm import DEADLINE_MESSAGE, LLMError
from .models import Finding, ReviewDocument
from .numeric import candidates
from .numeric_context import review_context
from .typos import common_typos

NUMERIC_SCHEMA = {'type': 'object', 'required': ['results'], 'properties': {'results': {'type': 'array', 'items': {
    'type': 'object', 'required': ['id', 'is_issue', 'reason'], 'properties': {
        'id': {'type': 'integer'}, 'is_issue': {'type': 'boolean'}, 'reason': {'type': 'string', 'maxLength': 500}}, 'additionalProperties': False}}}, 'additionalProperties': False}
LETTERS = re.compile(r'[가-힣A-Za-z]')


def locate(lines, line, quote):
    if not quote or len(quote.strip()) < 2: return None
    core = re.sub(r'[\s⍽⇥↵]+', '', quote)
    pattern = re.compile(r'[\s⍽⇥↵]*'.join(map(re.escape, core)))
    for index in [line, line-1, line+1, line-2, line+2]:
        if 0 <= index < len(lines):
            match = pattern.search(lines[index])
            if match: return index, match[0]
    return None


def parallel(items, call, workers):
    """Run call(item) for each item with up to `workers` requests in flight.

    Results are yielded in submission order, so findings are added in the same order (and get the
    same IDs) as a sequential run. Each request is unchanged; only the waiting overlaps.
    LLMError is yielded as the result instead of being raised.
    """
    if workers <= 1 or len(items) <= 1:
        for item in items:
            try: yield item, call(item)
            except LLMError as exc: yield item, exc
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [(item, pool.submit(call, item)) for item in items]
        for item, future in futures:
            try: yield item, future.result()
            except LLMError as exc: yield item, exc


def review(document: ReviewDocument, llm, options: ReviewOptions, progress=lambda *args: None, max_findings=0,
           on_finding=None, concurrency=1):
    """Review a document.

    mode 'full': numeric context is judged by the LLM (slow on documents with many tables).
    mode 'fast': numbers are checked by the program only; typos and contradictions come first and the
    caller sets llm.deadline so the review stops sending requests at the time limit.
    """
    fast = options.mode == 'fast'
    lines = document.lines
    findings, dropped, warnings, decisions = [], [], [], []
    finding_keys = set()
    coverage = {'mode': options.mode, 'text_batches': 0, 'text_completed': 0, 'numeric_candidates': 0, 'numeric_decided': 0,
                'pair_batches': 0, 'pair_completed': 0, 'consistency_batches': 0, 'consistency_completed': 0}

    def add(kind, line, quote, comment, source, evidence='', confidence='높음',verification='model_review',cell_ids=None,relation_id='',context_judgment=''):
        if not comment.strip(): return
        key = (kind, line, quote, comment)
        if key in finding_keys: return
        if max_findings > 0 and len(findings) >= max_findings:
            if '검토 의견 수 제한에 도달했습니다. 나머지 지적은 검토 미완료입니다.' not in warnings:
                warnings.append('검토 의견 수 제한에 도달했습니다. 나머지 지적은 검토 미완료입니다.')
            return
        finding = Finding(f'M{len(findings)+1:04}', kind, line, quote, comment, source, confidence, evidence,
                          verification=verification,cell_ids=cell_ids or [],relation_id=relation_id,context_judgment=context_judgment)
        findings.append(finding)
        finding_keys.add(key)
        # 화면에서 기다리지 않도록 의견이 생길 때마다 바로 알린다.
        if on_finding: on_finding(finding)

    # ── 규칙 검사 (LLM 없음) ──────────────────────────────────────────────
    skip, pairs = set(), []
    for start, end in rules.blocks(lines):
        pre = rules.precheck_range(lines, start, end)
        if pre: skip.update(range(pre[0], pre[1]+1))
    for f in rules.template_leftovers(lines, skip)+rules.duplicate_words(lines, skip)+common_typos(lines, skip):
        quote = f.get('quote') or lines[f['line']].strip().lstrip('│ ')
        add(f['type'], f['line'], quote, f['text'], f['src'])
    for start, end in rules.blocks(lines):
        rv, finance = rules.review_index(lines, start, end), rules.parse_finance(lines, start, end)
        prs, out = rules.field_pairs(lines, start, end, rv)
        pairs.extend(prs)
        out += rules.year_mismatch(lines, start, end, finance, rv)+rules.siguni_check(lines, start, end, finance, rv)
        for f in out:
            add(f['type'], f['line'], f.get('quote') or lines[f['line']].strip(), f['text'], f['src'])

    # ── 수치: 프로그램 검산, 정밀 검토에서만 LLM 문맥 판정 ─────────────────────
    numeric, numeric_warnings, relations = candidates(document)
    numeric_warnings=[w for w in numeric_warnings if '표별 검사 이력' not in w]
    remaining_partial=document.numeric_audit.get('summary',{}).get('tables_partial',0)
    if fast:
        context_decisions,context_warnings=[],[]
        coverage['numeric_context_skipped']=True
        if remaining_partial:
            numeric_warnings.append(f'빠른 검토: {remaining_partial}개 표의 수치 관계는 LLM 문맥 판정을 생략해 확정하지 못했습니다. '
                                    '프로그램이 계산으로 확인한 차이만 의견으로 달았습니다. 필요하면 정밀 검토로 다시 실행하세요.')
    else:
        numeric,context_decisions,context_warnings=review_context(document,numeric,llm,progress)
        remaining_partial=document.numeric_audit.get('summary',{}).get('tables_partial',0)
        if remaining_partial: numeric_warnings.append(f'{remaining_partial}개 표의 수치 관계를 LLM 문맥 판정으로도 확정하지 못했습니다. 확인이 필요합니다.')
    warnings.extend(numeric_warnings)
    warnings.extend(context_warnings)
    coverage['numeric_context_requests']=len(context_decisions)
    coverage['numeric_context_completed']=sum(d['status']=='reviewed' for d in context_decisions)
    coverage['numeric_context_pending_author']=sum(d.get('decision',{}).get('decision')=='needs_author' for d in context_decisions)
    coverage['table_relations_checked'] = document.numeric_audit.get('summary',{}).get('relations',relations)
    coverage['table_audit']=document.numeric_audit.get('summary',{})
    coverage['numeric_candidates'] = len(numeric)
    coverage['numeric_program_verified']=0
    pending=[]
    for candidate in numeric:
        if candidate.get('decision_required',True):
            pending.append(candidate)
            continue
        verification=candidate.get('verification','program_verified')
        verified=verification.startswith('program_verified')
        source='LLM 관계 해석 + 프로그램 검산' if verification=='program_verified_after_llm' else ('프로그램 검산 + LLM 문맥 확인' if candidate.get('context_judgment') else '프로그램 검산')
        add('수치',candidate['line'],candidate['quote'],candidate['fact'],
            source if verified else '수치 문맥 · 확인 필요',candidate['fact'],
            confidence='높음' if verified else '확인 필요',verification=verification,
            cell_ids=candidate.get('cell_ids',[]),relation_id=candidate.get('relation_id',''),
            context_judgment=candidate.get('context_judgment',{}).get('explanation',''))
        decisions.append({**candidate,'status':verification,'decision':{'is_issue':True,'reason':'문맥 판정 후 남은 계산 차이 또는 확인이 필요한 범위를 보존합니다.'}})
        coverage['numeric_decided']+=1
        coverage['numeric_program_verified']+=verified
    progress('reviewing', '수치 후보 판정', 35)

    # ── LLM 단계: 독립된 요청은 동시에 보내고, 결과는 원래 순서대로 반영한다 ──────
    def numeric_meaning():
        batches=[pending[o:o+12] for o in range(0,len(pending),12)]
        if batches: progress('reviewing', f'수치 판정 1/{len(batches)}', 34)
        def ask(batch):
            payload = [{'id': c['id'], 'fact': c['fact'],
                        'context': lines[max(0,c['line']-5):min(len(lines),c['line']+8)]} for c in batch]
            user = ('프로그램이 계산한 다음 후보의 의미를 판단하세요. 숫자를 새로 계산하지 마세요. '
                    '단위·연도·반올림·상하위 항목 범위를 확인하고 각 id에 is_issue와 reason을 하나씩 답하세요. '
                    '근거가 불명확하면 is_issue=false로 하고 부족한 정보를 reason에 적으세요.\n'+str(payload))
            return llm.ask('숫자판정', user, NUMERIC_SCHEMA, [c['id'] for c in batch])
        for batch, response in parallel(batches, ask, concurrency):
            if isinstance(response, LLMError):
                warnings.append(str(response))
                decisions.extend({**c, 'status': 'unreviewed'} for c in batch)
                continue
            by_id = {r['id']: r for r in response['results']}
            for c in batch:
                decision = by_id[c['id']]
                decisions.append({**c, 'decision': decision, 'status': 'decided'})
                coverage['numeric_decided'] += 1
                if decision['is_issue']:
                    # Only the program-produced arithmetic fact is used as the numeric memo.
                    add('수치', c['line'], c['quote'], c['fact']+' 원문의 수치와 기준을 확인해 주세요.',
                        '프로그램 검산 + LLM 의미 판정', c['fact'])

    def apply_findings(task, value, valid):
        for f in value['findings']:
            if f['confidence'] != '높음' and not options.keep_medium:
                dropped.append({**f, 'why': '확신 기준 미달'})
                continue
            match = locate(lines, f['line']-1, f['quote'])
            if not match or match[0] not in valid:
                dropped.append({**f, 'why': '원문 인용 또는 검토 범위를 확인할 수 없음'})
                continue
            if re.search(r'서술어|개조식|명사로 끝', f['problem']) and not re.search(r'(으로|로|고|며|서|는데|지만|,)\s*$', f['quote']):
                dropped.append({**f, 'why': '개조식 문장 오탐'})
                continue
            if any(g.line == match[0] and g.source.startswith('규칙:') and (match[1] in g.quote or g.quote in match[1])
                   for g in findings):
                dropped.append({**f, 'why': '규칙 검사 의견과 중복'})
                continue
            comment = (f['problem']+' '+f['suggestion']).strip()
            # A free-form pass may compare source numbers but may not introduce a new arithmetic result.
            available = set(re.findall(r'\d+(?:[,.]\d+)*', ' '.join(lines[max(0,match[0]-3):match[0]+4])))
            introduced = set(re.findall(r'\d+(?:[,.]\d+)*', comment))-available
            if introduced and re.search(r'계산|곱하|나누|더하면|합계는|계산값', comment):
                dropped.append({**f, 'why': '프로그램 근거가 없는 새 계산 주장'})
                warnings.append('프로그램 검산 근거가 없는 모델의 계산 의견을 제외했습니다.')
                continue
            add(f['type'], match[0], match[1], comment, 'LLM:'+task, confidence=f['confidence'])

    def model_pass(task, parts, prompt, label, percent, span, completed):
        """Send one findings request per part; returns the number of parts answered."""
        done = 0
        if parts: progress('reviewing', f'{label} 1/{len(parts)}', percent)
        ask = lambda part: llm.ask(task, prompt(part), prompts.FINDINGS_SCHEMA)
        for i, (part, value) in enumerate(parallel(parts, ask, concurrency)):
            if isinstance(value, LLMError):
                warnings.append(str(value))
            else:
                apply_findings(task, value, {n for n,_ in part})
                done += 1
            if i+1 < len(parts):
                progress('reviewing', f'{label} {i+2}/{len(parts)}', percent+int(span*((i+1)/len(parts))))
        coverage[completed] += done

    def field_pairs():
        batches = []
        for offset in range(0, len(pairs), 15):
            batch = copy.deepcopy(pairs[offset:offset+15])
            for i, pair in enumerate(batch): pair['id'] = i+1
            batches.append(batch)
        coverage['pair_batches'] = len(batches)
        ask = lambda batch: llm.ask('항목대조', prompts.same_meaning(batch), prompts.SAME_SCHEMA, [p['id'] for p in batch])
        for batch, value in parallel(batches, ask, concurrency):
            if isinstance(value, LLMError):
                warnings.append(str(value))
                continue
            coverage['pair_completed'] += 1
            for item, decision in zip(batch, sorted(value['results'], key=lambda x:x['id'])):
                if not decision['same_meaning']:
                    add('일관성', item['line'], item['b'],
                        f"같은 항목 '{item['field']}'이 사업개요에는 '{item['a']}', 검토의견서에는 '{item['b']}'으로 적혀 있습니다. 같은 내용을 뜻하는지 확인해 주세요.", 'LLM:항목대조')

    chunks = []
    for start, end in rules.blocks(lines):
        rows = [(i,lines[i]) for i in range(start,end) if i not in skip and lines[i].strip() and not lines[i].strip().startswith(('┌','└'))
                # 빠른 검토: 숫자·괘선뿐인 표 줄에는 맞춤법을 볼 글자가 없다.
                and (not fast or len(LETTERS.findall(lines[i])) >= 2)]
        chunks.extend(rows[o:o+options.chunk_lines] for o in range(0,len(rows),options.chunk_lines-2))
    coverage['text_batches'] = len(chunks)
    core = [(i,l) for i,l in enumerate(lines) if i not in skip and re.search(r'사업|기간|연도|예정|완료|준공|합계|총|%|명|회|㎡', l)]
    parts = [core[max(0,o-5):o+140] for o in range(0,len(core),140)]
    coverage['consistency_batches'] = len(parts)

    text_pass = lambda: model_pass('문장검토', chunks, prompts.text_review, '문장 검토', 42, 28, 'text_completed')
    consistency_pass = lambda: model_pass('앞뒤모순', parts, prompts.consistency, '앞뒤 모순 검토', 70, 8, 'consistency_completed')
    # 빠른 검토는 시간 제한 안에 사용자가 가장 원하는 오탈자·모순부터 본다.
    order = [text_pass, consistency_pass, field_pairs, numeric_meaning] if fast else [numeric_meaning, field_pairs, text_pass, consistency_pass]
    for stage in order: stage()

    if not chunks:
        warnings.append('검토할 본문 텍스트가 없어 문장 검토를 완료하지 못했습니다.')
    coverage['deadline_reached'] = DEADLINE_MESSAGE in warnings
    return findings, {'warnings': list(dict.fromkeys(warnings)), 'coverage': coverage,'numeric_audit':document.numeric_audit,
                      'numeric_context':context_decisions,
                      'numeric_decisions': decisions, 'dropped': dropped,
                      'llm': {'calls': llm.calls, 'cached': llm.cached, 'failed': llm.failed}}

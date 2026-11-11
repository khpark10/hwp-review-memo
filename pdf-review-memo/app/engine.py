import copy
import re

from .config import ReviewOptions
from .legacy import prompts, rules
from .llm import LLMError
from .models import Finding, ReviewDocument
from .numeric import candidates
from .numeric_context import review_context

NUMERIC_SCHEMA = {'type': 'object', 'required': ['results'], 'properties': {'results': {'type': 'array', 'items': {
    'type': 'object', 'required': ['id', 'is_issue', 'reason'], 'properties': {
        'id': {'type': 'integer'}, 'is_issue': {'type': 'boolean'}, 'reason': {'type': 'string', 'maxLength': 500}}, 'additionalProperties': False}}}, 'additionalProperties': False}


def locate(lines, line, quote):
    if not quote or len(quote.strip()) < 2: return None
    core = re.sub(r'[\s⍽⇥↵]+', '', quote)
    pattern = re.compile(r'[\s⍽⇥↵]*'.join(map(re.escape, core)))
    for index in [line, line-1, line+1, line-2, line+2]:
        if 0 <= index < len(lines):
            match = pattern.search(lines[index])
            if match: return index, match[0]
    return None


def review(document: ReviewDocument, llm, options: ReviewOptions, progress=lambda *args: None, max_findings=1000,
           on_finding=None):
    lines = document.lines
    findings, dropped, warnings, decisions = [], [], [], []
    coverage = {'text_batches': 0, 'text_completed': 0, 'numeric_candidates': 0, 'numeric_decided': 0,
                'pair_batches': 0, 'pair_completed': 0, 'consistency_batches': 0, 'consistency_completed': 0}

    def add(kind, line, quote, comment, source, evidence='', confidence='높음',verification='model_review',cell_ids=None,relation_id='',context_judgment=''):
        if not comment.strip(): return
        if any(f.kind == kind and f.line == line and f.quote == quote and f.comment == comment for f in findings): return
        if len(findings) >= max_findings:
            if '검토 의견 수 제한에 도달했습니다. 나머지 지적은 검토 미완료입니다.' not in warnings:
                warnings.append('검토 의견 수 제한에 도달했습니다. 나머지 지적은 검토 미완료입니다.')
            return
        finding = Finding(f'M{len(findings)+1:04}', kind, line, quote, comment, source, confidence, evidence,
                          verification=verification,cell_ids=cell_ids or [],relation_id=relation_id,context_judgment=context_judgment)
        findings.append(finding)
        # 화면에서 기다리지 않도록 의견이 생길 때마다 바로 알린다.
        if on_finding: on_finding(finding)

    skip, pairs = set(), []
    for start, end in rules.blocks(lines):
        pre = rules.precheck_range(lines, start, end)
        if pre: skip.update(range(pre[0], pre[1]+1))
    for f in rules.template_leftovers(lines, skip)+rules.duplicate_words(lines, skip):
        quote = f.get('quote') or lines[f['line']].strip().lstrip('│ ')
        add(f['type'], f['line'], quote, f['text'], f['src'])
    for start, end in rules.blocks(lines):
        rv, finance = rules.review_index(lines, start, end), rules.parse_finance(lines, start, end)
        prs, out = rules.field_pairs(lines, start, end, rv)
        pairs.extend(prs)
        out += rules.year_mismatch(lines, start, end, finance, rv)+rules.siguni_check(lines, start, end, finance, rv)
        for f in out:
            add(f['type'], f['line'], f.get('quote') or lines[f['line']].strip(), f['text'], f['src'])
    numeric, numeric_warnings, relations = candidates(document)
    numeric,context_decisions,context_warnings=review_context(document,numeric,llm,progress)
    remaining_partial=document.numeric_audit.get('summary',{}).get('tables_partial',0)
    numeric_warnings=[w for w in numeric_warnings if '표별 검사 이력' not in w]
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
    if pending: progress('reviewing', f'수치 판정 {1}/{len(pending)}', 34)
    for offset in range(0, len(pending), 12):
        batch = pending[offset:offset+12]
        payload = [{'id': c['id'], 'fact': c['fact'],
                    'context': lines[max(0,c['line']-5):min(len(lines),c['line']+8)]} for c in batch]
        user = ('프로그램이 계산한 다음 후보의 의미를 판단하세요. 숫자를 새로 계산하지 마세요. '
                '단위·연도·반올림·상하위 항목 범위를 확인하고 각 id에 is_issue와 reason을 하나씩 답하세요. '
                '근거가 불명확하면 is_issue=false로 하고 부족한 정보를 reason에 적으세요.\n'+str(payload))
        try:
            response = llm.ask('숫자판정', user, NUMERIC_SCHEMA, [c['id'] for c in batch])
            by_id = {r['id']: r for r in response['results']}
            for c in batch:
                decision = by_id[c['id']]
                decisions.append({**c, 'decision': decision, 'status': 'decided'})
                coverage['numeric_decided'] += 1
                if decision['is_issue']:
                    # Only the program-produced arithmetic fact is used as the numeric memo.
                    add('수치', c['line'], c['quote'], c['fact']+' 원문의 수치와 기준을 확인해 주세요.',
                        '프로그램 검산 + LLM 의미 판정', c['fact'])
        except LLMError as exc:
            warnings.append(str(exc))
            decisions.extend({**c, 'status': 'unreviewed'} for c in batch)

    def model_findings(task, user, valid):
        try:
            value = llm.ask(task, user, prompts.FINDINGS_SCHEMA)
        except LLMError as exc:
            warnings.append(str(exc))
            return False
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
            comment = (f['problem']+' '+f['suggestion']).strip()
            # A free-form pass may compare source numbers but may not introduce a new arithmetic result.
            available = set(re.findall(r'\d+(?:[,.]\d+)*', ' '.join(lines[max(0,match[0]-3):match[0]+4])))
            introduced = set(re.findall(r'\d+(?:[,.]\d+)*', comment))-available
            if introduced and re.search(r'계산|곱하|나누|더하면|합계는|계산값', comment):
                dropped.append({**f, 'why': '프로그램 근거가 없는 새 계산 주장'})
                warnings.append('프로그램 검산 근거가 없는 모델의 계산 의견을 제외했습니다.')
                continue
            add(f['type'], match[0], match[1], comment, 'LLM:'+task, confidence=f['confidence'])
        return True

    for offset in range(0, len(pairs), 15):
        batch = copy.deepcopy(pairs[offset:offset+15])
        for i, pair in enumerate(batch): pair['id'] = i+1
        coverage['pair_batches'] += 1
        try:
            value = llm.ask('항목대조', prompts.same_meaning(batch), prompts.SAME_SCHEMA, [p['id'] for p in batch])
            coverage['pair_completed'] += 1
            for item, decision in zip(batch, sorted(value['results'], key=lambda x:x['id'])):
                if not decision['same_meaning']:
                    add('일관성', item['line'], item['b'],
                        f"같은 항목 '{item['field']}'이 사업개요에는 '{item['a']}', 검토의견서에는 '{item['b']}'으로 적혀 있습니다. 같은 내용을 뜻하는지 확인해 주세요.", 'LLM:항목대조')
        except LLMError as exc: warnings.append(str(exc))

    chunks = []
    for start, end in rules.blocks(lines):
        rows = [(i,lines[i]) for i in range(start,end) if i not in skip and lines[i].strip() and not lines[i].strip().startswith(('┌','└'))]
        chunks.extend(rows[o:o+options.chunk_lines] for o in range(0,len(rows),options.chunk_lines-2))
    coverage['text_batches'] = len(chunks)
    for i, chunk in enumerate(chunks):
        progress('reviewing', f'문장 검토 {i+1}/{len(chunks)}', 42+int(28*(i/max(len(chunks),1))))
        coverage['text_completed'] += model_findings('문장검토', prompts.text_review(chunk), {n for n,_ in chunk})
    core = [(i,l) for i,l in enumerate(lines) if i not in skip and re.search(r'사업|기간|연도|예정|완료|준공|합계|총|%|명|회|㎡', l)]
    for offset, part in enumerate([core[max(0,o-5):o+140] for o in range(0,len(core),140)]):
        coverage['consistency_batches'] += 1
        progress('reviewing', f'앞뒤 모순 검토 {offset+1}/{(len(core)+139)//140}',
                 70+int(8*((offset+1)/max(1,(len(core)+139)//140))))
        coverage['consistency_completed'] += model_findings('앞뒤모순',prompts.consistency(part),{n for n,_ in part})
    if not chunks:
        warnings.append('검토할 본문 텍스트가 없어 문장 검토를 완료하지 못했습니다.')
    return findings, {'warnings': list(dict.fromkeys(warnings)), 'coverage': coverage,'numeric_audit':document.numeric_audit,
                      'numeric_context':context_decisions,
                      'numeric_decisions': decisions, 'dropped': dropped,
                      'llm': {'calls': llm.calls, 'cached': llm.cached, 'failed': llm.failed}}

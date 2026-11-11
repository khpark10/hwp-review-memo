"""Cell-based decimal checks. Every inferred aggregate has a recorded outcome."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import re

from .legacy import table_tree

MONEY={'원':Decimal(1),'천원':Decimal(1000),'만원':Decimal(10000),'백만원':Decimal(1000000),'백만':Decimal(1000000),'억원':Decimal(100000000)}
UNITS=r'백만원|억원|백만|천원|만원|원|개소|세대|㎡|m²|명|회|개|건|대|톤|km|m|%'
TOKEN=re.compile(rf'^\s*([+\-△▲−]?\s*(?:\d{{1,3}}(?:,\d{{3}})+|\d+)(?:\.\d+)?)\s*({UNITS})?\s*$')
TOTAL={'계','합계','총계','총합','총합계','총액','총사업비'}
GRAND={'합계','총계','총합','총합계','총액','총사업비'}
SUB={'소계','소합계'}
DASHES=('-','—','―','–','－','−')


def compact(value): return re.sub(r'\s+','','' if value is None else str(value))
def fmt(value): return format(value,'f').rstrip('0').rstrip('.') if '.' in format(value,'f') else format(value,'f')


def declared_unit(text,header=False):
    if header:
        if '%' in text or re.search(r'비율|구성비|증감률|점유율',text): return '%'
        if re.search(r'인원|인수|명수',text): return '명'
        if re.search(r'횟수|회수',text): return '회'
        if re.search(r'건수',text): return '건'
        if re.search(r'개소수',text): return '개소'
        match=re.search(rf'(?:\(|단위\s*[:：]?\s*)\s*({UNITS})(?:\s*[,，/)]|\s*$)',text)
    else:
        match=re.search(rf'단위\s*[:：]?\s*({UNITS})',text)
    return match[1] if match else ''


@dataclass
class Amount:
    value: Decimal
    unit: str
    family: str
    scale: Decimal
    quantum: Decimal
    raw: str


def amount(text,unit=''):
    match=TOKEN.fullmatch(text or '')
    if not match: return None
    raw=compact(match[1]).replace(',','').replace('△','-').replace('▲','-').replace('−','-')
    value=Decimal(raw)
    actual_unit=match[2] or unit
    scale=MONEY.get(actual_unit,Decimal(1))
    family='money' if actual_unit in MONEY else actual_unit or 'number'
    if actual_unit=='m²': actual_unit='㎡';family='㎡'
    precision=len(raw.split('.')[1]) if '.' in raw else 0
    return Amount(value*scale,actual_unit,family,scale,(Decimal(10)**-precision)*scale,text)


class Table:
    def __init__(self,data,default_unit=''):
        self.data=data
        self.id=data['id']
        self.cells=data['cells']
        self.unit=declared_unit(data.get('context','')) or default_unit
        self.rows={}
        self.grid={}
        for c in self.cells:
            c.setdefault('row_span',1);c.setdefault('col_span',1)
            self.rows.setdefault(c['row'],{})[c['col']]=c
            # Oversized spans do not justify allocating an unbounded grid.
            if c['row_span']>2000 or c['col_span']>200: continue
            for r in range(c['row'],c['row']+c['row_span']):
                for col in range(c['col'],c['col']+c['col_span']): self.grid[r,col]=c
        self.proven_zero=set()
        self.order=sorted(self.rows)
        self.labels={r:' / '.join(c['text'].strip() for _,c in sorted(row.items()) if c['text'].strip() and amount(c['text']) is None)
                     for r,row in self.rows.items()}
        self.headers=[]
        for r in self.order:
            values=[c for c in self.rows[r].values() if amount(c['text']) is not None]
            header_words={'항목','구분','사업','사업명','계','연도','연도별계획','총사업비','기투자','소요액','향후투자','금액',''}
            years=values and all(re.fullmatch(r'(?:19|20)\d{2}',c['text'].strip()) for c in values) and all(
                amount(c['text']) is not None or compact(c['text']) in header_words for c in self.rows[r].values())
            marker=any(compact(c['text']) in TOTAL|SUB for c in self.rows[r].values())
            blank_total=marker and all(not c['text'].strip() or compact(c['text']) in TOTAL|SUB for c in self.rows[r].values())
            complex_number=any(c['col']>min(self.rows[r]) and re.match(r'^[△▲−\-(]?\s*\d',c['text'])
                               and not re.match(r'^(?:19|20)\d{2}년',c['text']) for c in self.rows[r].values())
            if (values and not years) or blank_total or (complex_number and not years): break
            self.headers.append(r)
        self.data_rows=[r for r in self.order if r not in self.headers and not self.separator(r)]
        self.markers={r:next((compact(c['text']) for c in self.rows[r].values() if compact(c['text']) in TOTAL|SUB),'')
                      for r in self.data_rows}
        self.total_rows=[r for r in self.data_rows if self.markers[r]]

    def text_grid(self):
        """full.txt와 같은 격자(병합은 ←/↑). 행 번호 = 표의 행 번호."""
        if not self.order: return []
        ncol=max(c['col']+c['col_span'] for c in self.cells)
        out=[]
        for r in range(self.order[-1]+1):
            row=[]
            for col in range(ncol):
                cell=self.grid.get((r,col))
                row.append('' if cell is None else cell['text'] if (cell['row'],cell['col'])==(r,col)
                           else '↑' if cell['row']<r else '←')
            out.append(row)
        return out

    def hierarchy(self):
        """라벨 칸 위치(깊이)로 판별한 합계 구조. 판별할 수 없으면 None."""
        def display(text):
            parsed=amount(text)
            return float(parsed.value/parsed.scale) if parsed else None
        head=(len(self.headers) if self.headers and self.order[0]==0 and self.headers==self.order[:len(self.headers)]
              else None)
        try:
            tree=table_tree.analyze(self.text_grid(),num=display,head=head)
        except Exception:
            return None
        return tree if tree and tree['pairs'] else None

    def separator(self,r):
        row=list(self.rows[r].values())
        return len(row)==1 and row[0]['col_span']>1 and compact(row[0]['text']) not in TOTAL|SUB

    def header(self,col):
        return ' / '.join(dict.fromkeys(self.grid[r,col]['text'] for r in self.headers if (r,col) in self.grid))

    def unit_for(self,col): return declared_unit(self.header(col),True) or self.unit

    def parse(self,cell,fallback=''):
        if cell.get('equation'): return None
        # 같은 행 계산으로 0임이 증명된 대시(증감 칸의 '-'인데 A와 B가 같음)만 0으로 읽는다
        text='0' if cell.get('id') in self.proven_zero else cell['text']
        return amount(text,cell.get('_unit',self.unit_for(cell['col']) or fallback))

    def owner(self,r,col): return self.grid.get((r,col))

    def span_region(self,r):
        spans=[c for c in self.cells if c['row_span']>1 and c['row']<=r<c['row']+c['row_span']
               and c['text'].strip() and amount(c['text']) is None and compact(c['text']) not in TOTAL|SUB]
        if not spans: return None
        chosen=min(spans,key=lambda c:c['row_span'])
        return chosen['row'],chosen['row']+chosen['row_span']-1

    def summary_regions(self):
        result={}
        subtotals=[r for r in self.total_rows if self.markers[r] in SUB]
        # Repeated '계' rows represent separate groups unless an explicit grand total is present.
        if not subtotals and len(self.total_rows)>1:
            subtotals=[r for r in self.total_rows if self.markers[r]=='계']
        if not self.data_rows: return result
        first,last=self.data_rows[0],self.data_rows[-1]
        first_sub=subtotals[0] if subtotals else None
        before_first=[r for r in self.data_rows if first_sub is not None and r<first_sub and not self.markers[r]]
        starts=not before_first
        for index,r in enumerate(subtotals):
            span=self.span_region(r)
            if span: result[r]=(*span,'병합 셀의 소계 범위');continue
            if starts:
                end=subtotals[index+1]-1 if index+1<len(subtotals) else last
                end=min([v-1 for v in self.total_rows if v>r and self.markers[v] in GRAND]+[end])
                result[r]=(r,end,'소계 시작 행의 연속 항목')
            else:
                start=subtotals[index-1]+1 if index else first
                start=max([v+1 for v in self.total_rows if v<r and self.markers[v] in GRAND]+[start])
                result[r]=(start,r,'소계 끝 행의 연속 항목')
        for r in self.total_rows:
            if r in result: continue
            span=self.span_region(r)
            result[r]=(*span,'병합 셀의 합계 범위') if span else (first,last,'표 전체 합계')
        return result


def audit_tables(document):
    models={}
    for data in document.tables:
        inherited=models[data['parent_table_id']].unit if data.get('parent_table_id') in models else ''
        models[data['id']]=Table(data,inherited)
    audit={'tables':[],'relations':[],'summary':{}}
    by_id={}
    candidates=[]
    relation_keys=set()

    def source_line(table,cell):
        label=table.labels.get(cell['row'],'')
        labels=[v.strip() for v in label.split('/') if v.strip()]
        raw=cell['text'].strip()
        for i,line in enumerate(document.lines):
            if (not raw or raw in line) and (not labels or any(v in line for v in labels)): return i
        return 0

    def unresolved(table,reason,cell=None):
        record=by_id[table.id]
        if reason not in record['unresolved']: record['unresolved'].append(reason)

    def register(table,kind,target,parts,basis,operation='sum'):
        unique={c['id']:c for c in parts if c and c['id']!=target['id']}
        parts=list(unique.values())
        key=(kind,target['id'],tuple(sorted(unique)))
        if key in relation_keys: return
        relation_keys.add(key)
        relation={'id':f'R{len(audit["relations"])+1:05}','table_id':table.id,'kind':kind,
                  'target_cell_id':target['id'],'component_cell_ids':[c['id'] for c in parts],
                  'target_original':target['text'],'components_original':[c['text'] for c in parts],
                  'basis':basis,'state':'unsupported'}
        zeros=[c['id'] for c in [target]+parts if c['id'] in table.proven_zero]
        if zeros:
            relation['dash_as_zero']=zeros
            relation['dash_basis']='증감 칸의 대시: 같은 행의 비교 금액이 같아(A−B=0) 0으로 확정'
        if target.get('_reference'): relation['reference_target']=True
        audit['relations'].append(relation)
        by_id[table.id]['relation_ids'].append(relation['id'])
        actual=table.parse(target)
        parsed=[table.parse(c,actual.unit if actual else '') for c in parts]
        reason=''
        if not parts: reason='합계에 포함되는 구성 셀을 확정하지 못했습니다.'
        elif any(value is None for value in parsed): reason='구성 셀에 공란·기호·수식 또는 해석하지 못한 값이 있습니다.'
        elif actual is None and target['text'].strip(): reason='합계 셀의 값을 수치로 해석하지 못했습니다.'
        elif len({v.family for v in parsed if v is not None}|({actual.family} if actual and operation=='sum' else set()))>1:
            reason='합계와 구성 셀의 단위를 같은 기준으로 확정하지 못했습니다.'
        if reason:
            relation['reason']=reason
            unresolved(table,reason,target)
            return
        if operation=='difference':
            if len(parsed)!=2:
                relation['reason']='증감의 비교 금액 두 개를 확인할 수 없습니다.'
                unresolved(table,relation['reason'],target)
                return
            expected=parsed[0].value-parsed[1].value
        elif operation in ('percent','growth'):
            if len(parsed)!=2 or parsed[1].value==0:
                relation['reason']='비율의 분모가 0이거나 비교 금액을 확인할 수 없습니다.'
                unresolved(table,relation['reason'],target)
                return
            numerator=parsed[0].value-(parsed[1].value if operation=='growth' else 0)
            expected=numerator/parsed[1].value*100
            if actual: expected=expected.quantize(actual.quantum,rounding=ROUND_HALF_UP)
        if operation=='sum': expected=sum((v.value for v in parsed),Decimal(0))
        scale=actual.scale if actual else parsed[0].scale
        unit=actual.unit if actual else parsed[0].unit
        relation.update({'calculated':str(expected),'reported':str(actual.value) if actual else None,
                         'unit':unit,'normalized_unit':('%' if operation!='sum' else '원' if parsed[0].family=='money' else parsed[0].unit),
                         'rounding_tolerance':'0','arithmetic':'Decimal','rounding_possible':False})
        if actual is None:
            relation['state']='missing_total'
            fact=f"{kind}: 구성 셀로 계산한 값은 {fmt(expected/scale)}{unit}인데 합계 셀이 비어 있습니다. 합계를 확인해 주세요."
        else:
            difference=actual.value-expected
            relation['difference']=str(difference)
            if difference==0:
                relation['state']='pass'
                return
            relation['state']='mismatch'
            rounding=actual.family in ('money','%','㎡') and abs(difference)<=(actual.quantum+sum(v.quantum for v in parsed))/2
            relation['rounding_possible']=bool(rounding)
            fact=(f"{kind}: 구성 셀의 계산값은 {fmt(expected/scale)}{unit}인데 문서에는 {actual.raw}으로 적혀 있습니다. "
                  f"표시값 기준 차이는 {fmt(abs(difference)/scale)}{unit}입니다.")
            if target.get('_reference'):
                fact=f"구성비 열의 표시값 합은 {fmt(expected)}%이며 기준 100%와 {fmt(abs(difference))}%p 차이가 납니다. 항목별 비율을 확인해 주세요."
            if rounding: fact+=' 표시 정밀도에 따른 반올림 차이인지 확인이 필요하며, 이 차이를 자동 제외하지 않았습니다.'
        candidates.append({'line':source_line(table,target),'quote':target.get('_quote',target['text'].strip()),
                           'fact':fact,'cell_id':target['id'],'cell_ids':[target['id']]+[c['id'] for c in parts],
                           'relation_id':relation['id'],'decision_required':False,'verification':'program_verified',
                           'table_id':table.id})

    for table in models.values():
        report={'id':table.id,'parent_table_id':table.data.get('parent_table_id'),
                'parent_cell_id':table.data.get('parent_cell_id'),'unit':table.unit,'relation_ids':[],
                'numeric_cells':sum(amount(c['text']) is not None for c in table.cells),
                'total_rows':table.total_rows,'unresolved':[],'cells':table.cells,'status':'not_applicable'}
        audit['tables'].append(report);by_id[table.id]=report
        tree=table.hierarchy()
        # 라벨 칸 위치(깊이)로 계층을 판별할 수 있으면 그 구조로 검산한다. 총계·소계가 내역 위에
        # 오는 예산서 표, '통합재정'처럼 '계' 글자 없는 묶음 행, 위/아래가 섞인 표를 모두 처리한다.
        regions={} if tree else table.summary_regions()
        if tree:
            # 증감 칸의 대시는 같은 행의 A와 B가 같을 때만 0으로 확정한다(계산으로 증명되는 경우).
            # 그 밖의 대시·공란은 기존 규칙대로 0으로 보지 않고 확인 대상으로 남긴다.
            for spec in tree['diffs']:
                for row in tree['rows']:
                    target,left,right=(table.owner(row.idx,c) for c in (spec['col'],spec['a'],spec['b']))
                    if not (target and left and right) or target['row']!=row.idx: continue
                    if target['text'].strip() not in DASHES: continue
                    x,y=table.parse(left),table.parse(right)
                    if x and y and x.family==y.family and x.value==y.value:
                        table.proven_zero.add(target['id'])
            where='합계 행 아래' if tree['layout']=='top' else '합계 행 위'
            for parent,kids in tree['pairs']:
                r=parent.idx
                marker=table.markers.get(r,'')
                kind='소계 검산' if marker in SUB else '합계 행 검산' if marker else '묶음 행 검산'
                basis=f'라벨 칸 위치로 판별한 하위 {len(kids)}행({where})'
                for col in tree['cols']:
                    target=table.owner(r,col)
                    if not target or target['row']!=r or target['col']!=col: continue
                    if amount(target['text']) is None and target['text'].strip(): continue
                    parts=[table.owner(k.idx,col) for k in kids]
                    parts=[c for c in parts if c]
                    if not parts or all(not c['text'].strip() for c in parts) and not target['text'].strip(): continue
                    register(table,kind,target,parts,basis)
            for spec in tree['diffs']:
                col,a,b=spec['col'],spec['a'],spec['b']
                for row in tree['rows']:
                    target,left,right=(table.owner(row.idx,c) for c in (col,a,b))
                    if not (target and left and right) or target['row']!=row.idx: continue
                    if not spec['signed']:
                        t,x,y=(table.parse(c) for c in (target,left,right))
                        if t and x and y and abs(t.value-(y.value-x.value))<abs(t.value-(x.value-y.value)):
                            left,right=right,left
                    register(table,'증감 검산',target,[left,right],
                             '머리글의 (A−B)' if spec['signed'] else '증감 열 왼쪽 두 열의 차',operation='difference')
        # Vertical totals: collapse child subgroups to their subtotal cells, avoiding double-counting.
        for r,(start,end,basis) in regions.items():
            for col,target in table.rows[r].items():
                if compact(target['text']) in TOTAL|SUB or (amount(target['text']) is None and target['text'].strip()): continue
                if col<=min(table.rows[r]): continue
                if not target['text'].strip() and not any(table.parse(c) is not None for rr in table.data_rows
                        if rr!=r for c in [table.owner(rr,col)] if c): continue
                inner=[(rr,region) for rr,region in regions.items() if rr!=r and start<=region[0]<=region[1]<=end
                       and (region[0],region[1])!=(start,end)]
                direct=[(rr,reg) for rr,reg in inner if not any(other[0]<=reg[0] and reg[1]<=other[1] and other[:2]!=reg[:2] for _,other in inner)]
                chosen=[table.owner(rr,col) for rr,_ in direct]
                for rr in table.data_rows:
                    if rr==r or not start<=rr<=end or rr in regions: continue
                    if any(reg[0]<=rr<=reg[1] for _,reg in direct): continue
                    cell=table.owner(rr,col)
                    if cell: chosen.append(cell)
                if len(chosen)>=1:
                    register(table,'소계 검산' if table.markers[r] in SUB else '합계 행 검산',target,chosen,basis)
        # Horizontal totals: find the smallest shared merged header, then collapse inner total groups.
        header_totals=[]
        for hr in table.headers:
            for col,cell in table.rows[hr].items():
                if compact(cell['text']) in TOTAL:
                    header_totals.append((hr,col,cell))
        seen_cols=set()
        for hr,col,header_cell in reversed(header_totals):
            if col in seen_cols: continue
            seen_cols.add(col)
            parents=[c for c in table.cells if c['row']<hr and c['row'] in table.headers and c['col_span']>1 and c['col']<=col<c['col']+c['col_span']]
            parent=min(parents,key=lambda c:c['col_span']) if parents else None
            low,high=(parent['col'],parent['col']+parent['col_span']-1) if parent else (0,max(c['col']+c['col_span']-1 for c in table.cells))
            nested=[]
            for other_hr,other_col,_ in header_totals:
                if other_col==col: continue
                for header in table.cells:
                    if header['row']<other_hr and header['row'] in table.headers and header['col_span']>1 and low<=header['col']<=other_col<header['col']+header['col_span']-1<=high:
                        nested.append((other_col,header['col'],header['col']+header['col_span']-1))
            for r in table.data_rows:
                target=table.owner(r,col)
                if not target or target['row']!=r or (amount(target['text']) is None and target['text'].strip()): continue
                chosen=[]
                for dc in range(low,high+1):
                    if dc==col: continue
                    if re.search(r'%|비율|구성비|증감률|증감|번호|연번',table.header(dc)): continue
                    if any(a<=dc<=b and dc!=tc for tc,a,b in nested): continue
                    cell=table.owner(r,dc)
                    if not cell or compact(cell['text']) in TOTAL|SUB: continue
                    if amount(cell['text']) is not None or not cell['text'].strip() or cell['text'].strip() in ('-','—','―'):
                        chosen.append(cell)
                if len(chosen)>=2: register(table,'합계 열 검산',target,chosen,'같은 상위 머리글의 구성 열')
        # Percentage/rate cells are checked against money totals, with explicit displayed precision.
        percent_cols=[col for col in {c['col'] for c in table.cells} if re.search(r'%|비율|구성비|증감률',table.header(col))]
        money_cols=[col for col in {c['col'] for c in table.cells} if re.search(r'금액|사업비|예산|전년|당년|당해|20\d{2}',table.header(col)) and col not in percent_cols]
        for pc in percent_cols:
            if re.search(r'구성비|점유율|분담률|비중',table.header(pc)) and not table.total_rows:
                parts=[table.owner(r,pc) for r in table.data_rows if table.owner(r,pc)]
                if parts:
                    reference={'id':table.id+f'.percent-reference.c{pc}','row':table.data_rows[0],'col':pc,
                               'text':'100%','_reference':True,'_quote':table.header(pc).split(' / ')[-1]}
                    register(table,'구성비 합계 검산',reference,parts,'구성비·점유율 합계의 100% 기준')
            if re.search(r'증감률',table.header(pc)) and len(money_cols)==2:
                previous,current=sorted(money_cols)
                for r in table.data_rows:
                    target=table.owner(r,pc)
                    parts=[table.owner(r,current),table.owner(r,previous)]
                    if target and all(parts): register(table,'증감률 검산',target,parts,'당년·전년 금액의 증감률',operation='growth')
            elif len(money_cols)==1:
                mc=money_cols[0]
                totals=[table.owner(r,mc) for r in table.total_rows if table.markers[r] in GRAND|{'계'}]
                if len(totals)==1 and totals[0]:
                    for r in table.data_rows:
                        if r in table.total_rows: continue
                        target,current=table.owner(r,pc),table.owner(r,mc)
                        if target and current: register(table,'구성비 검산',target,[current,totals[0]],'항목 금액 ÷ 합계 금액 × 100',operation='percent')
        if table.total_rows and not report['relation_ids']:
            unresolved(table,'합계/소계 표시는 있으나 검사 가능한 수치 관계를 확정하지 못했습니다.')

    # Compare a nested table's grand total to the containing outer row's amount.
    for child in models.values():
        pid=child.data.get('parent_table_id')
        if pid not in models: continue
        parent=models[pid]
        container=next((c for c in parent.cells if c['id']==child.data.get('parent_cell_id')),None)
        if not container: continue
        totals=[c for r in child.total_rows if child.markers[r] in GRAND|{'계'}
                for c in child.rows[r].values() if child.parse(c) is not None and child.parse(c).family!='%']
        if not totals: continue
        peers=[c for c in parent.rows[container['row']].values() if c['id']!=container['id'] and parent.parse(c) is not None
               and not re.search(r'번호|연번|우선순위|건수|개소|%',parent.header(c['col']))]
        if len(totals)==1 and len(peers)==1:
            # Give both sides the inherited/declared unit before constructing the cross-table relation.
            outer=dict(peers[0],_unit=parent.unit_for(peers[0]['col']) or child.unit)
            inner=dict(totals[0],_unit=child.unit_for(totals[0]['col']))
            register(parent,'바깥 사업비 ↔ 안쪽 합계 대조',outer,[inner],'부모 셀에 포함된 단일 산출내역의 합계')
        else:
            unresolved(child,'바깥 행의 금액 또는 안쪽 합계가 여러 개여서 중첩 표의 금액 대응을 확정하지 못했습니다.')

    # Every unhandled total is visible, rather than disappearing as an empty candidate list.
    for table in models.values():
        record=by_id[table.id]
        states=[r['state'] for r in audit['relations'] if r['table_id']==table.id]
        record['status']='partial' if record['unresolved'] else ('checked' if states else 'not_applicable')
        if record['unresolved']:
            target=next((c for r in table.total_rows for c in table.rows[r].values() if compact(c['text']) in TOTAL|SUB),None)
            if target:
                candidates.append({'line':source_line(table,target),'quote':target['text'],'table_id':table.id,
                    'cell_id':target['id'],'cell_ids':[target['id']],'decision_required':False,'verification':'needs_confirmation',
                    'fact':f"표 {table.id}의 합계/소계 검사에서 확인이 필요한 구조가 있습니다. "+' '.join(record['unresolved'])})
    for state in ('pass','mismatch','missing_total','unsupported'):
        audit['summary'][state]=sum(r['state']==state for r in audit['relations'])
    audit['summary'].update({'tables':len(models),'tables_checked':sum(t['status']=='checked' for t in audit['tables']),
                              'tables_partial':sum(t['status']=='partial' for t in audit['tables']),
                              'relations':len(audit['relations'])})
    return candidates,audit

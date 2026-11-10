from difflib import SequenceMatcher
import hashlib
import io
from pathlib import Path
import re
import unicodedata

import pymupdf as fitz
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .models import Finding

COLORS = {'수치': '#D34955', '일관성': '#2879BE', '불일치': '#2879BE',
          '문장': '#D99519', '오류': '#D99519', '구성': '#7658C4'}


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', value) if not c.isspace() and c not in '│|⏎▦⍽⇥↵←↑')


def locate_findings(pdf: Path, findings: list[Finding], lines: list[str]):
    indexes = []
    with fitz.open(pdf) as doc:
        dimensions = [[p.rect.width,p.rect.height] for p in doc]
        for page in doc:
            content, chars = [], []
            raw_position=0
            for block in page.get_text('rawdict',sort=True)['blocks']:
                for line in block.get('lines',[]):
                    line_key = len(chars)
                    for span in line['spans']:
                        for char in span['chars']:
                            for token in normalized(char['c']):
                                content.append(token)
                                chars.append((char['bbox'],line_key,raw_position))
                            raw_position+=1
            indexes.append((''.join(content),chars))
        for finding in findings:
            if not finding.quote and 0<=finding.line<len(lines):
                finding.quote=lines[finding.line].strip().lstrip('│ ')
            quote = normalized(finding.quote)
            if not quote: continue
            hits=[]
            context=normalized(' '.join(lines[max(0,finding.line-2):finding.line+3]))
            for pn,(content,chars) in enumerate(indexes):
                offset=0
                while (start:=content.find(quote,offset))>=0:
                    end=start+len(quote)
                    if re.fullmatch(r'[+\-△▲−\d,.]+',quote):
                        def joins(left,right):
                            if not (0<=left<len(chars) and 0<=right<len(chars)): return False
                            a,b=chars[left],chars[right]
                            return (content[left] in '0123456789,.' and content[right] in '0123456789,.'
                                    and a[1]==b[1] and b[2]-a[2]<=1 and b[0][0]-a[0][2]<2)
                        if joins(start-1,start) or joins(end-1,end):
                            offset=start+1
                            continue
                    nearby=content[max(0,start-100):end+100]
                    score=SequenceMatcher(None,context,nearby,autojunk=False).ratio()
                    hits.append((score,pn,start,end))
                    offset=start+1
                    if len(hits)>200: break
            hits.sort(reverse=True)
            if not hits or (len(hits)>1 and hits[0][0]-hits[1][0]<.12):
                continue
            _,pn,start,end=hits[0]
            grouped={}
            for box,key,_ in indexes[pn][1][start:end]:
                if key in grouped: grouped[key] |= fitz.Rect(box)
                else: grouped[key]=fitz.Rect(box)
            finding.page=pn+1
            finding.rects=[list(rect) for rect in grouped.values()]
            finding.location_status='located'
    return dimensions


def select_font(custom=''):
    candidates=[custom,'/usr/share/fonts/truetype/nanum/NanumGothic.ttf',
                '/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf','C:/Windows/Fonts/malgun.ttf',
                '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            # DejaVu cannot display Korean; require the Korean font in normal deployments.
            if 'DejaVu' in candidate: continue
            name='Review-'+hashlib.sha256(candidate.encode()).hexdigest()[:10]
            if name not in pdfmetrics.getRegisteredFontNames(): pdfmetrics.registerFont(TTFont(name,candidate))
            return name
    raise RuntimeError('한국어 글꼴이 없습니다. fonts-nanum을 설치하거나 REVIEW_FONT에 TTF 경로를 지정하세요.')


def wrap(text,font,size,width):
    lines=[]
    for paragraph in text.splitlines() or ['']:
        row=''
        for word in paragraph.split():
            candidate=(row+' '+word).strip()
            if pdfmetrics.stringWidth(candidate,font,size)<=width:
                row=candidate
                continue
            if row: lines.append(row)
            row=''
            for char in word:
                if pdfmetrics.stringWidth(row+char,font,size)>width and row:
                    lines.append(row)
                    row=''
                row+=char
        lines.append(row)
    return lines


def cards_for(findings,font,width,available):
    cards=[]
    max_lines=max(3,int((available-82)/15))
    for finding in findings:
        content=finding.comment+('\n문맥 판단: '+finding.context_judgment if finding.context_judgment else '')
        body=wrap(content,font,10.5,width-36)
        for offset in range(0,len(body),max_lines):
            part=body[offset:offset+max_lines]
            cards.append({'finding':finding,'lines':part,'continued':offset>0,'height':82+len(part)*15})
    sheets=[[]]
    used=0
    for card in cards:
        if sheets[-1] and used+card['height']+12>available:
            sheets.append([])
            used=0
        sheets[-1].append(card)
        used+=card['height']+12
    return sheets


def draw_panel(width,height,source_width,source_height,title,group,sheet_no,sheet_total,font,partial,appendix=False):
    stream=io.BytesIO()
    c=canvas.Canvas(stream,pagesize=(width,height))
    side_x=source_width+104
    side_w=340
    def text(x,top,value,size=10,color='#293C50'):
        c.setFont(font,size)
        c.setFillColor(HexColor(color))
        c.drawString(x,height-top-size,value)
    def block(x,top,w,h,color,r=0):
        c.setFillColor(HexColor(color))
        c.roundRect(x,height-top-h,w,h,r,stroke=0,fill=1)
    block(0,0,width,height,'#EDF2F7')
    block(24,64,source_width,source_height,'#FFFFFF')
    text(24,18,'검토 문서'+(' · 검토 미완료' if partial else ''),17,'#17324D')
    text(24,43,title[:70],9,'#677B8F')
    text(side_x,65,'위치 확인이 필요한 의견' if appendix else '검토 의견',15,'#17324D')
    text(side_x,89,f'메모 {sheet_no}/{sheet_total} · 번호와 색상으로 원문 위치를 확인하세요.',8.5,'#677B8F')
    positions=[]
    next_top=116
    for i,card in enumerate(group):
        f=card['finding']
        remaining=sum(v['height'] for v in group[i:])+12*(len(group)-i-1)
        anchor=(f.rects[0][1]+64) if f.rects and not appendix else next_top
        top=max(next_top,min(anchor-20,height-36-remaining))
        color=COLORS.get(f.kind,'#7658C4')
        block(side_x,top,side_w,card['height'],'#FFFFFF',7)
        block(side_x,top,4,card['height'],color,2)
        text(side_x+16,top+12,f.id+' · '+f.kind+(' (계속)' if card['continued'] else ''),11,color)
        quote='원문 '+f.quote.replace('\n',' ')[:52] if f.quote else '원문 위치를 확인해 주세요.'
        for qi,qline in enumerate(wrap(quote,font,8.2,side_w-36)[:2]): text(side_x+16,top+33+qi*11,qline,8.2,'#677B8F')
        for li,line in enumerate(card['lines']): text(side_x+16,top+60+li*15,line,10.5)
        positions.append((f,top+20,card['continued']))
        next_top=top+card['height']+12
    if not group:
        text(side_x,132,'이 페이지에 등록된 검토 의견이 없습니다.',10)
        if partial: text(side_x,155,'미완료된 검토 범위는 결과 JSON에서 확인하세요.',9,'#B24A45')
    if appendix:
        text(48,105,'원문 위치 확인이 필요한 의견',20,'#17324D')
        for i,line in enumerate(wrap('반복되는 문구이거나 PDF 텍스트에서 정확한 위치를 확인하지 못했습니다. 의견을 누락하지 않고 별도로 수록했습니다.',font,12,source_width-64)):
            text(48,151+i*22,line,12)
    text(24,height-20,'본문 내용 유지 · 옆 메모 PDF',8,'#677B8F')
    c.save()
    stream.seek(0)
    return fitz.open(stream=stream.getvalue(),filetype='pdf'),positions


def build_sidebar_pdf(source: Path, destination: Path, findings: list[Finding], title: str,
                      partial=False, custom_font=''):
    font=select_font(custom_font)
    source_doc=fitz.open(source)
    output=fitz.open()
    layout=[]
    groups=[(pn,[f for f in findings if f.page==pn+1]) for pn in range(len(source_doc))]
    unresolved=[f for f in findings if f.page is None]
    if unresolved: groups.append((None,unresolved))
    try:
        for pn,items in groups:
            sw,sh=(source_doc[pn].rect.width,source_doc[pn].rect.height) if pn is not None else (595,842)
            height=max(sh+100,700)
            width=sw+468
            sheets=cards_for(items,font,340,height-156)
            for sn,group in enumerate(sheets,1):
                panel,positions=draw_panel(width,height,sw,sh,title,group,sn,len(sheets),font,partial,pn is None)
                target=output.new_page(width=width,height=height)
                target.show_pdf_page(target.rect,panel,0)
                panel.close()
                if pn is not None:
                    target.show_pdf_page(fitz.Rect(24,64,24+sw,64+sh),source_doc,pn)
                for f,card_y,continued in positions:
                    if f.output_page is None: f.output_page=len(output)
                    if pn is None or continued: continue
                    color=tuple(int(COLORS.get(f.kind,'#7658C4')[i:i+2],16)/255 for i in (1,3,5))
                    for box in f.rects:
                        rect=fitz.Rect(box)+fitz.Rect(24,64,24,64)
                        target.draw_rect(rect,color=None,fill=color,fill_opacity=.23,overlay=True)
                    if f.rects:
                        ay=64+(f.rects[0][1]+f.rects[0][3])/2
                        bx=sw+48
                        target.draw_line((sw+26,ay),(bx-9,ay),color=color,width=.7)
                        target.draw_line((bx+9,ay),(sw+104,card_y),color=color,width=.7)
                        target.draw_circle((bx,ay),9,color=None,fill=color)
                        target.insert_text((bx-7,ay+2.5),f.id[1:].lstrip('0') or '0',fontsize=7,color=(1,1,1))
                layout.append({'output_page':len(output),'source_page':pn+1 if pn is not None else None,
                               'memo_ids':[c['finding'].id for c in group]})
        output.set_metadata({'title':title+' - 검토 메모','author':'PDF Review Memo','subject':'옆에 펼친 검토 의견'})
        output.save(destination,garbage=4,deflate=True)
    finally:
        output.close()
        source_doc.close()
    return layout


def render_source_pages(source: Path, directory: Path, findings: list[Finding]):
    directory.mkdir(parents=True,exist_ok=True)
    with fitz.open(source) as doc:
        for pn,page in enumerate(doc):
            for f in findings:
                if f.page != pn+1: continue
                for box in f.rects:
                    note=page.add_highlight_annot(fitz.Rect(box))
                    value=COLORS.get(f.kind,'#7658C4')
                    note.set_colors(stroke=tuple(int(value[i:i+2],16)/255 for i in (1,3,5)))
                    note.set_opacity(.25)
                    note.update()
            scale=min(1.5,1200/max(page.rect.width,1))
            page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False).save(directory/f'{pn+1}.png')

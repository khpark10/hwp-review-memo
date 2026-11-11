import json
from pathlib import Path
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from reportlab.pdfgen import canvas

from app.pdf_output import select_font

ROOT=Path(__file__).resolve().parents[1]


def make_pdf(path,texts=None):
    texts=texts or ['시민 디지털교육 운영계획','2027년 지역 주민 200명을 대상으로 교육을 운영할 예정입니디.',
                    '강사료 산식은 100천원 × 2 = 300천원입니다.','전체 교육은 12회이며, 분기별 합계는 8회입니다.',
                    '온라인 교육 대상 120명은 전체 200명의 70%입니다.']
    c=canvas.Canvas(str(path),pagesize=(595,842))
    c.setFont(select_font(),12)
    for i,line in enumerate(texts): c.drawString(40,780-i*36,line)
    c.save()
    return path


@pytest.fixture
def pdf(tmp_path): return make_pdf(tmp_path/'source.pdf')


@pytest.fixture
def mock_llm():
    state={'bad_numeric':False,'bad_findings':False,'requests':0,'backend':'openai','gets':[],'calls':[]}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def send(self,data):
            raw=json.dumps(data,ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def do_GET(self):
            state['gets'].append((self.path,self.headers.get('Authorization')))
            if self.path == '/api/tags' and state['backend'] == 'ollama':
                self.send({'models':[{'name':'local-ollama:latest'}]})
            elif self.path == '/v1/models' and state['backend'] == 'openai':
                self.send({'data':[{'id':'deepseek-v4.1-flash'}]})
            else:
                self.send_error(404)
        def reply(self,value):
            content=json.dumps(value,ensure_ascii=False)
            if state['backend']=='ollama': self.send({'message':{'content':content},'done_reason':'stop'})
            else: self.send({'choices':[{'finish_reason':'stop','message':{'content':content}}]})
        def do_POST(self):
            state['requests']+=1
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['calls'].append((self.path,self.headers.get('Authorization'),body['model']))
            user=body['messages'][-1]['content']
            schema=body['format'] if state['backend']=='ollama' else body['response_format']['json_schema']['schema']
            if 'results' in schema['properties']:
                properties=schema['properties']['results']['items'].get('properties',{})
                if 'decision' in properties:
                    data=json.loads(user.split('\nDATA:\n',1)[1])
                    value={'results':[{'id':q['id'],'decision':'confirm_existing' if q.get('category')=='candidate' or (q.get('category')=='relation' and q['fact'].get('state')!='unsupported') else 'needs_author',
                        'explanation':'검산 관계가 원문과 일치합니다.','evidence_quote':'','target_cell_id':'','component_cell_ids':[],
                        'operation':'sum','unit_overrides':[]} for q in data['questions']]}
                    self.reply(value)
                    return
                ids=[int(v) for v in re.findall(r"'id': (\d+)",user)]
                if not ids: ids=[int(v) for v in re.findall(r'\[(\d+)\]',user)]
                numeric='is_issue' in schema['properties']['results']['items']['properties']
                value={'results':[] if state['bad_numeric'] else [
                    ({'id':i,'is_issue':True,'reason':'原문 단위와 계산 관계가 일치합니다.'} if numeric else {'id':i,'same_meaning':True,'memo':''}) for i in ids]}
            elif state['bad_findings']: value={}
            else:
                match=re.search(r'L(\d+):[^\n]*예정입니디',user)
                findings=[]
                if match and '오탈자' in user and '찾지 말 것: 숫자' in user:
                    findings=[{'confidence':'높음','type':'문장','line':int(match[1]),'quote':'예정입니디',
                               'problem':"'예정입니디'는 오탈자입니다.",'suggestion':"'예정입니다'로 수정해 주세요."}]
                value={'findings':findings}
            self.reply(value)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}',state
    server.shutdown()
    server.server_close()
    thread.join()

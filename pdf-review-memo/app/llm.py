import hashlib
import json
from pathlib import Path
import time

import httpx
import jsonschema

from .config import ReviewOptions, Settings
from .legacy.prompts import SYSTEM


class LLMError(RuntimeError):
    pass


def base_url(server):
    value = server.rstrip('/')
    return value[:-3] if value.endswith('/v1') else value


def models(settings: Settings):
    base = base_url(settings.llm_server)
    headers = {'Authorization': 'Bearer '+settings.llm_api_key} if settings.llm_api_key else {}
    backends = ['ollama', 'openai'] if settings.llm_backend == 'auto' else [settings.llm_backend]
    for backend in backends:
        try:
            response = httpx.get(base+('/api/tags' if backend == 'ollama' else '/v1/models'),
                                 headers=headers, timeout=4, trust_env=False)
            response.raise_for_status()
            value = response.json()
            names = [x['name'] for x in value['models']] if backend == 'ollama' else [x['id'] for x in value['data']]
            return {'backend': backend, 'models': names}
        except (httpx.HTTPError, ValueError, KeyError):
            continue
    return {'backend': settings.llm_backend, 'models': [], 'error': 'LLM 서버에 연결할 수 없습니다. 주소·인증·네트워크를 확인하세요.'}


class LLMClient:
    def __init__(self, settings: Settings, options: ReviewOptions, work: Path, progress=lambda *args: None):
        self.settings, self.options, self.work = settings, options, work
        self.backend = options.backend
        self.progress = progress
        self.calls = self.failed = self.cached = 0
        self.unavailable = False
        self.cache_path = work/'llm-cache.json'
        try: self.cache = json.loads(self.cache_path.read_text('utf-8'))
        except (OSError, ValueError): self.cache = {}
        headers = {'Authorization': 'Bearer '+settings.llm_api_key} if settings.llm_api_key else {}
        self.client = httpx.Client(base_url=base_url(settings.llm_server), headers=headers,
                                  timeout=settings.llm_timeout, trust_env=False)

    def close(self):
        self.client.close()

    @staticmethod
    def validate(value, schema, expected_ids=None):
        jsonschema.Draft202012Validator(schema).validate(value)
        if expected_ids is not None:
            ids = [item['id'] for item in value['results']]
            if len(set(ids)) != len(ids) or set(ids) != set(expected_ids):
                raise ValueError('요청 후보 ID와 응답 ID가 일치하지 않습니다.')
        return value

    def detect(self):
        if self.unavailable: raise LLMError('내부 LLM 서버 연결 실패로 이 검토 범위를 완료하지 못했습니다.')
        if self.backend != 'auto': return
        for backend, endpoint, key in [('ollama', '/api/tags', 'models'), ('openai', '/v1/models', 'data')]:
            try:
                response = self.client.get(endpoint, timeout=4)
                response.raise_for_status()
                if key in response.json():
                    self.backend = backend
                    return
            except (httpx.HTTPError, ValueError):
                pass
        self.unavailable = True
        raise LLMError('내부 LLM 서버 종류를 확인할 수 없습니다.')

    def request(self, user, schema, max_tokens=None):
        self.detect()
        think = {'off': False, 'on': True}.get(self.options.think, self.options.think)
        budgets = {'off': 2000, 'on': 8000, 'minimal': 4000, 'low': 4000, 'medium': 8000,
                   'high': 16000, 'xhigh': 32000, 'max': 32000}
        budget = self.settings.llm_max_tokens or max(max_tokens or 0,budgets[self.options.think])
        messages = [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': user}]
        if self.backend == 'ollama':
            endpoint = '/api/chat'
            payload = {'model': self.options.model, 'stream': False, 'think': think, 'messages': messages,
                       'format': schema, 'options': {'temperature': 0, 'num_predict': budget, 'repeat_penalty': 1.1}}
        else:
            endpoint = '/v1/chat/completions'
            payload = {'model': self.options.model, 'stream': False, 'messages': messages,
                       'temperature': 0, 'max_tokens': budget,
                       'response_format': {'type': 'json_schema', 'json_schema': {'name': 'review', 'schema': schema}}}
            # Keep the llm_review-compatible reasoning template controls configurable by think.
            payload['chat_template_kwargs'] = {'enable_thinking': think is not False}
            if isinstance(think, str): payload['reasoning_effort'] = think
        with self.client.stream('POST', endpoint, json=payload) as response:
            if response.status_code >= 400:
                if response.status_code in (401,403,404): self.unavailable = True
                raise LLMError(f'LLM HTTP {response.status_code}: 서버 설정과 모델 이름을 확인하세요.')
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 8*1024**2: raise LLMError('모델 응답 크기 제한을 초과했습니다.')
        value = json.loads(data)
        if self.backend == 'ollama':
            if value.get('done_reason') == 'length': raise LLMError('모델 응답이 출력 길이 제한으로 잘렸습니다.')
            return value['message']['content']
        choice = value['choices'][0]
        if choice.get('finish_reason') in ('length', 'content_filter'):
            raise LLMError('모델 응답을 끝까지 받지 못했습니다.')
        content = choice['message']['content']
        return content.split('</think>', 1)[-1].strip()

    def ask(self, task, user, schema, expected_ids=None,max_tokens=None):
        raw = json.dumps([self.settings.llm_server, self.options.model_dump(), task, SYSTEM, user, schema,max_tokens], ensure_ascii=False)
        key = hashlib.sha256(raw.encode()).hexdigest()
        if key in self.cache:
            try:
                value = self.validate(self.cache[key], schema, expected_ids)
                self.cached += 1
                return value
            except (ValueError, jsonschema.ValidationError):
                self.cache.pop(key)
        last = ''
        for attempt in range(self.settings.llm_retries+1):
            start = time.monotonic()
            try:
                self.calls += 1
                self.progress('llm', f'{task} 응답 대기 중')
                content = self.request(user, schema,max_tokens)
                value = self.validate(json.loads(content), schema, expected_ids)
                self.cache[key] = value
                temporary = self.cache_path.with_suffix('.tmp')
                temporary.write_text(json.dumps(self.cache, ensure_ascii=False), 'utf-8')
                temporary.replace(self.cache_path)
                self.log(task, attempt, time.monotonic()-start, None)
                return value
            except (httpx.HTTPError, ValueError, KeyError, TypeError, jsonschema.ValidationError, LLMError) as exc:
                if isinstance(exc,(httpx.ConnectError,httpx.ConnectTimeout)): self.unavailable=True
                last = str(exc)[:300].replace(self.settings.llm_api_key, '[redacted]') if self.settings.llm_api_key else str(exc)[:300]
                self.log(task, attempt, time.monotonic()-start, last)
        self.failed += 1
        raise LLMError(f'{task}: 유효한 전체 응답을 받지 못했습니다. {last}')

    def log(self, task, attempt, seconds, error):
        with (self.work/'llm-log.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'task': task, 'attempt': attempt, 'seconds': round(seconds, 2), 'error': error}, ensure_ascii=False)+'\n')

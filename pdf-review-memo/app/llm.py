import hashlib
import json
from pathlib import Path
import threading
import time

import httpx
import jsonschema

from .config import ReviewOptions, Settings, normalize_server
from .legacy.prompts import SYSTEM

DEADLINE_MESSAGE = '빠른 검토의 시간 제한에 도달해 남은 범위는 검토하지 못했습니다(미검토).'
# Do not start a request with less time left than this; it would only be cut off.
MIN_REQUEST_SECONDS = 15


class LLMError(RuntimeError):
    pass


class Truncated(LLMError):
    """출력 토큰 상한에서 잘린 응답. 상한을 늘려 다시 물을 수 있다."""


class DeadlineExceeded(LLMError):
    """빠른 검토의 시간 제한. 더 이상 요청을 보내지 않는다."""

    def __init__(self):
        super().__init__(DEADLINE_MESSAGE)


def base_url(server):
    value = server.rstrip('/')
    return value[:-3] if value.endswith('/v1') else value


def models(settings: Settings):
    base = base_url(settings.llm_server)
    headers = {'Authorization': 'Bearer '+settings.llm_api_key} if settings.llm_api_key else {}
    backends = ['ollama', 'openai'] if settings.llm_backend == 'auto' else [settings.llm_backend]
    errors = []
    for backend in backends:
        try:
            response = httpx.get(base+('/api/tags' if backend == 'ollama' else '/v1/models'),
                                 headers=headers, timeout=4, trust_env=False)
            response.raise_for_status()
            value = response.json()
            names = [x['name'] for x in value['models']] if backend == 'ollama' else [x['id'] for x in value['data']]
            return {'backend': backend, 'models': names}
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 403 and any(term in exc.response.text[:8192] for term in ('DNS rebinding', 'allowed_hosts')):
                message = '서버가 호스트 이름을 차단했습니다 (HTTP 403). Strata의 allowed_hosts 설정 또는 호스트 PC의 IP 주소를 확인하세요.'
                priority = 3
            elif status in (401, 403):
                message = f'서버가 인증·접근을 거부했습니다 (HTTP {status}). API 키와 서버 접근 설정을 확인하세요.'
                priority = 3
            elif status == 404:
                message = '모델 목록 API가 없습니다 (HTTP 404). 서버 주소와 종류를 확인하세요. Strata·vLLM은 OpenAI 호환을 선택합니다.'
                priority = 1
            else:
                message = f'모델 목록 요청에 서버가 HTTP {status}로 응답했습니다. 서버 상태를 확인하세요.'
                priority = 2
            errors.append((priority, message))
        except httpx.TimeoutException:
            errors.append((2, f'서버 응답 시간이 초과되었습니다: {base}. 서버 실행 상태·주소·포트·방화벽을 확인하세요.'))
        except httpx.HTTPError:
            hint = ('Docker에서 127.0.0.1은 컨테이너 자신입니다. 로컬 서버 빠른 선택 또는 호스트 PC의 IP와 포트를 사용하세요.'
                    if Path('/.dockerenv').exists() else '서버 실행 상태·주소·포트·방화벽을 확인하세요.')
            errors.append((2, f'서버에 연결할 수 없습니다: {base}. {hint}'))
        except (ValueError, KeyError, TypeError):
            errors.append((1, '서버 응답이 모델 목록 형식이 아닙니다. 서버 주소와 종류를 확인하세요.'))
    return {'backend': settings.llm_backend, 'models': [], 'error': max(errors, key=lambda item: item[0])[1]}


class LLMClient:
    def __init__(self, settings: Settings, options: ReviewOptions, work: Path, progress=lambda *args: None, journal=None):
        if options.server and normalize_server(options.server) != normalize_server(settings.llm_server):
            settings = settings.model_copy(update={'llm_server': options.server, 'llm_api_key': ''})
        self.settings, self.options, self.work = settings, options, work
        self.backend = options.backend
        self.progress = progress
        self.journal = journal
        self.calls = self.failed = self.cached = 0
        self.unavailable = False
        # Monotonic time after which no request is sent (fast review). None: no limit.
        self.deadline = None
        # ask() runs in several threads at once; this guards the cache, counters and logs.
        self.lock = threading.Lock()
        self.detect_lock = threading.Lock()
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
        with self.detect_lock:
            if self.backend != 'auto': return
            if self.unavailable: raise LLMError('내부 LLM 서버 연결 실패로 이 검토 범위를 완료하지 못했습니다.')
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

    def remaining(self):
        """Seconds left before the fast-review deadline, or None without a deadline."""
        return None if self.deadline is None else self.deadline - time.monotonic()

    def request_timeout(self):
        left = self.remaining()
        if left is None: return self.settings.llm_timeout
        if left < MIN_REQUEST_SECONDS: raise DeadlineExceeded()
        return min(self.settings.llm_timeout, left)

    @property
    def reasoning(self):
        return isinstance(self.options.think, str) and self.options.think != 'off' or self.options.think == 'on'

    def budget(self, requested=0):
        if self.settings.llm_max_tokens: return self.settings.llm_max_tokens
        # 추론 단계에서는 생각 토큰과 답변 토큰이 같은 상한을 나눠 쓴다.
        # low도 답변 전에 수천 토큰을 쓰므로 답변 몫을 넉넉히 둔다.
        # 모델의 문맥 길이(입력)와는 별개다. 이 값은 '출력' 상한이며
        # 생각 토큰과 답변 토큰이 함께 쓴다. 서버가 허용하는 만큼 넉넉히 준다.
        budgets = {'off': 8000, 'on': 32768, 'minimal': 16384, 'low': 32768, 'medium': 32768,
                   'high': 49152, 'xhigh': 65536, 'max': 65536}
        return max(requested, budgets[self.options.think])

    def request(self, user, schema, max_tokens=None):
        self.detect()
        budget = self.budget(max_tokens or 0)
        # 생각 단계에서는 상한에 걸릴 때 두 배로 늘려 다시 묻는다(최대 3회).
        ceilings = [budget] if not self.reasoning else [budget, min(budget*2, 65536), min(budget*4, 131072)]
        last_truncate = None
        for attempt, ceiling in enumerate(ceilings):
            try:
                return self._post(user, schema, ceiling)
            except Truncated as exc:
                last_truncate = str(exc)
                if attempt + 1 < len(ceilings) and ceiling < 65536:
                    continue
                error = LLMError(last_truncate + ' 생각 단계를 낮추거나 LLM_MAX_TOKENS로 상한을 지정할 수 있습니다.')
                error.usage = getattr(exc, 'usage', None)
                raise error from None
        raise LLMError(last_truncate or '모델 응답을 받지 못했습니다.')

    def _post(self, user, schema, budget):
        """Return (content, usage). Thread-safe: no per-call state is kept on self."""
        timeout = self.request_timeout()
        think = {'off': False, 'on': True}.get(self.options.think, self.options.think)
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
            if isinstance(think, str) and think in ('minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
                payload['reasoning_effort'] = think
        with self.client.stream('POST', endpoint, json=payload, timeout=timeout) as response:
            if response.status_code >= 400:
                if response.status_code in (401,403,404): self.unavailable = True
                raise LLMError(f'LLM HTTP {response.status_code}: 서버 설정과 모델 이름을 확인하세요.')
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 8*1024**2: raise LLMError('모델 응답 크기 제한을 초과했습니다.')
        value = json.loads(data)
        if self.backend == 'ollama':
            if value.get('done_reason') == 'length': raise Truncated('모델 응답이 출력 길이 제한으로 잘렸습니다.')
            return value['message']['content'], None
        choice = value['choices'][0]
        if choice.get('finish_reason') in ('length', 'content_filter'):
            usage = value.get('usage') or {}
            details = usage.get('completion_tokens_details') or {}
            detail = f"출력 {usage.get('completion_tokens') or '?'}/{budget} 토큰"
            if details.get('reasoning_tokens'):
                detail += f" (그중 생각 {details['reasoning_tokens']})"
            error = Truncated(f'응답이 {detail}에서 잘렸습니다.')
            error.usage = value.get('usage')
            raise error
        content = choice['message']['content']
        return content.split('</think>', 1)[-1].strip(), value.get('usage')

    def ask(self, task, user, schema, expected_ids=None,max_tokens=None):
        # The review mode changes which requests are made, not their answers; keep it out of the cache key.
        raw = json.dumps([self.settings.llm_server, self.options.model_dump(exclude={'mode'}), task, SYSTEM, user, schema,max_tokens], ensure_ascii=False)
        key = hashlib.sha256(raw.encode()).hexdigest()
        with self.lock:
            cached = self.cache.get(key)
        if cached is not None:
            try:
                value = self.validate(cached, schema, expected_ids)
                with self.lock: self.cached += 1
                self.log(task, 0, 0.0, None, cached=True, prompt_chars=len(user))
                return value
            except (ValueError, jsonschema.ValidationError):
                with self.lock: self.cache.pop(key, None)
        last = ''
        for attempt in range(self.settings.llm_retries+1):
            start = time.monotonic()
            usage = None
            try:
                self.request_timeout()  # raises DeadlineExceeded before a call is counted
                with self.lock: self.calls += 1
                self.progress('llm', f'{task} 응답 대기 중')
                self.log(task, attempt, 0.0, None, phase='start', prompt_chars=len(user))
                content, usage = self.request(user, schema,max_tokens)
                value = self.validate(json.loads(content), schema, expected_ids)
                with self.lock:
                    self.cache[key] = value
                    temporary = self.cache_path.with_suffix('.tmp')
                    temporary.write_text(json.dumps(self.cache, ensure_ascii=False), 'utf-8')
                    temporary.replace(self.cache_path)
                self.log(task, attempt, time.monotonic()-start, None, prompt_chars=len(user),
                         response_chars=len(content), usage=usage)
                return value
            except DeadlineExceeded:
                raise
            except (httpx.HTTPError, ValueError, KeyError, TypeError, jsonschema.ValidationError, LLMError) as exc:
                if isinstance(exc,(httpx.ConnectError,httpx.ConnectTimeout)): self.unavailable=True
                usage = usage or getattr(exc, 'usage', None)
                last = str(exc)[:300].replace(self.settings.llm_api_key, '[redacted]') if self.settings.llm_api_key else str(exc)[:300]
                self.log(task, attempt, time.monotonic()-start, last, prompt_chars=len(user), usage=usage)
                # A timeout caused by the fast-review deadline is the deadline, not a model failure.
                left = self.remaining()
                if left is not None and left < MIN_REQUEST_SECONDS:
                    raise DeadlineExceeded() from None
        with self.lock: self.failed += 1
        raise LLMError(f'{task}: 유효한 전체 응답을 받지 못했습니다. {last}')

    def log(self, task, attempt, seconds, error, **extra):
        record = {'at': time.strftime('%H:%M:%S'), 'task': task, 'attempt': attempt,
                  'seconds': round(seconds, 2), 'error': error, 'model': self.options.model}
        record.update({k: v for k, v in extra.items() if v is not None})
        with self.lock, (self.work/'llm-log.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False)+'\n')
        if self.journal:
            self.journal.emit('llm', **record)

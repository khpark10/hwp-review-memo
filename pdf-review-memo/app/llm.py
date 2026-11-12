import hashlib
import json
from collections import Counter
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


class OutputLimitExceeded(LLMError):
    """The output budget cannot grow further; do not repeat the same retry ladder."""


class ResponseRejected(LLMError):
    """A permanent rejection cannot be fixed by increasing output tokens."""


class CandidateIDsMismatch(ValueError):
    pass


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
    def __init__(self, settings: Settings, options: ReviewOptions, work: Path, progress=lambda *args: None, journal=None, *, system=SYSTEM):
        if options.server and normalize_server(options.server) != normalize_server(settings.llm_server):
            settings = settings.model_copy(update={'llm_server': options.server, 'llm_api_key': ''})
        self.settings, self.options, self.work = settings, options, work
        self.system = system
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
        self.limits_lock = threading.Lock()
        self.limits_loaded = False
        self.model_output_limit = None
        self.model_context_limit = None
        self.cache_path = work/'llm-cache.json'
        try: self.cache = json.loads(self.cache_path.read_text('utf-8'))
        except (OSError, ValueError): self.cache = {}
        headers = {'Authorization': 'Bearer '+settings.llm_api_key} if settings.llm_api_key else {}
        self.client = httpx.Client(base_url=base_url(settings.llm_server), headers=headers,
                                  timeout=self.http_timeout(), trust_env=False)

    def close(self):
        self.client.close()

    @staticmethod
    def validate(value, schema, expected_ids=None):
        jsonschema.Draft202012Validator(schema).validate(value)
        if expected_ids is not None:
            ids = [item['id'] for item in value['results']]
            if len(set(ids)) != len(ids) or set(ids) != set(expected_ids):
                counts = Counter(ids)
                describe = lambda values: ', '.join(map(str, sorted(values, key=str)[:10]))
                missing, extra = set(expected_ids)-set(ids), set(ids)-set(expected_ids)
                duplicate = {key for key, count in counts.items() if count > 1}
                details = [f'요청 {len(expected_ids)}개 / 응답 {len(ids)}개']
                for label, values in [('누락', missing), ('중복', duplicate), ('요청하지 않은 ID', extra)]:
                    if values: details.append(f'{label} {len(values)}개: {describe(values)}')
                raise CandidateIDsMismatch('요청 후보 ID와 응답 ID가 일치하지 않습니다. '+'; '.join(details))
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
        timeout = self.settings.llm_timeout or None
        left = self.remaining()
        if left is None: return timeout
        if left < MIN_REQUEST_SECONDS: raise DeadlineExceeded()
        return left if timeout is None else min(timeout, left)

    def http_timeout(self):
        # Keep connection failures bounded even when a long inference has no read timeout.
        return httpx.Timeout(self.request_timeout(), connect=10, write=30, pool=30)

    @property
    def reasoning(self):
        return isinstance(self.options.think, str) and self.options.think != 'off' or self.options.think == 'on'

    def budget(self, requested=0):
        if self.settings.llm_max_tokens: return min(self.settings.llm_max_tokens, self.settings.llm_max_output_tokens)
        # 추론 단계에서는 생각 토큰과 답변 토큰이 같은 상한을 나눠 쓴다.
        # low도 답변 전에 수천 토큰을 쓰므로 답변 몫을 넉넉히 둔다.
        # 모델의 문맥 길이(입력)와는 별개다. 이 값은 '출력' 상한이며
        # 생각 토큰과 답변 토큰이 함께 쓴다. 서버가 허용하는 만큼 넉넉히 준다.
        budgets = {'off': 8000, 'on': 32768, 'minimal': 16384, 'low': 32768, 'medium': 32768,
                   'high': 49152, 'xhigh': 65536, 'max': 65536}
        return min(max(requested, budgets[self.options.think]), self.settings.llm_max_output_tokens)

    def load_model_limits(self):
        """Read optional server metadata once, only when output has actually been truncated.

        A context window is kept separate from an explicit output limit. Metadata is optional;
        unsupported endpoints do not prevent normal inference or transfer credentials elsewhere.
        """
        if self.limits_loaded: return
        with self.limits_lock:
            if self.limits_loaded: return
            self.limits_loaded = True
            if self.backend != 'openai': return
            try:
                response = self.client.get('/v1/models', timeout=min(4, self.request_timeout() or 4))
                response.raise_for_status()
                model = next((m for m in response.json().get('data', []) if m.get('id') == self.options.model), {})
                sources = [model] + [model[k] for k in ('model_info', 'capabilities') if isinstance(model.get(k), dict)]
                def limit(keys):
                    values = [s[k] for s in sources for k in keys if type(s.get(k)) is int and s[k] > 0]
                    return min(values) if values else None
                self.model_output_limit = limit(('max_output_tokens', 'max_completion_tokens'))
                self.model_context_limit = limit(('max_model_len', 'context_length', 'context_window', 'max_context_length'))
            except (httpx.HTTPError, ValueError, TypeError, AttributeError, LLMError):
                pass

    def output_limit(self, usage):
        limit = self.settings.llm_max_output_tokens
        source = '서비스 설정 LLM_MAX_OUTPUT_TOKENS'
        if self.model_output_limit is not None and self.model_output_limit <= limit:
            limit, source = self.model_output_limit, '서버가 알린 모델 최대 출력'
        prompt = (usage or {}).get('prompt_tokens')
        if self.model_context_limit is not None and type(prompt) is int and prompt >= 0:
            available = max(0, self.model_context_limit-prompt)
            if available <= limit: limit, source = available, '서버 문맥 한도에서 실제 입력 토큰을 뺀 출력 여유'
        return limit, source

    def request(self, user, schema, max_tokens=None, *, task='LLM', attempt=0):
        self.detect()
        budget = self.budget(max_tokens or 0)
        token_retry = 0
        while True:
            started = time.monotonic()
            try:
                return self._post(user, schema, budget)
            except Truncated as exc:
                self.load_model_limits()
                limit, source = self.output_limit(getattr(exc, 'usage', None))
                next_budget = min(budget*2, limit)
                if next_budget <= budget:
                    error = OutputLimitExceeded(f'{exc} {source} {limit:,}토큰에 도달해 더 늘려 재시도할 수 없습니다. '
                                                '이 검토 범위는 미완료입니다. 검토 묶음을 줄이거나 모델·서버의 출력 한도를 확인하세요.')
                    error.usage = getattr(exc, 'usage', None)
                    raise error from None
                # Check the deadline before announcing another request.
                self.request_timeout()
                token_retry += 1
                message = (f'{task}: 출력 {budget:,}토큰에서 응답이 잘려 '
                           f'{next_budget:,}토큰으로 늘려 다시 요청합니다 (토큰 확장 재시도 {token_retry}).')
                self.log(task, attempt, time.monotonic()-started, None, phase='retry',
                         message=message, retry_reason=str(exc), usage=getattr(exc, 'usage', None),
                         output_budget=budget, next_output_budget=next_budget, token_retry=token_retry,
                         output_limit=limit, limit_source=source)
                self.progress('llm', message)
                self.log(task, attempt, 0.0, None, phase='start', message=message,
                         output_budget=next_budget, token_retry=token_retry)
                budget = next_budget

    def _post(self, user, schema, budget):
        """Return (content, usage). Thread-safe: no per-call state is kept on self."""
        timeout = self.http_timeout()
        think = {'off': False, 'on': True}.get(self.options.think, self.options.think)
        messages = [{'role': 'system', 'content': self.system}, {'role': 'user', 'content': user}]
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
                error_type = ResponseRejected if 400 <= response.status_code < 500 and response.status_code not in (408,429) else LLMError
                raise error_type(f'LLM HTTP {response.status_code}: 서버가 출력 예산 {budget:,}토큰의 요청을 거부했습니다. '
                                 '모델·서버의 입력 및 출력 한도, 인증과 설정을 확인하세요.')
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > 8*1024**2: raise LLMError('모델 응답 크기 제한을 초과했습니다.')
        value = json.loads(data)
        if self.backend == 'ollama':
            usage = {'prompt_tokens': value.get('prompt_eval_count', 0), 'completion_tokens': value.get('eval_count', 0)}
            if value.get('done_reason') == 'length':
                error = Truncated(f"응답이 출력 {usage['completion_tokens'] or '?'}/{budget} 토큰에서 잘렸습니다.")
                error.usage = usage
                raise error
            return value['message']['content'], usage
        choice = value['choices'][0]
        if choice.get('finish_reason') == 'content_filter':
            raise ResponseRejected('서버의 콘텐츠 필터가 응답을 중단했습니다. 출력 토큰을 늘려 재시도하지 않습니다.')
        if choice.get('finish_reason') == 'length':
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

    def ask(self, task, user, schema, expected_ids=None,max_tokens=None, *, validator=None):
        # The review mode changes which requests are made, not their answers; keep it out of the cache key.
        raw = json.dumps([self.settings.llm_server, self.options.model_dump(exclude={'mode'}), task, self.system, user, schema,max_tokens], ensure_ascii=False)
        key = hashlib.sha256(raw.encode()).hexdigest()
        with self.lock:
            cached = self.cache.get(key)
        if cached is not None:
            try:
                value = self.validate(cached, schema, expected_ids)
                if validator: validator(value)
                with self.lock: self.cached += 1
                self.log(task, 0, 0.0, None, cached=True, prompt_chars=len(user))
                return value
            except (ValueError, jsonschema.ValidationError):
                with self.lock: self.cache.pop(key, None)
        last = ''
        request_user = user
        for attempt in range(self.settings.llm_retries+1):
            start = time.monotonic()
            usage = None
            try:
                self.request_timeout()  # raises DeadlineExceeded before a call is counted
                with self.lock: self.calls += 1
                message = f'{task} 응답 대기 중'+(f' (응답 재시도 {attempt}/{self.settings.llm_retries})' if attempt else '')
                self.progress('llm', message)
                self.log(task, attempt, 0.0, None, phase='start', prompt_chars=len(request_user),
                         message=message, output_budget=self.budget(max_tokens or 0))
                content, usage = self.request(request_user, schema, max_tokens, task=task, attempt=attempt)
                value = self.validate(json.loads(content), schema, expected_ids)
                if validator: validator(value)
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
                last = str(exc)[:1200].replace(self.settings.llm_api_key, '[redacted]') if self.settings.llm_api_key else str(exc)[:1200]
                # A timeout caused by the fast-review deadline is the deadline, not a model failure.
                left = self.remaining()
                if left is not None and left < MIN_REQUEST_SECONDS:
                    self.log(task, attempt, time.monotonic()-start, last, prompt_chars=len(request_user), usage=usage)
                    raise DeadlineExceeded() from None
                retry = attempt < self.settings.llm_retries and not isinstance(exc, (OutputLimitExceeded, ResponseRejected)) and not self.unavailable
                message = (f'{task}: {last} 응답을 다시 요청합니다 '
                           f'(응답 재시도 {attempt+1}/{self.settings.llm_retries}).' if retry else
                           f'{task}: {last} 자동 재시도를 종료합니다. 이 검토 범위는 미완료입니다.')
                self.log(task, attempt, time.monotonic()-start, last, prompt_chars=len(request_user),
                         usage=usage, message=message, will_retry=retry)
                self.progress('llm', message)
                if not retry: break
                if isinstance(exc, CandidateIDsMismatch) and expected_ids is not None:
                    request_user = user+'\n이전 응답의 항목 ID가 올바르지 않습니다. '+last+'\n다음 ID를 각각 정확히 한 번씩 답하세요: '+json.dumps(expected_ids, ensure_ascii=False)
                elif validator and isinstance(exc, ValueError):
                    request_user = user+'\n이전 응답 검증에 실패했습니다: '+last+'\n지적과 주요 인용은 반드시 원문의 연속된 문구를 그대로 사용해 다시 답하세요.'
        with self.lock: self.failed += 1
        raise LLMError(f'{task}: 유효한 전체 응답을 받지 못했습니다. {last}')

    def log(self, task, attempt, seconds, error, **extra):
        from .timestamps import event_stamp
        record = {**event_stamp(), 'task': task, 'attempt': attempt,
                  'seconds': round(seconds, 2), 'error': error, 'model': self.options.model}
        record.update({k: v for k, v in extra.items() if v is not None})
        with self.lock, (self.work/'llm-log.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False)+'\n')
        if self.journal:
            self.journal.emit('llm', **record)

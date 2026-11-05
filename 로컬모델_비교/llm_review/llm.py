# -*- coding: utf-8 -*-
"""LLM 호출: JSON 스키마를 강제한 채팅 한 번 = 판단 한 번.

서버 종류(backend)
  ollama  Ollama 고유 API(/api/chat, /api/tags, /api/ps)
  openai  OpenAI 호환 API(/v1/chat/completions, /v1/models) — vLLM, SGLang 등
  auto    /api/tags가 되면 ollama, 아니면 /v1/models가 되면 openai
API 키가 필요한 서버(vLLM --api-key 등)는 환경변수 LLM_API_KEY로 준다.

생각(think, effort)
  off   생각 끄기(빠름)          on   생각 켜기, 단계는 모델 기본값
  minimal·low·medium·high·xhigh·max   단계 지정. 받는 값은 모델마다 다르다
        (예: qwen3.8은 low·medium·xhigh만, 그 밖은 서버가 400으로 거부하고 허용 값을 알려 준다)
  ollama는 think에 true/false 또는 단계 이름을, OpenAI 호환은 chat_template_kwargs.enable_thinking과
  reasoning_effort를 보낸다. 생각 토큰도 출력 상한에 들어가므로 단계에 따라 상한을 늘린다.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

BACKENDS = ("auto", "ollama", "openai")
EFFORTS = ("off", "on", "minimal", "low", "medium", "high", "xhigh", "max")
# 생각 단계별 출력 상한(생각 토큰 포함)
# (실측: deepseek-v4.1-flash max는 입력 1,900토큰짜리 판단 하나에 생각만 14,000토큰, 4분)
_BUDGET = {False: 1500, True: 8000, "minimal": 4000, "low": 4000, "medium": 8000,
           "high": 16000, "xhigh": 32000, "max": 32000}


def norm_think(v):
    """False·'off' → False, True·'on' → True(모델 기본 단계), 그 밖은 단계 이름.

    예전 캐시 키와 맞도록 끄기·켜기는 bool로 둔다.
    """
    if v in (None, False, "", "off", "false", "0"):
        return False
    if v in (True, "on", "true", "1"):
        return True
    return str(v).strip().lower()


class LLMError(RuntimeError):
    pass


def salvage(content):
    """'{"findings": [ {...}, {...}, {...잘림' 꼴에서 끝까지 닫힌 항목만 살린다."""
    m = re.match(r'\s*\{\s*"(\w+)"\s*:\s*\[', content or "")
    if not m:
        return None
    key, body = m.group(1), content[m.end():]
    items, depth, start, in_str, esc = [], 0, None, False, False
    for i, ch in enumerate(body):
        if in_str:
            esc = (ch == "\\") and not esc
            if ch == '"' and not esc:
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    items.append(json.loads(body[start:i + 1]))
                except ValueError:
                    pass
                start = None
        elif ch == "]" and depth == 0:
            start = None
            break
    if start is not None:   # 마지막 항목이 닫히지 않고 공백만 이어진 경우: 닫아 보고 되면 살린다
        try:
            items.append(json.loads(body[start:].rstrip(" \n\r\t,") + "}"))
        except ValueError:
            pass
    # 같은 항목이 반복되면 한 번만
    uniq = []
    for it in items:
        if it not in uniq:
            uniq.append(it)
    return {key: uniq}


# ── 서버 주소·종류 ─────────────────────────────────────────────────────────
def base_url(server):
    """'http://host:8000/v1/' 처럼 /v1까지 붙여 줘도 받아 준다."""
    s = (server or "").strip().rstrip("/")
    return s[:-3] if s.endswith("/v1") else s


def _headers(api_key=None):
    h = {"Content-Type": "application/json; charset=utf-8"}
    key = api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")
    if key:
        h["Authorization"] = "Bearer " + key
    return h


def _get(url, timeout, api_key=None):
    req = urllib.request.Request(url, headers=_headers(api_key))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _http_detail(e):
    """HTTP 오류면 서버가 돌려준 설명(예: 문맥 길이 초과)까지 붙인다."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            return f"{e} {e.read().decode('utf-8', 'replace')[:500]}"
        except Exception:
            pass
    return str(e)


def detect(server, timeout=8, api_key=None):
    """서버 종류를 알아낸다. 둘 다 안 되면 LLMError."""
    base, errs = base_url(server), []
    try:
        if "models" in _get(base + "/api/tags", timeout, api_key):
            return "ollama"
    except Exception as ex:
        errs.append(f"/api/tags: {_http_detail(ex)}")
    try:
        if "data" in _get(base + "/v1/models", timeout, api_key):
            return "openai"
    except Exception as ex:
        errs.append(f"/v1/models: {_http_detail(ex)}")
    raise LLMError("서버 종류를 알 수 없습니다 — " + " / ".join(errs))


def list_models(server, backend="auto", timeout=8, api_key=None):
    """화면용 모델 목록. 서버가 꺼져 있어도 예외 대신 error 칸을 채워 돌려준다."""
    base = base_url(server)
    out = {"server": base, "backend": backend, "detected": backend == "auto", "models": [], "loaded": []}
    try:
        if backend == "auto":
            backend = out["backend"] = detect(base, timeout, api_key)
        if backend == "ollama":
            tags = _get(base + "/api/tags", timeout, api_key)
            out["models"] = [{"name": m["name"], "gb": round(m.get("size", 0) / 2 ** 30, 1),
                              "params": (m.get("details") or {}).get("parameter_size", "")}
                             for m in tags.get("models", [])]
            ps = _get(base + "/api/ps", timeout, api_key)
            out["loaded"] = [{"name": m["name"], "ctx": m.get("context_length")} for m in ps.get("models", [])]
        else:
            # vLLM·SGLang은 띄울 때 올린 모델만 내놓으므로 목록 = 메모리에 올라간 모델
            data = _get(base + "/v1/models", timeout, api_key).get("data", [])
            out["models"] = [{"name": m["id"], "gb": None, "params": ""} for m in data]
            # 문맥 길이: vLLM·SGLang은 max_model_len, LiteLLM 프록시는 max_input_tokens, llama.cpp는 meta.n_ctx
            out["loaded"] = [{"name": m["id"], "ctx": m.get("max_model_len") or m.get("max_input_tokens")
                              or (m.get("meta") or {}).get("n_ctx")}
                             for m in data]
    except Exception as ex:
        out["error"] = _http_detail(ex)
    return out


# ── 호출기 ────────────────────────────────────────────────────────────────
class LLM:
    def __init__(self, server, model, think=False, timeout=None, log_path=None, cache_path=None, max_tokens=None,
                 backend="ollama", api_key=None):
        self.server = base_url(server)
        self.model = model
        self.think = norm_think(think)
        # 생각을 켜면 한 번에 오래 걸리므로 기다리는 시간도 늘린다
        self.timeout = timeout or (300 if self.think is False else 1800 if self.think in ("xhigh", "max") else 900)
        self.backend = detect(self.server, api_key=api_key) if backend == "auto" else backend
        self.api_key = api_key
        # JSON 형식을 강제하면 모델이 공백·반복을 끝없이 만들 때가 있어 출력 길이에 상한을 둔다
        self.max_tokens = max_tokens or _BUDGET.get(self.think, 12000)
        self.log_path = log_path
        self.calls = 0
        self.cached = 0
        self.failed = 0           # 재시도까지 실패해 답을 못 받은 판단 수
        self.hook = None          # 호출마다 불리는 콜백(진행 화면용)
        self.seconds = 0.0
        # 같은 질문의 답을 저장해 두어, 중간에 끊겨도 다시 실행하면 이어서 한다
        self.cache_path = cache_path
        self.cache = {}
        if cache_path:
            if os.path.exists(cache_path):
                for line in open(cache_path, encoding="utf-8"):
                    try:
                        rec = json.loads(line)
                        self.cache[rec["key"]] = rec["obj"]
                    except (ValueError, KeyError):
                        pass

    def _key(self, task, system, user, schema):
        import hashlib
        parts = [self.model, self.think, task, system, user, schema]
        if self.backend != "ollama":   # 예전 Ollama 캐시는 그대로 맞도록 ollama일 때는 키를 바꾸지 않는다
            parts.append(self.backend)
        raw = json.dumps(parts, ensure_ascii=False)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _post(self, path, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.server + path, data=data, headers=_headers(self.api_key))
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def _chat(self, messages, schema):
        """(본문, 입력 토큰, 출력 토큰, 생각 토큰, 원래 응답). 출력 토큰은 생각 토큰을 포함한다."""
        if self.backend == "ollama":
            body = {"model": self.model, "stream": False, "think": self.think, "format": schema,
                    "messages": messages,
                    "options": {"temperature": 0, "num_predict": self.max_tokens, "repeat_penalty": 1.1}}
            resp = self._post("/api/chat", body)
            msg = resp.get("message") or {}
            # Ollama는 생각 토큰 수를 따로 주지 않으므로 생각 글자 수로 대신 표시한다
            return (msg.get("content", ""), resp.get("prompt_eval_count"), resp.get("eval_count"),
                    len(msg.get("thinking") or "") or None, resp)
        # OpenAI 호환(vLLM·SGLang): response_format으로 스키마 강제, 생각 켜고 끄기는 채팅 템플릿 인자로,
        # 단계는 reasoning_effort로(LiteLLM 프록시는 이것을 각 모델 방식으로 바꿔 준다)
        body = {"model": self.model, "stream": False, "messages": messages,
                "temperature": 0, "max_tokens": self.max_tokens, "repetition_penalty": 1.1,
                "response_format": {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}},
                "chat_template_kwargs": {"enable_thinking": self.think is not False}}
        if isinstance(self.think, str):
            body["reasoning_effort"] = self.think
        resp = self._post("/v1/chat/completions", body)
        content = ((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if "</think>" in content:   # 추론 파서 없이 띄운 서버면 생각이 본문에 섞여 온다
            content = content.split("</think>", 1)[1]
        usage = resp.get("usage") or {}
        think_tokens = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        return content, usage.get("prompt_tokens"), usage.get("completion_tokens"), think_tokens, resp

    def chat_json(self, task, system, user, schema, retries=1):
        """스키마에 맞는 JSON 객체를 돌려준다. 형식이 깨지면 한 번 더 묻는다."""
        key = self._key(task, system, user, schema)
        if key in self.cache:
            self.cached += 1
            if self.hook:
                self.hook({"task": task, "cached": True, "sec": 0})
            return self.cache[key]
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_err = None
        for attempt in range(retries + 1):
            t0 = time.time()
            if self.hook:   # 답을 기다리는 동안에도 화면이 '판단 중'을 보여 주도록
                self.hook({"task": task, "phase": "start", "attempt": attempt, "cap": self.max_tokens})
            try:
                content, tin, tout, tthink, resp = self._chat(messages, schema)
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_err = _http_detail(e)
                self._log(task, attempt, time.time() - t0, user, None, f"HTTP 오류: {last_err}")
                continue
            dt = time.time() - t0
            self.calls += 1
            self.seconds += dt
            try:
                obj = json.loads(content)
                self._log(task, attempt, dt, user, content, None, tin, tout, tthink)
                if self.cache_path:
                    self.cache[key] = obj
                    with open(self.cache_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"key": key, "task": task, "obj": obj}, ensure_ascii=False) + "\n")
                if self.hook:
                    self.hook({"task": task, "cached": False, "sec": round(dt, 1), "tin": tin, "tout": tout,
                               "tthink": tthink, "cap": self.max_tokens})
                return obj
            except json.JSONDecodeError as e:
                last_err = e
                self._log(task, attempt, dt, user, content, f"JSON 오류: {e}", tin, tout, tthink)
                obj = salvage(content)
                if obj is not None:   # 출력 상한에 걸려 끝이 잘린 경우: 온전히 닫힌 항목까지만 쓴다
                    return obj
                messages = messages + [{"role": "assistant", "content": content},
                                       {"role": "user", "content": "형식이 잘못되었습니다. 지정한 JSON 형식으로만 다시 답하세요."}]
        self.failed += 1
        raise LLMError(f"{task}: {last_err}")

    def probe(self):
        """모델 이름·생각 단계·API 키를 서버가 받아들이는지 짧은 질문 하나로 확인한다(저장하지 않음).

        검토기는 판단 하나가 실패해도 다음으로 넘어가므로, 설정이 틀리면 모든 판단이 실패한 채
        '완료'가 될 수 있다. 시작 전에 막는다.
        """
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
        try:
            self._chat([{"role": "user", "content": '{"ok": true} 로만 답하세요.'}], schema)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise LLMError(_http_detail(e))

    def _log(self, task, attempt, dt, prompt, content, error, tin=None, tout=None, tthink=None):
        if not self.log_path:
            return
        rec = {"task": task, "attempt": attempt, "sec": round(dt, 1), "prompt_chars": len(prompt),
               "prompt_tokens": tin, "output_tokens": tout, "think_tokens": tthink, "think": self.think,
               "error": error, "response": (content or "")[:6000]}
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


Ollama = LLM   # 예전 이름

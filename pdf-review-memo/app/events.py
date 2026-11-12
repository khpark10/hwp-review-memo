"""작업 진행 기록.

작업 폴더의 events.jsonl에 한 줄씩 JSON을 덧붙이고, 웹 화면은 이 파일을
읽어 상세 진행(단계·LLM 호출·발견 의견)을 보여 준다. 진행률 자체는
SQLite의 jobs 행이 기준이고, 이 파일은 그 사이에 무슨 일이 있었는지를 남긴다.
"""
import json
import threading
import time
from pathlib import Path
from .timestamps import display_event, event_stamp


class EventLog:
    def __init__(self, path: Path):
        self.path = path
        self.seq = 0
        self.started = time.monotonic()
        self._stream = path.open('a', encoding='utf-8')
        # LLM requests run in parallel threads; keep seq numbers and lines intact.
        self._lock = threading.Lock()

    def emit(self, event, **fields):
        with self._lock:
            self.seq += 1
            record = {'seq': self.seq, 'kind': event, **event_stamp(),
                      'elapsed': round(time.monotonic() - self.started, 1)}
            record.update(fields)
            self._stream.write(json.dumps(record, ensure_ascii=False) + '\n')
            self._stream.flush()
        return record

    def close(self):
        try:
            self._stream.close()
        except OSError:
            pass


def read_events(path: Path, since: int = 0, limit: int = 2000, legacy_timezone: str = 'UTC'):
    """events.jsonl에서 since보다 큰 seq의 기록만 읽는다."""
    if not path.is_file():
        return []
    events = []
    try:
        with path.open('r', encoding='utf-8', errors='replace') as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get('seq', 0) > since:
                    events.append(display_event(record, legacy_timezone))
                    if len(events) >= limit:
                        break
    except OSError:
        return []
    return events


def summarize(events):
    """LLM 호출·발견 수 같은 누적 값을 이벤트 목록에서 다시 계산한다."""
    llm = {'calls': 0, 'cached': 0, 'failed': 0, 'retries': 0, 'seconds': 0.0,
           'prompt_tokens': 0, 'completion_tokens': 0, 'reasoning_tokens': 0}
    findings = 0
    waiting = None
    stages = []
    for event in events:
        kind = event.get('kind')
        if kind == 'llm' and event.get('phase') == 'start':
            waiting = {'task': event.get('task'), 'attempt': event.get('attempt', 0)}
        elif kind == 'llm':
            retrying = event.get('phase') == 'retry'
            if retrying:
                llm['retries'] += 1
            else:
                waiting = None
            if retrying:
                pass
            elif event.get('cached'):
                llm['cached'] += 1
            elif event.get('error'):
                llm['failed'] += 1
            else:
                llm['calls'] += 1
            # A completed logical request already includes its token retries' elapsed time.
            if not retrying: llm['seconds'] += event.get('seconds') or 0
            usage = event.get('usage') or {}
            llm['prompt_tokens'] += usage.get('prompt_tokens') or 0
            llm['completion_tokens'] += usage.get('completion_tokens') or 0
            details = usage.get('completion_tokens_details') or {}
            llm['reasoning_tokens'] += details.get('reasoning_tokens') or 0
        elif kind == 'findings':
            findings += event.get('count') or 0
        elif kind == 'stage':
            stages.append({'stage': event.get('stage'), 'message': event.get('message')})
    llm['average'] = round(llm['seconds'] / llm['calls'], 1) if llm['calls'] else None
    return {'llm': llm, 'findings': findings, 'waiting': waiting, 'stages': stages[-12:]}

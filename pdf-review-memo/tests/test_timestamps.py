from datetime import datetime, timezone
import json
import os
import time

import pytest

from app.events import EventLog, read_events
from app.timestamps import display_event, event_stamp
from app.llm import LLMClient
from app.config import ReviewOptions, Settings
from app.main import create_app
from fastapi.testclient import TestClient


def test_new_timestamp_includes_date_kst_offset_and_absolute_instant():
    stamp=event_stamp(datetime(2026,11,12,1,2,3,tzinfo=timezone.utc))
    assert stamp['at']=='2026-11-12T10:02:03+09:00'
    assert stamp['timestamp']==1794445323
    assert stamp['timezone']=='Asia/Seoul'
    midnight=event_stamp(datetime(2026,11,12,18,2,3,tzinfo=timezone.utc))
    assert midnight['at']=='2026-11-13T03:02:03+09:00'
    boundary=event_stamp(datetime(2026,11,12,14,59,59,999900,tzinfo=timezone.utc))
    assert display_event(boundary)['at']=='2026-11-12T23:59:59+09:00'


@pytest.mark.parametrize('system_tz',['UTC','Asia/Seoul','America/Los_Angeles'])
def test_event_and_llm_logs_are_korean_time_independent_of_process_timezone(tmp_path,monkeypatch,system_tz):
    original=os.environ.get('TZ')
    monkeypatch.setenv('TZ',system_tz)
    if hasattr(time,'tzset'): time.tzset()
    try:
        journal=EventLog(tmp_path/'events.jsonl')
        event=journal.emit('stage',stage='llm')
        settings=Settings(_env_file=None,testing=True)
        client=LLMClient(settings,ReviewOptions(model='test'),tmp_path,journal=journal)
        client.log('text',0,1.25,None)
        journal.close()
        logs=[event,json.loads((tmp_path/'llm-log.jsonl').read_text())]
        for log in logs:
            assert log['at'].endswith('+09:00')
            assert abs(datetime.fromisoformat(log['at']).timestamp()-time.time())<2
        assert logs[1]['seconds']==1.25
    finally:
        if original is None: os.environ.pop('TZ',None)
        else: os.environ['TZ']=original
        if hasattr(time,'tzset'): time.tzset()


def test_legacy_utc_conversion_preserves_original_file_and_durations(tmp_path):
    path=tmp_path/'events.jsonl'
    original={'seq':1,'kind':'llm','at':'23:59:59','elapsed':123.4,'seconds':98.7}
    path.write_text(json.dumps(original)+'\n','utf-8');before=path.read_bytes()
    event=read_events(path)[0]
    assert event['at']=='08:59:59' and event['at_original']=='23:59:59'
    assert event['source_timezone']=='UTC' and event['timezone']=='Asia/Seoul'
    assert not event['date_known'] and 'timestamp' not in event
    assert event['elapsed']==123.4 and event['seconds']==98.7
    assert path.read_bytes()==before
    assert read_events(path,legacy_timezone='Asia/Seoul')[0]['at']=='23:59:59'
    assert original['at']=='23:59:59'


def test_new_absolute_timestamp_is_not_converted_twice():
    stamp=event_stamp(datetime(2026,11,12,1,2,3,tzinfo=timezone.utc))
    assert display_event(display_event(stamp))==stamp


def test_events_api_displays_legacy_times_in_kst_without_touching_storage(tmp_path):
    settings=Settings(_env_file=None,data_dir=tmp_path,testing=True,app_password='timezone-test',legacy_log_timezone='UTC')
    app=create_app(settings)
    with TestClient(app) as client:
        assert client.post('/api/session',json={'username':'admin','password':'timezone-test'}).status_code==200
        owner=client.get('/api/config').json()['user']['id']
        job_id='c'*32;store=app.state.store
        store.create(job_id,owner,'sample.hwpx','hwpx',{})
        store.directory(job_id).mkdir()
        path=store.directory(job_id)/'events.jsonl'
        path.write_text(json.dumps({'seq':1,'kind':'stage','at':'01:02:03','elapsed':1})+'\n','utf-8')
        before=path.read_bytes()
        event=client.get('/api/jobs/'+job_id+'/events').json()['events'][0]
        assert event['at']=='10:02:03' and event['source_timezone']=='UTC'
        assert path.read_bytes()==before

"""Unambiguous wall-clock timestamps; duration measurements stay monotonic."""
from datetime import datetime, timedelta, timezone
import re

KST = timezone(timedelta(hours=9), 'KST')


def event_stamp(instant=None):
    instant = (instant or datetime.now(timezone.utc)).astimezone(KST)
    return {'at': instant.isoformat(timespec='seconds'),
            'timestamp': instant.timestamp(), 'timezone': 'Asia/Seoul'}


def display_event(record, legacy_timezone='UTC'):
    """Normalize API output without rewriting saved logs or inventing old dates."""
    record = dict(record)
    at = record.get('at', '')
    if isinstance(record.get('timestamp'), (int, float)):
        try:
            record['at'] = datetime.fromtimestamp(record['timestamp'], KST).isoformat(timespec='seconds')
            record['timezone'] = 'Asia/Seoul'
        except (ValueError, OverflowError, OSError):
            pass
    elif isinstance(at, str) and re.fullmatch(r'\d{2}:\d{2}:\d{2}', at):
        # Pre-upgrade Docker logs used UTC; Windows logs can select Asia/Seoul.
        source = KST if record.get('timezone', legacy_timezone) == 'Asia/Seoul' else timezone.utc
        try:
            original = datetime.strptime(at, '%H:%M:%S').replace(tzinfo=source)
        except ValueError:
            return record
        record['at_original'] = at
        record['source_timezone'] = record.get('timezone', legacy_timezone)
        record['at'] = original.astimezone(KST).strftime('%H:%M:%S')
        record['timezone'] = 'Asia/Seoul'
        record['date_known'] = False
    return record

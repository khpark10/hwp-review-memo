"""Resolve user-selected LLM connections without moving credentials to another server."""
import json
from pathlib import Path
import socket

from .config import LLMConnection, ReviewOptions, normalize_server


def local_host():
    if not Path('/.dockerenv').exists():
        return '127.0.0.1'
    try:
        # Use an IP literal: local servers such as Strata may only allow known
        # Host names while explicitly supporting direct IP connections.
        return socket.gethostbyname('host.docker.internal')
    except OSError:
        return 'host.docker.internal'


def defaults(settings):
    return dict(server=normalize_server(settings.llm_server), model=settings.llm_model,
                backend=settings.llm_backend, think=settings.llm_think,
                keep_medium=settings.keep_medium, chunk_lines=settings.chunk_lines,
                mode=settings.review_mode, api_key=settings.llm_api_key)


def resolve(settings, saved, selected: LLMConnection):
    if selected.clear_api_key:
        key = ''
    elif selected.api_key and selected.api_key.get_secret_value().strip():
        key = selected.api_key.get_secret_value().strip()
    elif saved and selected.server == saved['server']:
        key = saved['api_key']
    elif selected.server == normalize_server(settings.llm_server):
        key = settings.llm_api_key
    else:
        key = ''
    return dict(server=selected.server, backend=selected.backend, api_key=key)


def public(preferences):
    return {key: value for key, value in preferences.items() if key != 'api_key'} | {
        'has_api_key': bool(preferences.get('api_key'))}


def review_options(preferences):
    return {key: value for key, value in preferences.items() if key in ReviewOptions.model_fields}


def snapshot(directory, connection):
    path = directory / 'llm-connection.json'
    with path.open('x', encoding='utf-8') as stream:
        path.chmod(0o600)
        json.dump(connection, stream, ensure_ascii=False)

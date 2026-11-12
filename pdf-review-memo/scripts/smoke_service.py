"""Verify a running container using its generated password and synthetic HWPX.

Run inside the service: python scripts/smoke_service.py --output /tmp/service-smoke
No credentials or document contents are printed.
"""
import argparse
import json
import os
from pathlib import Path
import time

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=Path('/tmp/service-smoke'))
    parser.add_argument('--timeout', type=int, default=600)
    args = parser.parse_args()
    # A password changed in the web UI is stored only as a hash; pass it as SMOKE_PASSWORD.
    password = next((value.strip() for value in (os.environ.get(name, '') for name in
                     ('SMOKE_PASSWORD', 'APP_PASSWORD', 'APP_DEFAULT_PASSWORD')) if value.strip()), '')
    args.output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1] / 'examples/sample.hwpx'
    started = time.monotonic()
    with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as client:
        health = client.get('/api/health')
        health.raise_for_status()
        assert health.json()['converter'] == 'libreoffice', health.text
        assert health.json()['converter_available'], health.text
        response = client.post('/api/session', json={'username': os.environ.get('SMOKE_USERNAME', 'admin'), 'password': password})
        response.raise_for_status()
        assert client.cookies, 'Login did not set a session cookie'
        response = client.get('/api/models')
        response.raise_for_status()
        model_list = response.json()
        print(json.dumps({'health': health.json(), 'models': model_list}, ensure_ascii=False), flush=True)
        config = client.get('/api/config').json()
        assert config['llm_model'] in model_list.get('models', []), 'Configured LLM is unavailable'
        response = client.post('/api/jobs', files={'file': ('docker-smoke.hwpx', source.read_bytes())})
        response.raise_for_status()
        job_id = response.json()['id']
        last = None
        while time.monotonic() - started < args.timeout:
            response = client.get('/api/jobs/' + job_id)
            response.raise_for_status()
            job = response.json()
            state = (job['status'], job['stage'])
            if state != last:
                print(json.dumps({'job_id': job_id, 'status': state[0], 'stage': state[1]}, ensure_ascii=False), flush=True)
                last = state
            if job['status'] in ('done', 'partial', 'failed', 'cancelled', 'interrupted'):
                break
            time.sleep(2)
        else:
            client.post('/api/jobs/' + job_id + '/cancel').raise_for_status()
            raise RuntimeError('Smoke test timed out; cancellation requested')
        (args.output / 'job.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
        assert job['status'] in ('done', 'partial'), job.get('error', job['status'])
        for name, filename in [('pdf', 'review.pdf'), ('json', 'result.json'), ('original', 'source.pdf')]:
            response = client.get(f'/api/jobs/{job_id}/files/{name}')
            response.raise_for_status()
            if name != 'json':
                assert response.content.startswith(b'%PDF'), filename
            (args.output / filename).write_bytes(response.content)
        report = json.loads((args.output / 'result.json').read_text(encoding='utf-8'))
        summary = {'job_id': job_id, 'status': job['status'], 'seconds': round(time.monotonic()-started, 2),
                   'findings': len(report['findings']), 'coverage': report['coverage'],
                   'llm': report['llm'], 'warnings': report['warnings'],
                   'review_pdf_bytes': (args.output / 'review.pdf').stat().st_size}
        (args.output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        assert job['status'] == 'done', 'Pipeline produced a partial review; inspect summary.json'


if __name__ == '__main__':
    main()

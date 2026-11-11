"""화면 맨 아래에 보여 줄 코드 버전: 커밋, 커밋 시각, 이미지 빌드 시각.

Docker 이미지는 빌드 인수(SOURCE_REVISION·SOURCE_DATE·BUILD_TIME)를 환경 변수
APP_SOURCE_REVISION·APP_SOURCE_DATE·APP_BUILD_TIME으로 받아 둔다. 저장소에서 바로
실행할 때(미리보기·Windows 서비스)는 git에서 읽고, 커밋하지 않은 수정이 있으면 표시한다.
"""
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version as package_version
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
UNSET = ('', 'unknown', 'offline')


def _git(*args):
    try:
        done = subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True,
                              timeout=3, encoding='utf-8')
    except (OSError, subprocess.SubprocessError):
        return ''
    return done.stdout.strip() if done.returncode == 0 else ''


@lru_cache(maxsize=1)
def version_info():
    try:
        app_version = package_version('pdf-review-memo')
    except PackageNotFoundError:
        app_version = '0.1.0'
    revision = os.environ.get('APP_SOURCE_REVISION', '').strip()
    commit_date = os.environ.get('APP_SOURCE_DATE', '').strip()
    build_time = os.environ.get('APP_BUILD_TIME', '').strip()
    dirty = revision.endswith('-dirty')
    revision = revision.removesuffix('-dirty')
    source = 'image'
    if revision in UNSET:
        line = _git('log', '-1', '--format=%h|%cI')
        if line:
            revision, commit_date = line.split('|', 1)
            # 이 서비스 폴더에 커밋하지 않은 수정이 있으면 그 커밋과 코드가 다르다
            dirty = bool(_git('status', '--porcelain', '--', '.'))
            source = 'git'
        else:
            revision, source = '', 'unknown'
    return {'version': app_version, 'revision': revision, 'commit_date': commit_date,
            'build_time': build_time, 'dirty': dirty, 'source': source}

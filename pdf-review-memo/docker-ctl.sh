#!/usr/bin/env bash
# PDF Review Memo Docker 컨테이너 제어 (Linux / macOS).
#
#   ./docker-ctl.sh start       켜기 (코드 변경 반영, 오프라인 재빌드)
#   ./docker-ctl.sh stop        끄기 (데이터 유지)
#   ./docker-ctl.sh restart     재시작
#   ./docker-ctl.sh rebuild     오프라인 재빌드 후 재시작
#   ./docker-ctl.sh build-full  전체 빌드 (인터넷 필요: apt, LibreOffice, H2Orestart)
#   ./docker-ctl.sh password    접근 비밀번호 확인
#   ./docker-ctl.sh logs        로그 따라가기
#   ./docker-ctl.sh status      상태와 주소
#   ./docker-ctl.sh doctor      환경 진단
#   ./docker-ctl.sh shell       컨테이너 셸
#   ./docker-ctl.sh nuke        컨테이너와 데이터 볼륨 삭제
#
# 환경 변수: PROJECT(기본 pdf-review), PORT(기본 8765)
set -euo pipefail

cd "$(dirname "$0")"

PROJECT="${PROJECT:-pdf-review}"
PORT="${PORT:-8765}"
OFFLINE=(-p "$PROJECT" -f compose.yaml -f compose.offline.yaml)
FULL=(-p "$PROJECT" -f compose.yaml -f compose.build.yaml)

die() { echo "오류: $*" >&2; exit 1; }

need_docker() {
    command -v docker >/dev/null || die "docker 명령이 없습니다."
    docker info >/dev/null 2>&1 || die "Docker 데몬에 연결할 수 없습니다."
}

build_info() {
    # 화면 맨 아래 버전 표시용(커밋·커밋 시각·빌드 시각). git이 없으면 건너뛴다.
    if rev=$(git rev-parse --short HEAD 2>/dev/null); then
        [ -n "$(git status --porcelain -- . 2>/dev/null)" ] && rev="$rev-dirty"
        export SOURCE_REVISION="$rev" SOURCE_DATE="$(git log -1 --format=%cI)"
    fi
    export BUILD_TIME="$(date -Iseconds)"
}

show_status() {
    echo
    echo "── PDF Review Memo ──────────────────────"
    docker ps --filter "name=pdf-review" --format '  {{.Names}}  {{.Status}}  {{.Ports}}' || true
    echo
    if curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" 2>/dev/null; then
        echo "  주소: http://127.0.0.1:$PORT/"
    else
        echo "  상태: 응답 없음"
    fi
    echo "─────────────────────────────────────────"
}

case "${1:-start}" in
    start|rebuild)
        need_docker
        build_info
        echo "오프라인 재빌드(기존 이미지 레이어 + 코드만 교체)"
        docker compose "${OFFLINE[@]}" up -d --build --wait --wait-timeout 300
        show_status
        ;;
    build-full)
        need_docker
        build_info
        echo "전체 빌드(인터넷 필요: apt, LibreOffice, H2Orestart)"
        docker compose "${FULL[@]}" up -d --build --wait --wait-timeout 900
        show_status
        ;;
    stop)
        need_docker
        docker compose "${OFFLINE[@]}" stop
        echo "정지했습니다. 문서와 비밀번호는 볼륨에 남아 있습니다."
        ;;
    restart)
        need_docker
        docker compose "${OFFLINE[@]}" restart
        sleep 3
        show_status
        ;;
    password)
        need_docker
        docker compose "${OFFLINE[@]}" exec -T review python scripts/show_password.py
        ;;
    logs)
        need_docker
        docker compose "${OFFLINE[@]}" logs -f --tail 80 review
        ;;
    status)
        need_docker
        show_status
        ;;
    doctor)
        need_docker
        docker compose "${OFFLINE[@]}" exec -T review python scripts/doctor.py
        ;;
    shell)
        need_docker
        docker compose "${OFFLINE[@]}" exec review sh
        ;;
    nuke)
        need_docker
        echo "컨테이너와 데이터 볼륨을 모두 삭제합니다. 업로드한 문서와 결과도 사라집니다."
        read -r -p "계속하려면 yes 를 입력하세요: " answer
        [ "$answer" = "yes" ] || { echo "취소했습니다."; exit 0; }
        docker compose "${OFFLINE[@]}" down -v
        echo "삭제했습니다."
        ;;
    *)
        sed -n '2,20p' "$0" | sed 's/^# \?//'
        exit 1
        ;;
esac

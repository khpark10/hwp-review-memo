# Docker만으로 실행하기 · Windows와 Linux

이미지에는 Python 서비스, LibreOffice Writer, Java, H2Orestart, 한국어 글꼴이 포함된다. 호스트에 Python, 한글 또는 LibreOffice를 설치하지 않는다. 현재 빌드 대상은 Linux x86-64이며 Windows x64 Docker Desktop의 Linux 컨테이너 모드에서도 같은 이미지를 쓴다.

## Windows 최초 실행: 이미지 묶음 다운로드

1. Docker Desktop을 설치하고 실행한다. WSL 2 기반 Linux 컨테이너 모드를 사용한다. Docker Compose 2.24 이상이 필요하다.
2. GitHub의 이 저장소 → Actions → **PDF Review Docker**의 성공한 실행을 연다.
3. `pdf-review-memo-docker-linux-amd64-...` 아티팩트를 내려받아 새 폴더에 압축을 푼다. 첫 빌드에는 이미지가 포함되며, 이후 필요하면 Run workflow에서 `export_image`를 켠다. 아티팩트 보관 기간은 3일이다.
4. 해당 폴더에서 PowerShell을 열어 실행한다.

```powershell
docker load --input .\pdf-review-memo-image.tar.gz
docker compose up -d
docker compose exec review python scripts/show_password.py
```

아이디 `admin`과 기존 접근 비밀번호(새 설치는 초기 비밀번호)로 **http://localhost:8765**에 로그인한 뒤 화면 위쪽의 **비밀번호 변경**에서 바꾼다. 바꾼 비밀번호는 데이터 볼륨에 해시로만 저장되므로 `show_password.py`로도 볼 수 없다. 잊었다면 `docker compose exec review python scripts/reset_password.py`로 초기 비밀번호로 되돌린다. 운영 문서와 바꾼 비밀번호는 이미지에 포함하지 않는다. PowerShell 실행 정책이 허용한다면 `./start.ps1`로 이미지 불러오기와 시작을 함께 처리할 수도 있다.

Docker 이미지 아카이브의 무결성은 Windows에서 다음으로 확인한다. 묶음의 SHA256SUMS와 같은 값이어야 한다.

```powershell
Get-FileHash .\pdf-review-memo-image.tar.gz -Algorithm SHA256
```

## 레지스트리에서 직접 받기

이미지는 저장소와 연결된 비공개 GHCR 패키지다. GitHub 사용자명과 `read:packages` 권한이 있는 classic PAT로 한 번 로그인한다. 토큰은 명령 인수에 적지 말고 로그인 프롬프트에 입력한다.

```powershell
docker login ghcr.io -u khpark10
docker compose pull
docker compose up -d
docker compose exec review python scripts/show_password.py
```

기본 이미지: `ghcr.io/khpark10/pdf-review-memo:latest`

Linux에서도 같은 compose 파일과 명령을 쓴다. 이미지 묶음을 내려받은 경우 `docker load --input pdf-review-memo-image.tar.gz`로 레지스트리 로그인 없이 불러올 수 있다.

## 설정과 내부 LLM 통신

Windows 호스트의 `.env`가 `CONVERTER=hwp-com`이어도 Docker에서는 `DOCKER_CONVERTER=libreoffice`를 기본으로 사용한다. 사용자 지정 Linux 변환기는 `DOCKER_CONVERTER=command`와 `CONVERTER_COMMAND`를 함께 설정한다.

기존 Windows 서비스와 나란히 시험하려면 다음 명령으로 localhost:8771에 실행한다. 기존 `.env`와 Windows COM 서비스는 변경하지 않는다.

```powershell
docker compose -p pdf-review-windows -f compose.yaml -f compose.build.yaml -f compose.windows.yaml up -d --build --wait
docker compose -p pdf-review-windows -f compose.yaml -f compose.build.yaml -f compose.windows.yaml exec review python scripts/show_password.py
```

기본 주소는 `http://192.168.136.220:4000`, 모델은 `deepseek-v4.1-flash`다. 컨테이너에서도 이 주소에 접근할 수 있어야 한다. VPN/사내 방화벽 정책은 호스트 브라우저와 Docker 컨테이너에 다르게 적용될 수 있다.

```powershell
docker compose exec review python scripts/doctor.py
```

이 명령은 LibreOffice, 한국어 글꼴, 데이터 디렉터리 쓰기와 내부 LLM 모델 목록 연결을 확인한다. API 키와 접근 비밀번호는 출력하지 않는다.

내부 LLM 연결 후 실행 중인 컨테이너의 로그인 → 합성 HWPX 업로드 → 실제 LibreOffice 변환 → LLM 검토 → PDF/JSON 다운로드를 시험할 수 있다. 실제 업무 문서는 사용하지 않는다.

```bash
docker compose exec review python scripts/smoke_service.py
```

결과는 컨테이너 `/tmp/service-smoke/`에 저장된다. 모델 연결 실패나 일부 검토 미완료는 종료 코드 1로 보고한다. 위 Windows 병행 구성에서는 같은 `-p` 및 `-f` 옵션을 `exec`에도 붙인다.

설정을 바꾸려면 `.env.example`을 `.env`로 복사해 수정한다. API 키가 필요한 서버라면 LLM_API_KEY를 넣고 `docker compose up -d`로 반영한다. Windows PC에서만 시험하려면 `BIND_HOST=127.0.0.1`로 지정한다. HTTPS 프록시에서 제공할 경우 `COOKIE_SECURE=true`를 사용한다.

```powershell
Copy-Item .env.example .env
# .env 편집 후
docker compose up -d
```

## 수정 내용을 새 Docker에 반영

서비스 코드를 수정해 main에 push하면 GitHub Actions가 다음 순서로 실행한다.

1. Linux 이미지 안에서 자동 시험.
2. 실제 LibreOffice + H2Orestart로 HWPX 변환, 로컬 시험 LLM 검토, PDF 다운로드 시험.
3. 실행 컨테이너의 시작·상태·생성 비밀번호 로그인 확인.
4. 성공한 이미지에 `latest`와 `sha-커밋앞12자리` 태그를 붙여 GHCR에 게시.

실패한 빌드는 latest를 갱신하지 않는다. 실행 중인 서버는 아래 명령으로 원하는 때 업데이트한다.

```powershell
docker compose pull
docker compose up -d
# 또는 ./update.ps1
```

업로드 문서·검토 결과·접근 비밀번호는 이미지 밖의 named volume에 남는다. 이전 이미지로 돌아가려면 `.env`의 PDF_REVIEW_IMAGE를 이전 성공 실행의 sha 태그로 지정하고 다시 pull/up한다. 서버에 자동 SSH 접속해 실행 컨테이너를 교체하는 단계는 포함하지 않는다.

소스를 직접 고쳐 로컬에서 시험할 때는 다음을 사용한다.

```powershell
docker compose -f compose.yaml -f compose.build.yaml up -d --build
```

컨테이너를 잠시 내릴 때는 `docker compose down`을 사용한다. 데이터까지 지우려는 경우에만 별도의 볼륨 삭제를 실행한다.

## 공식 안내

- Docker Desktop Windows: https://docs.docker.com/desktop/setup/install/windows-install/
- GitHub Container Registry: https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry
- 빌드 워크플로: 저장소 루트의 `.github/workflows/pdf-review-docker.yml`

## 도커 제어 스크립트

코드를 고친 뒤 8771 포트의 컨테이너에 반영하려면 아래 스크립트를 쓴다.

소스 폴더에서 `pdf-review-memo:local` 이미지가 이미 있다면 `./start.ps1 -Offline`으로도 같은 오프라인 재빌드 경로를 실행할 수 있다. 접속 주소는 **http://127.0.0.1:8771**이며 비밀번호는 `./docker-ctl.ps1 password`로 확인한다. 기본 `./start.ps1`은 배포용 GHCR 이미지를 사용하므로, `unauthorized` 오류가 나면 레지스트리에 로그인하거나 이 로컬 이미지 경로를 선택한다. `-LocalBuild`와 `-Offline`은 함께 사용하지 않는다.

`start.ps1`은 Docker 엔진이 응답하지 않으면 설치된 Docker Desktop을 시작하고 최대 120초 기다린다. 이미 실행 중인 Docker Desktop은 엔진 응답만 기다린다. 제한 시간 안에 준비되지 않으면 Docker Desktop의 상태와 `docker context ls`를 확인하도록 안내한다.

**Windows** (UTF-8 BOM으로 저장되어 있어 Windows PowerShell 5.1에서도 한글이 깨지지 않는다)

```powershell
.\docker-ctl.ps1 start       # 켜기 (코드 변경 반영)
.\docker-ctl.ps1 stop        # 끄기 (문서·비밀번호는 볼륨에 유지)
.\docker-ctl.ps1 restart     # 재시작
.\docker-ctl.ps1 rebuild     # 오프라인 재빌드 후 재시작
.\docker-ctl.ps1 build-full  # 인터넷이 될 때 전체 빌드
.\docker-ctl.ps1 password    # 접근 비밀번호 확인
.\docker-ctl.ps1 status      # 상태와 주소
.\docker-ctl.ps1 logs        # 로그 따라가기
.\docker-ctl.ps1 doctor      # 환경 진단
.\docker-ctl.ps1 nuke        # 컨테이너·데이터까지 삭제
```

**Linux**

```bash
./docker-ctl.sh start
./docker-ctl.sh stop
./docker-ctl.sh restart
./docker-ctl.sh rebuild
./docker-ctl.sh build-full
./docker-ctl.sh password
./docker-ctl.sh status
./docker-ctl.sh logs
./docker-ctl.sh doctor
./docker-ctl.sh nuke
```

### 오프라인 재빌드

이 PC는 외부 DNS가 막혀 있어 `docker compose build`가 `registry-1.docker.io`를 찾지 못한다. 그래서 `Dockerfile.offline`과 `compose.offline.yaml`을 추가했다. 이미 받아 둔 `pdf-review-memo:local` 이미지의 OS·LibreOffice·H2Orestart 레이어를 그대로 쓰고 `app/`, `scripts/`만 갈아 끼우므로 네트워크 없이 수십 초 만에 끝난다. `start`/`rebuild`가 기본으로 이 경로를 쓴다.

전체 빌드(`build-full`)는 `apt-get`과 GitHub의 H2Orestart를 받으므로 인터넷이 필요하다. 리눅스 서버에 처음 올릴 때는 이쪽을 쓴다.

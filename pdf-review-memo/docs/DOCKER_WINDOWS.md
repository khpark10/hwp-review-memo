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

마지막 명령이 보여주는 접근 비밀번호로 **http://localhost:8765**에 로그인한다. 비밀번호는 첫 실행 때 무작위로 생성되어 데이터 볼륨에 저장된다. 운영 문서와 접근 비밀번호는 이미지에 포함하지 않는다. PowerShell 실행 정책이 허용한다면 `./start.ps1`로 이미지 불러오기와 시작을 함께 처리할 수도 있다.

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

기본 주소는 `http://192.168.136.220:4000`, 모델은 `deepseek-v4.1-flash`다. 컨테이너에서도 이 주소에 접근할 수 있어야 한다. VPN/사내 방화벽 정책은 호스트 브라우저와 Docker 컨테이너에 다르게 적용될 수 있다.

```powershell
docker compose exec review python scripts/doctor.py
```

이 명령은 LibreOffice, 한국어 글꼴, 데이터 디렉터리 쓰기와 내부 LLM 모델 목록 연결을 확인한다. API 키와 접근 비밀번호는 출력하지 않는다.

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

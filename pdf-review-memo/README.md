# PDF Review Memo · 문서 검토실

Linux에서 HWP/HWPX를 업로드하고 내부 LLM으로 검토한 뒤, **원문 오른쪽에 의견이 항상 펼쳐진 PDF**를 받는 웹서비스다. 한글 설치나 COM을 사용하지 않는다. `llm_review`의 프롬프트와 순수 Python 규칙을 독립 프로젝트 안으로 옮겨 활용했다.

![업로드 화면](docs/ui_home.jpg)

## 빠른 시작: Windows / Linux Docker

Windows에서는 Docker Desktop의 **Linux 컨테이너**를 사용한다. 호스트에 Python, 한글, LibreOffice를 설치할 필요가 없다. 이미지에 LibreOffice, Java, H2Orestart v0.8.0과 한국어 글꼴을 포함한다. H2Orestart 다운로드는 고정 버전과 SHA-256으로 검증한다. Docker Compose 2.24 이상이 필요하다.

이 폴더에서 다음 명령을 실행한다. 비공개 이미지이므로 레지스트리 접근 권한이 있는 GitHub 계정으로 로그인한다.

```bash
docker login ghcr.io -u khpark10
docker compose pull
docker compose up -d
docker compose exec review python scripts/show_password.py
```

Windows 브라우저에서는 `http://localhost:8765`, Linux 서버에서는 `http://서버주소:8765`에 접속하고 **아이디 `admin`과 기존 접근 비밀번호**로 로그인한다. 새 설치의 초기 비밀번호는 `.env`의 `APP_PASSWORD` 또는 Docker 기본값이며 `docker compose exec review python scripts/show_password.py`로 확인한다. 초기·임시 비밀번호는 화면 위의 **비밀번호 변경**에서 바꾼다. `.env`는 서버 주소나 API 키를 바꿀 때 설정한다.

admin은 **사용자 관리**(`/admin`)에서 일반 계정을 생성하고 임시 비밀번호를 재설정하거나 계정을 비활성화할 수 있다. 일반 사용자는 자기 계정의 문서와 설정만 보며, 같은 아이디로 다른 브라우저에서 로그인해도 이전 기록이 나타난다. 비밀번호를 바꾸면 해당 계정의 다른 로그인 세션만 종료된다. 계정 비활성화나 비밀번호 재설정은 문서·결과를 삭제하지 않는다.

업그레이드 시 기존 접근 비밀번호의 해시를 admin으로 옮기고 기존 브라우저 기록을 admin에 연결한다. 원래 작업의 소유자 값과 파일은 바꾸지 않는다. admin은 사용자 관리에서 문서 이름을 확인하고 이전 브라우저 기록 묶음을 다른 계정에 이관할 수 있다. 이전 쿠키는 무효화되어 새 계정 로그인이 필요하다. 계정·해시·기록 연결은 모두 기존 `review-data` 볼륨의 SQLite DB에 저장된다. admin 비밀번호를 잊었다면 서버에서 `docker compose exec review python scripts/reset_password.py`로 admin만 초기 비밀번호로 되돌린다.

레지스트리 로그인 대신 GitHub Actions의 **Docker 이미지 설치 묶음**을 내려받아 `docker load`로 실행할 수도 있다. Windows 준비, 설치 묶음, 네트워크 점검은 [Docker 실행 안내](docs/DOCKER_WINDOWS.md)를 참고한다. PowerShell에서는 `./start.ps1`로 시작할 수 있다.

접속에는 계정 로그인이 필요하다. HTTPS 리버스 프록시를 사용할 때는 `COOKIE_SECURE=true`로 바꾼다. 같은 서버의 프록시 뒤에서는 `BIND_HOST=127.0.0.1`로 포트 노출을 제한할 수 있다. 서로 다른 사용자는 영구 계정 ID로 작업을 구분한다. 조직 계정/SSO 연동은 포함하지 않는다.

## 수정 → 시험 → 이미지 배포

저장소 루트의 `.github/workflows/pdf-review-docker.yml`이 이 폴더 변경을 감지한다. Linux Docker 안에서 자동 시험과 실제 LibreOffice 변환, 서비스 기동·로그인을 확인한 뒤 `ghcr.io/khpark10/pdf-review-memo:latest`와 `sha-커밋앞12자리` 이미지를 게시한다. 실패하면 이미지를 갱신하지 않는다. 저장소와 이미지는 비공개로 유지한다.

운영 PC에서는 다음 명령으로 새 이미지를 반영한다. Windows에서는 `./update.ps1`도 사용할 수 있다.

```bash
docker compose pull
docker compose up -d
```

GitHub Actions의 **Run workflow → export_image**를 선택하면 `docker load`용 이미지와 실행 파일을 묶은 설치 파일도 만든다. 설치 묶음의 보관 기간은 3일이다. 첫 실행에도 자동 생성한다. 서버로 자동 SSH 배포하지 않으며, 실행 중인 서비스 반영은 위 명령으로 수행한다.

소스를 직접 수정하면서 로컬에서 빌드하려면 다음 명령을 사용한다.

```bash
docker compose -f compose.yaml -f compose.build.yaml up -d --build
```

Windows에서는 `./start.ps1 -LocalBuild`, 갱신할 때는 `./update.ps1 -LocalBuild`를 사용할 수 있다.

## 기본 설정

| 설정 | 기본값 | 설명 |
| --- | --- | --- |
| `LLM_SERVER` | `http://192.168.136.220:4000` | 사용자가 지정한 내부 서버 |
| `LLM_MODEL` | `deepseek-v4.1-flash` | 검토 모델 |
| `LLM_BACKEND` | `auto` | Ollama → OpenAI 호환 순서로 감지 |
| `LLM_THINK` | `off` | 기존 llm_review와 같은 생각 단계 |
| `LLM_API_KEY` | 빈 값 | 인증이 필요한 프록시/서버의 키, 브라우저에 반환하지 않음 |
| `CHUNK_LINES` | `60` | 문장 검토 묶음, 경계 2줄 중첩 |
| `REVIEW_MODE` | `fast` | 새 브라우저의 기본 검토 방식. `fast` 빠른 검토, `full` 정밀 검토 (화면에서 바꿀 수 있음) |
| `FAST_REVIEW_MINUTES` | `25` | 빠른 검토에서 작업 시작 후 이 시간이 지나면 LLM 요청을 멈추고 결과 PDF를 만든다 |
| `LLM_CONCURRENCY` | `4` | 동시에 보내는 독립 LLM 요청 수. 요청 내용은 같고 기다림만 겹친다 |
| `KEEP_MEDIUM` | `false` | 높은 확신 의견만 포함 |
| `JOB_CONCURRENCY` | `1` | 독립 검토 프로세스 동시 수 |
| `MAX_UPLOAD_MB` | `100` | 원본 파일 크기 제한 |
| `MAX_ZIP_MB` | `256` | HWPX 내부 항목 총 크기 제한 |
| `MAX_PAGES` | `300` | 변환 PDF 페이지 수 제한 |
| `RETENTION_HOURS` | `0` | `0`: 수동 삭제 전까지 무제한 보관. 양수: 종료된 작업의 보관 시간(시간) |

전체 설정은 `.env.example`과 `app/config.py`에 있다. 브라우저에서 LLM 서버 주소, API 키, 모델, 서버 종류, 생각 단계, 확신 기준과 묶음 크기를 고르고 저장할 수 있다. `.env`의 LLM 설정은 처음 접속할 때의 기본값이며, 변환 명령은 서버 관리 설정이다.

`LLM_MAX_TOKENS`는 최초 요청의 출력 토큰 예산이다(`0`: 생각 단계별 기본값). 출력 길이 제한으로 응답이 잘리면 생각 단계가 꺼져 있어도 `8,000 → 16,000 → 32,000 → …`처럼 두 배씩 늘려 같은 내용을 새로 요청한다. 진행 화면과 LLM 호출 이력에 이전·다음 예산과 재시도 횟수를 기록한다. 잘린 답변을 이어 붙이거나 검토 완료로 처리하지 않는다.

자동 증액의 서비스 상한은 `LLM_MAX_OUTPUT_TOKENS`(기본 `262144`)다. 서버의 모델 목록에 명시적인 최대 출력 또는 문맥 한도가 있으면 이를 적용하고, 문맥 한도에서는 서버가 보고한 실제 입력 토큰 수를 뺀다. 서버가 메타데이터를 제공하지 않으면 서비스 상한을 사용하므로 실제 모델·서버 한도에 맞춰 설정한다. 문맥 길이 256K는 출력만 256K를 허용한다는 뜻이 아니다. 더 늘릴 수 없거나 서버가 요청을 거부하면 이유와 미완료 범위를 알리고 같은 증액 과정을 반복하지 않는다.

### 화면에서 vLLM · Ollama 서버 바꾸기

### 파일 없이 텍스트 검토하기

문서 검토실 위쪽과 맨 아래의 **텍스트 검토** 링크를 누르거나 `/text-review`를 연다. 글과 선택적인 검토 요청을 붙여 넣고 **텍스트 검토**를 누르면 원문 인용·지적 이유·수정 제안이 차례로 표시된다. 문체 개선 제안과 수정이 필요한 오류를 구분하며, 전체 검토가 정상적으로 끝나고 지적이 없을 때만 특별한 문제를 발견하지 못했다고 안내한다.

문서 검토실에 저장한 서버·인증·모델 설정을 불러온다. 텍스트 페이지에서 임시로 선택한 모델과 생각 단계는 기존 설정이나 진행 중인 문서 검토에 반영하지 않는다. `Ctrl+Enter`로 시작하고 중단·결과 복사를 사용할 수 있다. 한 번에 기본 100,000자까지 지원하며(`TEXT_REVIEW_MAX_CHARS`), 긴 글은 연속된 구간으로 나누고 주요 원문 인용으로 구간 사이의 주장·수치·용어를 대조한다. 붙여 넣은 표는 실제로 전달된 글자와 줄을 검토하며 파일의 병합 셀·배치는 복구하지 않는다.

텍스트 검토는 문서 변환 작업 대기열을 사용하지 않는다. 동시에 기본 2건까지(`TEXT_REVIEW_CONCURRENCY`), 같은 계정은 한 번에 1건만 실행한다. 입력과 결과는 저장된 문서 목록에 추가하지 않는다. LLM 응답 검증·재시도에 쓰는 임시 작업 폴더는 종료 시 정리하며, 페이지를 닫으면 화면의 글과 결과는 복원되지 않으므로 필요한 결과는 복사해 둔다. 브라우저에서 중단하거나 연결이 끊기면 진행 중인 LLM 요청 이후의 추가 검토를 중지한다.

### 화면에서 vLLM · Ollama 서버 바꾸기

1. **검토 설정**에서 서버 주소를 입력하거나 **로컬 vLLM**, **로컬 Ollama**를 누른다. 다른 PC의 서버는 해당 PC의 IP/호스트명과 포트를 입력한다.
2. 서버 종류는 vLLM이면 **vLLM / OpenAI 호환**, Ollama이면 **Ollama**를 선택한다. OpenAI 호환 주소는 `/v1`까지 입력해도 된다.
3. 인증이 필요하면 **API 키**를 펼쳐 입력한다. **연결 확인 · 모델 불러오기**를 누른 뒤 모델을 선택하거나 이름을 직접 입력한다. 연결 확인은 모델 목록만 조회하며 추론을 실행하지 않는다.
4. **설정 저장**을 누른다. 검토 시작 시에도 현재 설정을 저장한다. 저장한 설정은 계정에 연결되며 새로고침·서비스 재시작·다른 브라우저 로그인 후에도 다시 사용한다. 다른 계정의 설정과는 분리된다.

Docker Desktop의 로컬 서버 빠른 선택은 `host.docker.internal`을 조회해 얻은 호스트 IP와 8080(Strata), 8000(vLLM), 11434(Ollama) 포트를 제안한다. IP는 실행 환경에서 조회하며 특정 대역으로 고정하지 않는다. 실제 서버 포트에 맞춰 수정한다. Docker에서 `127.0.0.1`, `localhost`, `::1` 또는 `host.docker.internal`을 입력하면 연결 확인·저장 시 호스트 IP로 변환하고 변경된 주소를 표시한다. 네이티브 실행에서는 `127.0.0.1`을 그대로 사용한다. 서버가 호스트 루프백에만 바인딩되어 있거나 방화벽이 막으면 Docker에서 연결되지 않을 수 있다.

Strata는 **vLLM / OpenAI 호환**을 선택한다. 일부 Strata 설정에서는 DNS rebinding 보호 때문에 `host.docker.internal` 호스트명을 HTTP 403으로 거부하지만 IP 주소를 통한 연결은 지원한다. 모델 목록 오류는 연결 실패·시간 초과·인증 거부·호스트명 차단·API 경로 오류로 나누어 표시한다.

API 키는 데이터 볼륨에 저장하고 화면·작업 API·검토 JSON에는 반환하지 않는다. 같은 주소에서 입력 칸을 비워 두면 저장된 키를 유지하며, **저장된 API 키 제거**로 지울 수 있다. 다른 주소에는 이전 서버의 키를 자동 전달하지 않는다. 작업은 시작할 때의 주소·모델·키를 보관하므로, 나중에 설정을 바꾸어도 대기 중인 작업과 재시도는 원래 연결을 사용한다.

## 사용하는 흐름

1. 브라우저에서 HWP 또는 HWPX 파일을 선택하거나 끌어 놓는다.
2. 검토 모델을 확인하고 **검토 시작**을 누른다.
3. PDF 변환, 본문·표 추출, 프로그램 검산, LLM 검토, PDF 생성 상태를 확인한다.
4. 왼쪽 원문과 오른쪽 의견 목록을 함께 읽는다. 의견을 누르면 해당 페이지와 문구가 강조된다.
5. **옆 메모 PDF**와 **검토 근거 JSON**을 내려받는다. 변환 PDF도 별도로 받을 수 있다.

PDF는 텍스트와 벡터를 유지한 원문 옆에 메모 내용을 페이지 요소로 그린다. PDF 뷰어의 팝업 주석 기능에 의존하지 않는다. 메모가 많은 원문 페이지는 반복 배치해 이어지는 메모를 모두 싣고, 위치가 불분명한 의견은 별도 페이지에 남긴다. 원문 파일을 덮어쓰지 않는다.

취소하면 해당 작업의 변환기와 검토 프로세스를 함께 종료한다. 다시 검토할 때는 그 작업에서 받은 유효한 LLM 응답만 재사용한다. 재시작 중 끊긴 작업은 `중단됨`으로 표시하며 사용자가 재시도할 수 있다. 같은 문서를 새로 업로드하면 별도 작업이 된다.

## Linux에서 직접 실행

Python 3.11 이상이 필요하다. Ubuntu/Debian에서 LibreOffice Writer, Java, 한국어 글꼴과 H2Orestart를 설치한다. 배포판에 `libreoffice-h2orestart`가 있으면 해당 패키지를 사용할 수 있다. 없으면 [공식 릴리스](https://github.com/ebandal/H2Orestart/releases)의 확장을 설치한다. Dockerfile의 고정 버전 설치 방법을 참고할 수 있다.

```bash
sudo apt-get update
sudo apt-get install libreoffice-writer libreoffice-java-common default-jre-headless fonts-nanum
# 해당 배포판에서 제공하는 경우:
sudo apt-get install libreoffice-h2orestart

python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.lock
pip install --no-deps -e .
python scripts/init_env.py
# 다른 PC에서 접속하려면 .env의 APP_HOST=0.0.0.0
python -m app
```

uvicorn을 직접 사용할 경우 **웹 프로세스는 하나**로 실행한다. 작업의 병렬성은 `JOB_CONCURRENCY`로 설정한다.

```bash
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8765 --workers 1
```

Windows에서도 서버와 검토 엔진을 실행할 수 있지만, 기본 변환기는 설치된 LibreOffice + H2Orestart가 필요하다. COM으로 자동 전환하지 않는다.

## 변환기를 교체하려면

원본 배치 재현이 중요한 문서는 한컴 통합문서뷰어 같은 Linux 지원 변환기를 연결할 수 있다. 운영자가 작성한 래퍼가 입력을 받아 지정한 출력 경로에 **텍스트가 포함된 PDF**를 쓰도록 한다.

```dotenv
CONVERTER=command
CONVERTER_COMMAND=["/opt/hancom-adapter/convert","{input}","{output}"]
```

명령은 셸을 거치지 않는 인수 배열이다. 표준 출력/오류는 작업별 `work/converter.log`에 남긴다. 변환 시간, 결과 파일과 PDF 텍스트 유무를 검사하며 실패 시 임의의 PDF를 대신 만들지 않는다. LibreOffice는 작업마다 독립 프로필을 쓴다.

## 검토 범위와 미완료 표시

검토 설정에서 방식을 고른다.

| | 빠른 검토 (기본) | 정밀 검토 |
| --- | --- | --- |
| 시간 | 시작 후 `FAST_REVIEW_MINUTES`(25분)에 LLM 요청을 멈추고 결과를 만든다. PDF 작성 시간은 별도 | 기본 제한 없음 |
| 오탈자·문장·앞뒤 모순 | 규칙 + LLM. 숫자·괘선만 있는 표 줄은 문장 검토에서 뺀다 | 규칙 + LLM, 모든 줄 |
| 수치 | 프로그램 검산만. 계산으로 확인한 차이만 의견으로 단다 | 프로그램 검산 + LLM 문맥 판정(단위·반올림·소계 범위) |
| 확정 못 한 표 관계 | 판정하지 않고 개수만 경고에 남긴다 | LLM이 관계를 해석하고 프로그램이 다시 계산한다 |
| 순서 | 오탈자 → 앞뒤 모순 → 항목 대조 → 수치 의미 | 수치 → 항목 대조 → 오탈자 → 앞뒤 모순 |

두 방식 모두 독립된 LLM 요청을 `LLM_CONCURRENCY`개씩 동시에 보낸다. 요청 하나하나의 내용은 같고 결과는 원래 순서대로 반영한다. 빠른 검토에서 시간 제한에 걸린 범위는 `coverage.deadline_reached`와 경고에 **미검토**로 남는다. 자주 틀리는 표기(됬→됐, 몇일→며칠 등)는 두 방식 모두 LLM 없이 규칙으로 찾는다.

`JOB_TIMEOUT=0`은 작업 전체의 강제 종료 제한을 끄고, `LLM_TIMEOUT=0`은 추론 응답 대기 제한을 끈다(기본값). 기존 설치의 `.env`에 `21600`/`300`이 남아 있으면 이미지만 갱신해도 제한이 유지되므로 두 값도 `0`으로 바꾸고 컨테이너를 다시 생성한다. 양수를 지정하면 해당 초만큼 제한하며, 설정값 자체의 기존 24시간/1시간 상한도 없다. 연결 수립 10초, 요청 전송·연결 풀 대기 각 30초는 유지한다. 사용자 취소와 서버 종료 시 작업 프로세스 정리는 계속 동작한다. 빠른 검토의 시간 제한과 모델·게이트웨이 자체 한도는 별개다. [시간 제한 수정 및 다른 제약 점검](docs/LIMITS_REVIEW.md)을 참고한다.

`MAX_FINDINGS=0`은 검토 의견 수를 제한하지 않는다(기본값). 기존 설치의 `.env`에 `MAX_FINDINGS=1000`이 남아 있으면 `0`으로 바꾼다. 표 수치 문맥에는 부모·자식 표를 포함한 관련 표의 **모든 셀**과 문서의 모든 단위·반올림 참고 문장을 전달한다. 표당 첫 700셀, 합계 구성 셀 300개, 묶음당 문장 의견 8건·앞뒤 모순 6건의 기존 제한은 없다. 의견은 중복·인용 검증을 거친 뒤 모두 보존하고, PDF 메모가 많으면 이어지는 페이지에 수록한다. 모델 자체의 문맥·출력 토큰 한도를 넘거나 응답 검증에 실패한 범위는 경고와 미완료 이력으로 남으며, 셀을 잘라서 완료 처리하지 않는다.

- HWPX: 원본 XML에서 본문과 병합·중첩 표를 읽고, 표 셀 ID를 보존한다.
- HWP: 기본 변환기는 ODT 중간문서도 만들어 중첩·병합 표 구조를 추출한다. ODT가 없는 변환기에서는 PDF 본문·표 추출로 대체하고 그 범위를 결과에 남긴다.
- 프로그램: 산식, 일반 표 합계, 산출내역, 재원표, 비율·증감률, 반복 표기와 서식 잔존 등을 검사한다. 표의 의미와 반올림 관례는 LLM이 판정한다.
- LLM: 문장, 오탈자, 같은 항목의 의미와 앞뒤 모순을 검토한다. 인용은 원문에 실제로 있는지 확인한다.
- 숫자 의견: 프로그램이 합계·소계·총계·구성비와 중첩 표의 연결을 계산한다. 단위·계층·대응이 애매하면 LLM이 실제 셀과 계산 관계를 선택하고 프로그램이 다시 계산한다. 모델이 임의로 만든 계산값으로 대체하지 않는다.
- 숫자 판단 이력: `numeric_audit`에 표별·셀별 관계와 일치/차이/미확정을, `numeric_context`에 LLM의 해석과 원문 근거·채택 여부를 남긴다. 브라우저에서도 판단 근거를 펼쳐 볼 수 있다. 반올림/비교 불가로 제외할 때는 원문 인용을 검사한다.
- 그림·사진 속 글자는 OCR/비전 검토에 포함되지 않는다. LLM 기반 검토가 모든 오류의 발견을 보장하지 않는다.

모델 응답이 잘렸거나 스키마/후보 ID가 맞지 않으면 재시도한다. 그래도 실패한 범위는 JSON의 `coverage`와 `numeric_decisions`에 남기고 **일부 검토 미완료**로 표시한다. 빈 지적 목록과 검토 실패를 구별한다. 의견의 PDF 위치를 확정하지 못한 경우에도 의견을 삭제하지 않고 별도 페이지에 싣는다.

## 파일 구성과 API

```text
app/main.py          인증·업로드·작업·다운로드 API
app/manager.py       영속 대기열과 프로세스 관리
app/worker.py        문서 하나의 전체 처리
app/documents.py     HWP/HWPX 검증·Linux 변환·구조 추출
app/odt.py           HWP의 ODT 중간문서에서 중첩·병합 표 추출
app/engine.py        규칙·수치·LLM 검토 흐름
app/llm.py           Ollama/OpenAI 호환 호출과 엄격한 응답 검증
app/numeric*.py      Decimal 계산과 구조화된 표 검산
app/table_audit.py   총계·소계·열 합계·중첩 표·비율의 계산 이력
app/numeric_context.py LLM의 수치 문맥 판단과 관계 재검산
app/pdf_output.py    문구 위치 연결·옆 메모 PDF·미리보기 이미지
app/legacy/          기존 순수 Python 코드의 독립 사본
app/static/          외부 CDN 없는 HTML/CSS/JavaScript
docs/PLAN_KO.md      검토·설계·구현 계획
docs/VALIDATION.md   실행한 검증과 남은 실제 환경 확인
docs/NUMERIC_REVIEW_KO.md 원래 스킬 대비 차이 및 수치 검산 보강
examples/sample.hwpx 오류를 넣은 가상 문서
```

| 요청 | 기능 |
| --- | --- |
| `POST /api/session` | 아이디·비밀번호로 계정 세션 생성 |
| `PUT /api/password` | 현재 비밀번호 확인 후 내 비밀번호 변경 (같은 계정의 다른 세션 종료) |
| `GET /api/config`, `/api/models` | 기본 설정, 사용 가능한 모델 |
| `POST /api/models` | 입력한 서버 주소·종류·키로 저장 전 모델 목록 확인 |
| `GET`, `PUT /api/llm-settings` | 현재 계정의 LLM 연결·검토 설정 조회·저장 (키 값은 반환하지 않음) |
| `POST /api/jobs` | multipart `file`, JSON 문자열 `options`로 검토 등록 |
| `GET /api/jobs`, `/api/jobs/{id}` | 내 작업과 상태·의견 조회 |
| `POST /api/jobs/{id}/cancel`, `/retry` | 취소·재시도 |
| `GET /api/jobs/{id}/files/pdf` | 옆 메모 PDF |
| `GET /api/jobs/{id}/files/json` | 전체 검토 근거 JSON |
| `GET /api/jobs/{id}/files/original` | 변환 PDF |
| `GET /api/jobs/{id}/files/source` | 업로드한 원본 HWP/HWPX (검토 완료 전에도 다운로드 가능) |
| `DELETE /api/jobs/{id}` | 완료된 원본·결과·캐시 삭제 |

기본 저장 경로는 `data/jobs/<임의 ID>/`이며 원본, 작업 중간 파일, 로그, JSON, 결과 PDF를 보관한다. Docker에서는 `/app/data/jobs/<임의 ID>/`이며 Compose의 `review-data` 명명 볼륨에 저장된다. Windows 병행 구성의 실제 볼륨 이름은 `pdf-review-windows_review-data`다. Windows 소스 폴더에 `runs`를 만들지 않는다.

| 작업 폴더 안의 파일 | 내용 |
| --- | --- |
| `source.hwp` / `source.hwpx` | 업로드한 원본 (본문 수정 없음) |
| `work/source.pdf` | 변환 PDF |
| `review.pdf` | 검토 의견이 펼쳐진 PDF |
| `result.json` | 검토 근거와 결과 |

파일은 검토 서버에 먼저 보관되며, 다운로드 버튼을 누르면 접속한 PC의 브라우저 다운로드 폴더（또는 사용자가 선택한 폴더）에 복사된다. 브라우저 다운로드 폴더와 서버의 데이터 볼륨은 별개다. 컨테이너를 재생성해도 같은 데이터 볼륨을 사용하면 문서는 유지된다. 볼륨 삭제는 문서를 삭제하므로 백업과 구분한다.

`RETENTION_HOURS=0`이 기본값이며, 원본·중간 파일·결과를 수동 삭제 전까지 무제한 보관한다. 양수를 설정하면 마지막 변경 시각을 기준으로 종료된 작업을 자동 정리한다. 삭제와 정리는 이 전용 작업 디렉터리에만 적용한다. 무제한 보관 시 디스크 사용량을 관리해야 한다.

로그인 세션 수명은 문서 보관과 별개로 7일이다. 쿠키를 지우거나 세션이 만료되어도 같은 아이디로 로그인하면 이전 기록이 복원된다. `RETENTION_HOURS=0`이면 직접 삭제하기 전까지 기록과 파일을 보존한다.

내부 로컬 LLM을 사용하는 경우 문서 내용과 검토 요청은 선택한 내부 서버로 보내며 외부 AI 서비스로 전송하지 않는다. 연결 주소를 외부 AI 서비스로 변경하면 이 내부 처리 조건이 적용되지 않는다. 내부 주소의 프록시가 실제로 로컬 모델만 사용하는지도 배포 관리자가 확인해야 한다.

## 시험

```bash
pip install -e '.[test]'
pytest
python scripts/smoke_conversion.py
```

자동 시험은 가짜 변환기와 로컬 가짜 LLM으로 실패·취소·재시도를 포함한 전체 흐름을 검증한다. Docker의 `test` 단계에서는 실제 LibreOffice로 업로드부터 결과 PDF까지도 검사한다. `smoke_conversion.py`는 **실제 LibreOffice + H2Orestart**가 설치된 환경에서 실행한다. 현재 저장소의 활성 파이프라인은 루트의 `.github/workflows/pdf-review-docker.yml`이다. 이 폴더 안의 `.github/workflows/test.yml`은 독립 저장소로 분리할 때 사용하는 시험 템플릿이다.

현재 작업 환경에서 확인한 범위는 [검증 기록](docs/VALIDATION.md)을 참고한다. 배포 의존성의 라이선스와 기존 코드의 출처는 [THIRD_PARTY.md](THIRD_PARTY.md)에 기록했다.

![검토 결과 화면 - 시험용 변환기와 LLM](docs/ui_result.jpg)

# 구현 및 검증 기록

기준일: 2026-11-10

## 확인한 결과

- 현재 Windows 개발 환경에서 Python 3.11 가상환경과 독립 프로젝트로 실행했다. 서비스 코드에서 Windows COM을 사용하지 않는다.
- Windows 자동 시험: **67 passed, 1 skipped**. Linux 실제 변환 시험은 이 PC에서 생략한다. FastAPI 시험 클라이언트의 HTTPX 전환 예정 경고 1건이 있으며 시험 실패는 없다.
- GitHub Actions의 Linux Docker 시험: **68 passed**. 실제 LibreOffice + H2Orestart로 가상 HWPX를 변환하고, 로컬 시험 LLM 검토와 결과 PDF 다운로드까지 확인했다. 별도 변환 스모크 시험에서 텍스트가 포함된 18,380바이트 PDF를 생성했다.
- 배포 이미지로 컨테이너 기동, HTTP 상태, 볼륨에 생성된 비밀번호를 이용한 로그인을 확인했다. Docker Compose 기본 설정과 로컬 빌드 설정도 검증했다.
- 검증한 이미지를 비공개 GHCR에 게시했고 약 442MB의 Docker 설치 묶음을 생성했다. [성공한 실행과 설치 묶음](https://github.com/khpark10/hwp-review-memo/actions/runs/42773981690)에서 확인할 수 있다. 설치 묶음 보관 기간은 3일이다.
- 검증 코드: `4141a321f43d70aa11751f68f73a31d0385dcb67`. 고정 이미지: `ghcr.io/khpark10/pdf-review-memo:sha-4141a321f43d`, digest: `sha256:b3ecadb6b570a6ee1bfc821d1f81a63b6f7c76dda6b07abd4148fc5ea8ba0a9b`.
- Python 모듈 컴파일과 JavaScript 문법 검사 통과.
- 실제 브라우저에서 가상 HWPX 선택 → 업로드 → 작업 상태 → 검토 결과 → 원문 문구 선택 강조 → 옆 메모 PDF 다운로드를 확인했다. 이 전체 시험은 로컬 시험용 LLM과 시험용 변환기를 사용했다.
- 원문을 유지한 PDF, 항상 보이는 한국어 메모, 메모 과밀/긴 메모의 이어지는 페이지, 위치 미확정 의견의 별도 페이지를 확인했다.
- 원본 저장소의 기존 파일을 변경하지 않고 새 pdf-review-memo 폴더 안에 구현했다.

## 자동 시험 범위

계산 결과 0, 0 나눗셈, 정수 1 차이, 소수·큰 정수 정밀도, 일반 합계의 위/아래 배치, 여러 소계와 총계, 병합된 그룹의 소계, 앞/뒤 계 열, 두 연도 그룹, 연도처럼 보이는 금액, 재원표의 중간 소요액 계층, 원/천원/백만원 정규화, 음수와 △, 수량의 정확한 합계, 반올림 가능 차이 보존, 공란과 대시, 구성비 및 증감률, 중첩 표의 바깥 금액 대조를 포함한다.

HWPX 및 ODT 합성 자료로 중첩 표의 부모 셀과 단위가 보존되는지 검사했다. LLM이 중첩 표의 요구액/검토액 대응을 고른 경우, 단위를 해석한 경우, 괄호 안 내역·대시를 선택한 경우를 프로그램이 재검산하는 시험도 포함한다. 없는 셀, 다른 사업 행, 명시된 단위 변경, 근거 없는 반올림 제외는 거부된다.

그 밖에 응답 스키마, 후보 ID 누락·중복, 캐시, 모델 연결 실패의 미완료 표시, 세션별 작업 소유권, 파일 서명·크기·XML 제한, 실제 자식 프로세스의 실행과 취소, 재시도·서버 재시작 복구, 숫자 일부가 다른 수치 안에 잘못 매칭되는 경우를 검사했다.

## 아직 실행하지 못한 실제 환경 검증

1. 이 PC에서는 내부 서버 http://192.168.136.220:4000 의 모델 목록 요청이 시간 초과였다. deepseek-v4.1-flash의 실제 응답 품질과 해당 프록시의 JSON 스키마·생각 단계 지원은 확인하지 못했다.
2. 이 Windows PC에는 Docker Desktop이 없어 Windows 호스트에서의 컨테이너 실행은 직접 확인하지 못했다. 위 Linux 이미지 빌드·실행과 변환 시험은 GitHub Actions에서 수행했다.
3. 실제 업무 문서의 글꼴·쪽 나눔·복잡한 중첩 표 재현 품질은 합성 자료만으로 보증하지 않는다. 대표 HWP/HWPX로 변환 PDF와 원문을 비교해야 한다.

위 한계를 실제 검증 성공으로 보고하지 않는다. Linux 시험 절차는 다음과 같다.

```bash
docker compose -f compose.yaml -f compose.build.yaml build
docker compose -f compose.yaml -f compose.build.yaml run --rm --entrypoint python review scripts/smoke_conversion.py
docker compose -f compose.yaml -f compose.build.yaml up -d
```

이후 실제 업무 문서를 올려 내부 LLM 접속, 수치 판단 이력, 옆 메모 PDF를 확인한다. 해당 환경의 API 키가 필요하면 .env의 LLM_API_KEY에 설정한다.

## 검토 범위

그림·사진·시각적 서식 대조는 사용자가 이번 범위에서 제외했다. 문서 검토가 현실의 모든 수치·사실 오류를 보증하는 것은 아니다. 미확정된 계산 관계와 모델 실패는 결과의 검토 범위 및 JSON 이력에 남긴다. 브라우저/예시 PDF의 샘플 결과는 실제 내부 모델 성능의 평가 자료가 아니다.

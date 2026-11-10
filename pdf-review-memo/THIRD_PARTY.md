# 구성 요소와 출처

이 문서는 의존성의 출처를 기록한다. 각 프로젝트의 배포 조건은 링크의 라이선스 원문을 따른다.

| 구성 요소 | 라이선스/출처 |
| --- | --- |
| FastAPI | MIT · https://github.com/fastapi/fastapi |
| Uvicorn | BSD-3-Clause · https://github.com/encode/uvicorn |
| HTTPX | BSD-3-Clause · https://github.com/encode/httpx |
| Pydantic / pydantic-settings | MIT · https://github.com/pydantic/pydantic |
| PyMuPDF / MuPDF | AGPLv3 또는 상용 라이선스 · https://pymupdf.readthedocs.io/en/latest/about.html |
| ReportLab | BSD 계열 · https://www.reportlab.com/opensource/ |
| lxml | BSD 계열 · https://lxml.de/copyright.html |
| H2Orestart | GPLv3 · https://github.com/ebandal/H2Orestart |
| LibreOffice | MPL 2.0 등 · https://www.libreoffice.org/about-us/licenses/ |
| Nanum 글꼴 | SIL Open Font License · 배포판 fonts-nanum 패키지의 저작권 문서 참고 |

`app/legacy/`는 사용자의 https://github.com/khpark10/hwp-review-memo 저장소 `37885194065f3fb977a19491917140030f676d98`에서 가져온 다음 파일을 바탕으로 한다.

- `hwp-review-memo/scripts/hwpx_doc.py`
- `hwp-review-memo/scripts/check_numbers.py`
- `로컬모델_비교/llm_review/rules.py`, `tables.py`, `prompts.py`

이 프로젝트 안에서는 상대 import, XML 외부 엔티티 차단, 금액 정규화 및 안전한 수치 계산 연결을 수정했다. 원본 저장소의 기존 파일은 변경하지 않았다. 외부 스킬 설치 경로를 참조하지 않으며 새 폴더만 복사해 실행할 수 있다.

H2Orestart 고정 바이너리: v0.8.0 / `H2Orestart.oxt`

SHA-256: `f36c19fa6b7dff1cf34114d926bdc088e6bcfa7fdc93d67eaafd3f572be1d62c`

Docker 이미지는 한국어 글꼴로 Nanum을 사용한다. 개발 PC의 맑은 고딕 파일은 배포 폴더나 이미지에 복사하지 않는다.

# hwp-review-memo

한글 문서(HWP/HWPX)를 읽고 오탈자·주술 구조·**수치 불일치**·본문과 표/그림의 모순·서식 오류를 찾아,
**본문은 고치지 않고** 한글의 메모(검토 의견)로 해당 위치에 붙여 주는 에이전트 스킬입니다.

- 지원 에이전트: Claude Code, Codex, DeepSeek Harness(DSH), OpenCode, Pi, Google Antigravity(agy)
- 실행 환경: Windows x64, 한글(자동화 COM), CPython 3.12–3.15
- 폐쇄망 설치용 wheel(`wheelhouse/`)과 설치기(`install_offline.py`) 포함

## 빠른 설치

```powershell
python .\install_offline.py --dry-run   # 무결성·설치 경로 미리 보기(변경 없음)
python .\install_offline.py             # 감지된 에이전트에 설치
```

자세한 내용: [INSTALL_KO.md](INSTALL_KO.md) · 변경 내역: [hwp-review-memo/CHANGELOG.md](hwp-review-memo/CHANGELOG.md) · 검증 기록: [VALIDATION_KO.txt](VALIDATION_KO.txt)

## Linux PDF 검토 웹서비스

[`pdf-review-memo/`](pdf-review-memo/README.md)는 브라우저에서 HWP/HWPX를 업로드하고 내부 LLM으로 검토한 뒤,
원문 오른쪽에 의견이 펼쳐진 PDF를 내려받는 독립 서비스입니다. 한글 COM 없이 Linux Docker에서 실행하도록 구성했습니다.

총계·소계·중첩 표의 금액을 검산하고, 애매한 단위와 계산 관계는 LLM이 해석한 뒤 프로그램이 다시 계산합니다.
실행 방법과 기본 설정은 [서비스 안내](pdf-review-memo/README.md), 설계는 [계획서](pdf-review-memo/docs/PLAN_KO.md),
실제 실행한 검증과 남은 환경 확인은 [검증 기록](pdf-review-memo/docs/VALIDATION.md)에 있습니다.

## 구성

| 경로 | 내용 |
|---|---|
| `hwp-review-memo/` | 스킬 본체(`SKILL.md`, `scripts/`, `references/`) |
| `install_offline.py` | 오프라인 설치기(에이전트 자동 감지, wheel 설치, 스킬 복사·백업) |
| `SHA256SUMS.json` | 묶음 파일 무결성 목록(설치기가 확인) |
| `wheelhouse/` | Python 3.12–3.15용 `pywin32`·`lxml`·`Pillow` wheel |
| `examples/` | 모델 없이 삽입 기능만 시험하는 가상 문서와 메모 |

## 로컬 모델로 쓸 때

스킬은 그대로 쓰되, 모델의 문맥 길이를 넉넉히(예: 32k) 잡고 문서는 하나씩 맡기세요.
비교 시험을 할 때는 모델마다 출력 폴더를 따로 지정해야 결과가 덮어써지지 않습니다.
자세한 안내는 INSTALL_KO.md의 '로컬 모델(Ollama 등)로 검토할 때'에 있습니다.

> 파일을 고친 뒤에는 `SHA256SUMS.json`도 다시 만들어야 설치기가 통과합니다(README·.gitignore는 목록에서 제외).

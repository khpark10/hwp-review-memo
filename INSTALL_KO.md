# 폐쇄망 배포와 설치

이 스킬은 폴더 복사로 설치한다. 실행에는 Windows용 한글(자동화 COM), Windows용 Python,
`pywin32`, `lxml`, `Pillow`가 필요하다. 모델·에이전트·한글·Python 자체는 스킬에 포함되지 않는다.
문서 검토는 에이전트가 연결된 모델에서 수행한다. 문서를 폐쇄망 안에서 처리하려면 내부 모델을
사용하도록 에이전트도 구성되어 있어야 한다. 스킬 설치만으로 모델 연결이 바뀌지는 않는다.

## 함께 제공하는 오프라인 묶음

`hwp-review-memo-offline-win64.zip`을 반입하고 **전체를 압축 해제**한다.
GitHub(`khpark10/hwp-review-memo`)에서 받았다면 저장소 전체(Code → Download ZIP 또는 clone)를 그대로 쓴다.
내부에는 `hwp-review-memo/`, `wheelhouse/`, `install_offline.py`, `SHA256SUMS.json`이 있다.
실제 검토 문서, 개인 경로, API 키, 에이전트 계정 설정, Python 캐시는 배포하지 않는다.
wheel 안의 원저작자 라이선스/메타데이터는 그대로 유지한다.

지원 패키지 대상은 **Windows x64, 표준 CPython 3.12 / 3.13 / 3.14 / 3.15**다.
32비트 Python, Windows ARM64, PyPy, free-threaded 빌드는 이 묶음의 대상이 아니다.
"3.12 이상"이라는 이유만으로 미래 Python 버전까지 호환된다고 간주하지 않는다.

| Python | pywin32 | lxml | Pillow |
|---|---|---|---|
| 3.12 / 3.13 / 3.14 | 312 | 6.1.1 | 12.3.0 |
| 3.15 | 312 | 6.1.3 | 13.0.0 |

3.15는 기존 lxml 6.1.1의 해당 ABI wheel이 없어 별도 조합을 제공한다.
각 폴더의 `requirements.txt`가 설치 기준이며, 스킬 루트의 `requirements.txt`는 3.12~3.14 기준이다.
wheel 확보/의존성 해석과 실제 해당 Python에서의 실행 검증은 구별한다. 배포본의 검증 결과를 함께 확인한다.

## 동료 PC에서 한 번에 설치 (v1.0.3, 2026.11.04.1)

한글 프로그램은 별도로 설치되어 있어야 한다. 일반 사용자 PowerShell에서 묶음을 푼 폴더로 이동해 실행한다.

```powershell
# 사용할 Python의 버전과 비트 수 확인
python -c "import sys,struct; print(sys.version); print(struct.calcsize('P')*8)"

# 기본: 설치 흔적이 있는 지원 에이전트를 찾아 한 번에 설치
python .\install_offline.py

# 변경 없이 감지 대상과 설치 경로 미리 보기
python .\install_offline.py --dry-run

# 특정 대상만 설치할 수도 있음 (여러 --target 사용 가능)
python .\install_offline.py --target codex
python .\install_offline.py --target claude --target pi
python .\install_offline.py --target antigravity  # --target agy도 동일
```

기본 명령은 **현재 Windows 사용자**의 Claude Code, Codex, DeepSeek Harness(DSH), OpenCode, Pi,
Google Antigravity(agy)를 확인한다.
정해진 설정 폴더, PATH의 실행 파일/실행용 스크립트, 아래 환경변수만 확인한다. 에이전트를 실행하거나
계정·인증·대화 기록·문서 내용을 읽지 않는다. 설정 폴더가 남아 있는 미사용 에이전트도 감지될 수 있다.
에이전트가 전혀 감지되지 않으면 임의로 설치 폴더를 만들지 않고 종료하며 `--target` 사용을 안내한다.

설치기는 wheel 및 스킬 파일의 SHA-256을 확인하고 현재 Python에 맞는 로컬 wheel로 **한 번** 설치한다.
`--no-index`를 사용하므로 패키지를 인터넷에서 찾지 않는다.
일반 Python에는 사용자 패키지로, 가상환경 안에서는 그 환경에 설치한다. 관리자 권한은 요구하지 않는다.
각 대상 폴더에 스킬을 복사하고 파일 내용을 검증한다. 기존 동명 스킬은 `skill-backups`에 ZIP으로 보관한 뒤 갱신한다.
동일한 버전과 동일한 Python으로 이미 설치되어 있으면 복사·백업을 생략한다.
한 대상에 실패하면 나머지 대상도 처리한 뒤 실패 경로를 표시하고 종료 코드 2를 반환한다.
기존 스킬 폴더가 링크/정션인 경우 연결된 대상을 임의 수정하지 않고 해당 대상을 실패로 표시한다.

설치한 각 스킬의 `runtime.json`에 **설치에 사용한 Python 경로**를 기록하고, 스킬은 그 Python으로 실행한다.
가상환경을 사용했다면 설치 후에도 그 환경을 유지해야 한다. Python을 이동/삭제했다면 설치기를 다시 실행한다.

감지만 하려면 `--list-agents`, 무결성/설치 계획까지 확인하려면 `--dry-run` 또는 `--check-only`,
패키지만 설치하려면 `--packages-only`를 사용한다. Python이 여러 개라면 `py -3.12`처럼 버전을 지정할 수 있다.
SHA-256 목록은 전송 중 파일 손상을 찾는 용도이며 배포자의 전자서명은 아니다.

| 대상 | 기본 설치 경로 | 사용자 지정 환경변수 |
|---|---|---|
| Claude Code | `%USERPROFILE%\.claude\skills\hwp-review-memo` | `CLAUDE_CONFIG_DIR` |
| Codex 자동 감지 | 기존 `.codex`/`.agents` 사본을 갱신; 새 설치는 `.agents\skills` | `CODEX_HOME` 지정 시 해당 위치 우선 |
| DSH | `%USERPROFILE%\.dsh\skills\hwp-review-memo` | `DSH_HOME` |
| OpenCode | `%USERPROFILE%\.config\opencode\skills\hwp-review-memo` | `OPENCODE_CONFIG_DIR`, `XDG_CONFIG_HOME` |
| Pi | `%USERPROFILE%\.pi\agent\skills\hwp-review-memo` | `PI_CODING_AGENT_DIR` |
| Google Antigravity(agy) | `%USERPROFILE%\.gemini\config\skills\hwp-review-memo` | 없음 |

Antigravity는 `.gemini\config` 또는 `.gemini` 아래의 `antigravity`, `antigravity-cli`,
`antigravity-ide` 폴더나 PATH의 `agy`/`antigravity` 명령으로 감지한다.
설치 경로는 App·CLI·IDE가 함께 읽는 `.gemini\config\skills`를 사용한다.
`--target antigravity`와 `--target agy`는 같은 경로를 선택한다.

환경변수는 절대경로여야 한다. `--target codex`는 기존 명령과의 호환을 위해 `.codex\skills`에 설치하며
`--target agents`로 공용 `.agents\skills` 경로를 직접 선택할 수 있다.
공용 `.agents`에 기존 동명 스킬이 있으면 Codex/OpenCode/Pi 설치 시 함께 갱신해 오래된 사본이 남지 않도록 한다.
다른 에이전트나 다른 Windows 사용자, 프로젝트별 스킬 경로, 비활성 프로필별 별도 경로까지 검색하지 않는다.

경로 근거: [Claude Code](https://code.claude.com/docs/en/skills),
[Codex](https://learn.chatgpt.com/docs/build-skills),
[OpenCode](https://docs.opencode.ai/docs/skills/),
[Pi](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md),
[Google Antigravity](https://antigravity.google/docs/customization-discovery/).
DSH는 작업 PC의 설치본 `@deepseek-ai/dsh`와 사용 중인 `.dsh/skills` 경로를 확인했다.

## 폴더만 복사하는 경우

필요 패키지가 이미 있으면 `hwp-review-memo` 폴더만 해당 위치에 복사해도 된다.
`SKILL.md`만 복사하지 말고 `scripts`, `agents`, `references`, `requirements.txt`도 함께 옮긴다.
다른 PC로 복사할 때는 ZIP 안의 원본 스킬 폴더를 사용한다. 설치 후 생긴 `runtime.json`은 PC별 정보이므로 함께 배포하지 않는다.

| 에이전트 | 대상 경로 |
|---|---|
| DSH | `%USERPROFILE%\.dsh\skills\hwp-review-memo` |
| Codex 공식 사용자 경로 | `%USERPROFILE%\.agents\skills\hwp-review-memo` |
| 이 PC에서 요청한 Codex 경로 | `%USERPROFILE%\.codex\skills\hwp-review-memo` |

Codex는 같은 이름의 스킬을 자동 병합하지 않는다. 설치기는 기존 여러 사본을 제거하지 않고 같은 버전으로 갱신한다.
수동 복사 시에는 해당 에이전트가 읽는 경로 한 곳을 선택한다.
다음 턴에서 `$hwp-review-memo`로 호출한다. 목록에 나타나지 않으면 에이전트를 다시 실행한다.
경로·자동 갱신·중복 이름 동작은 [OpenAI 공식 스킬 문서](https://learn.chatgpt.com/docs/build-skills)를 참고한다.

## 로컬 모델(Ollama 등)로 검토할 때

스킬과 스크립트는 모델과 무관하게 같다. 검토 품질은 연결된 모델이 정한다. Gemma·Qwen 같은 로컬 모델을 쓸 때 아래를 먼저 맞춘다.

- **문맥 길이를 넉넉히** 잡는다. `SKILL.md`만 1만 토큰 가까이 되고, 표가 많은 문서의 `full.txt`는 문서 하나에 5천~1만 토큰이다. Ollama는 문맥 길이 기본값이 작게(수천 토큰) 잡혀 있는 경우가 많다. 이때 지침 앞부분이 **조용히 잘린다**. 예: 환경변수 `OLLAMA_CONTEXT_LENGTH=32768` 또는 Modelfile의 `PARAMETER num_ctx 32768`. 실제 값은 VRAM에 맞춘다.
- 에이전트는 **스킬 읽기 + 셸 실행 + 파일 쓰기 도구**를 모두 지원하고, 로컬 모델의 도구 호출이 그 에이전트에서 동작해야 한다(위 표의 OpenCode·Pi·Codex·DSH 등).
- **문서는 한 번에 하나씩** 맡긴다. 여러 문서를 한 대화에 넣으면 앞 문서의 내용이 문맥에서 밀려난다.
- 다른 모델과 비교하려면 **출력 폴더를 모델마다 따로** 지정한다(`-o .\오타점검_gemma`). 같은 폴더를 쓰면 이전 결과 파일을 덮어쓴다.
- 숫자 검토는 `check_numbers.py`의 후보와 Python 계산에 기대게 하고, 앵커 점검(`find_anchor.py`)과 종료 코드 확인을 생략하지 않게 한다. 자세한 규칙은 `SKILL.md`의 '작은·로컬 모델 운용 규칙'에 있다.

## 첫 동작 확인

묶음의 `examples/generated_test.hwpx`는 배포 준비 중 새로 만든 가상 문서다. 개인 업무 문서는 포함하지 않았다.
같이 넣은 `memos.json`으로 모델 없이 삽입 기능을 먼저 확인할 수 있다.

```powershell
python .\hwp-review-memo\scripts\run_review.py .\examples\generated_test.hwpx .\examples\memos.json --apply -o .\sample-output --workdir .\sample-work
```

이 예제의 메모는 기능 시험을 위해 미리 작성한 의견이며, 모델의 오류 탐지 성능을 측정하는 정답지는 아니다.
검토 판단까지 시험하려면 새 한글 문서에 가상 문장 두세 개를 작성하고 HWPX로 저장해 검토를 요청한다.
본문은 그대로인지, 메모가 해당 문장에 붙었는지, 결과보고서가 열리는지 확인한다.
기존 메모 없는 단일 구역 문서를 사용한다. 실제 업무 문서를 첫 설치 시험에 사용할 필요는 없다.
한글의 버전/COM 등록/파일 접근 정책은 PC마다 달라 패키지 import 성공만으로 전체 동작을 보증하지 않는다.
파일 접근이 조직 정책으로 제한되면 관리자가 허용한 설치/자동화 경로를 사용한다.

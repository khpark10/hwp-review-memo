# NUC / Tailscale 배포 전 보안 검토

검토일: 2026-11-11 (KST)

## 결론과 검증 범위

허가한 사용자만 Tailscale Serve로 접속하는 방식은 이 서비스에 적합한 배포 방향이다. 현재 앱을 그대로 올렸다는 이유만으로 안전한 운영을 보증할 수는 없다. 세션 폐기, 사용자별 소유권, LLM 연결 제한, 문서 변환 격리를 우선 보완해야 한다.

현재 Windows의 `127.0.0.1:8771` Linux 컨테이너와 소스를 검사했다. `192.168.136.72`에는 접속하거나 배포하지 않았다. NUC의 OS·Docker·Tailscale 버전, 공유기 설정, 실제 tailnet 정책, 암호화·백업 상태는 미확인이다. 악성 문서 공격, 전체 의존성 CVE 점검, 외부망 침투 시험도 수행하지 않았다.

## 현재 확인한 방어

- 실제 컨테이너 포트는 `127.0.0.1:8771`에만 게시돼 있다.
- 인증 없는 작업·파일·페이지·LLM 설정 API 요청 7개는 모두 401이었다. 잘못된 비밀번호와 위조 쿠키도 거절했다.
- 다른 Origin의 변경 요청은 403이었다. HMAC-SHA256 서명, HttpOnly / SameSite=Strict 쿠키, CSP와 nosniff가 있다.
- 작업별 소유권 검사와 ID 형식 검사가 있으며 SQL은 매개변수로 전달한다.
- 문서 크기·ZIP 항목 수·압축 해제 크기·대기열·페이지 제한이 있다. XML 외부 엔티티 사용을 제한하고 변환 프로세스에 시간 제한을 둔다.
- 컨테이너는 비관리자 `review` 사용자, capabilities 전체 제거, no-new-privileges, 메모리 3GiB, 프로세스 수 256 제한을 사용한다.

이 항목들은 제한된 방어 증거이며 모든 공격이 차단된다는 의미는 아니다.

## 배포 전에 처리할 문제

| 우선순위 | 발견 사항 | 영향과 대응 |
| --- | --- | --- |
| 높음 | 로그아웃이 브라우저 쿠키만 지움 | 자신의 시험 쿠키를 로그아웃 뒤 다시 보내도 200이었다. 서버 측 세션 저장·폐기와 전체 세션 강제 만료가 필요하다. |
| 높음 | 비밀번호 변경으로 기존 세션이 폐기되지 않음 | 격리 시험에서 새 비밀번호로 바꿔도 이전 쿠키는 200이었다. 비밀번호 변경·관리자 강제 로그아웃 시 기존 세션을 폐기해야 한다. |
| 높음 | 문서 소유권이 7일짜리 쿠키의 임의 owner에만 연결됨 | 자료를 무제한 보관해도 쿠키가 없어지면 이전 목록을 복구할 계정 기능이 없다. 지속적인 사용자 식별과 세션을 분리해야 한다. 여러 사람이 쓸 때는 사용자별 소유권·관리자 권한이 필요하다. |
| 높음 | LLM 서버 주소를 로그인 사용자가 자유롭게 지정 | 로그인 탈취·악의적 사용자에 의한 내부 서버 요청(SSRF)과 외부 AI 전송 가능성이 있다. 승인된 정확한 서버·포트·필요 경로만 허용하고 네트워크 송신도 제한한다. 내부 IP 전체를 허용하는 방식은 충분하지 않다. |
| 높음 | 변환기와 웹 앱이 같은 컨테이너·계정·데이터 볼륨 사용 | 변환기 취약점이 악용되면 세션 키·접근 비밀번호·LLM 키·다른 문서에 접근할 가능성이 있다. 이는 확인된 변환기 취약점 주장이 아니다. 작업마다 입력 읽기 전용, 별도 출력 폴더, 네트워크 차단, 비밀정보 미탑재의 변환 컨테이너로 격리하는 것이 우선이다. |
| 중간 | 로그인 실패 횟수 제한 없음 | 앱과 진입점에 시도 제한·지연을 추가한다. 비밀번호는 긴 무작위 값을 사용하고 Tailscale 접속 권한도 제한한다. |
| 중간 | 공통 접근 비밀번호, 공개된 초기 비밀번호 | Docker 초기 비밀번호는 `1q2w3e4r`로 고정이다. 첫 접속 후 웹의 비밀번호 변경(현재 비밀번호 재확인, scrypt 해시 저장, 다른 세션 종료)으로 반드시 바꾼다. 초기 비밀번호 사용 중에는 화면에 경고가 보인다. 사용자·관리자 구분과 감사 기록은 없다. |
| 중간 | 기본 Compose가 모든 호스트 인터페이스에 포트 게시 | `compose.yaml`은 기본 `0.0.0.0:8765`다. Windows용 localhost override는 Linux 기본 구성에 자동 적용되지 않는다. NUC에서는 반드시 localhost 바인딩을 확인한다. |
| 중간 | 무제한 보관, 사용자별 디스크 할당량 없음 | 원본뿐 아니라 중간 PDF·페이지 이미지·캐시·로그도 누적된다. 자동 삭제 대신 디스크 사용량 경보·신규 업로드 제한·암호화 백업·복구 시험이 필요하다. |
| 중간 | 내부 LLM 구간이 HTTP | Tailscale이 보호하는 외부 단말→NUC 구간과 NUC→`192.168.136.220:4000` 구간은 별개다. 내부 구간도 위협 모델에 맞게 TLS 또는 Tailscale로 보호하고 LLM 프록시의 로깅·실제 모델 연결도 확인한다. |

세션 키만 바꾸어 전체 세션을 끊으면 기존 owner를 회복할 수 없는 문제가 생길 수 있다. 기존 작업 소유권을 보존하는 사용자 식별 설계를 먼저 정리해야 한다.

## 권장 네트워크 구성 (계획, 미적용)

```text
허가한 외부 사용자 단말
  → Tailscale + HTTPS / 접근 정책
  → NUC의 Tailscale Serve :443
  → NUC의 127.0.0.1:8765
  → 웹 컨테이너
  → 승인된 내부 LLM 서버
```

- Serve는 tailnet 안에서 제공한다. Funnel은 공개 인터넷에 제공하므로 이 구성에서는 사용하지 않는다. [Serve](https://tailscale.com/docs/features/tailscale-serve), [Funnel](https://tailscale.com/docs/features/tailscale-funnel)
- Tailscale grants/ACL에서 허가한 사용자·기기만 NUC의 443에 접근하게 한다. 현재 정책에 넓은 allow-all이 남아 있으면 좁은 규칙을 추가해도 기존 허용이 사라지지 않는다. 관리자 계정의 다중 인증·기기 승인·퇴사자 및 분실 기기 회수도 관리한다. [접근 제어](https://tailscale.com/docs/features/access-control), [ACL 기본 정책](https://tailscale.com/docs/features/access-control/acls)
- 호스트에 Tailscale을 설치하고 Docker의 웹 포트는 localhost로 제한한다. 내부망 `192.168.136.72:8765` 직접 접속도 차단되는지 확인한다. Docker가 게시한 포트는 Linux ufw 규칙을 우회할 수 있으므로 ufw 설정만으로 차단됐다고 판단하지 않는다. [Docker 포트 게시](https://docs.docker.com/engine/network/port-publishing), [Docker와 ufw](https://docs.docker.com/engine/network/packet-filtering-firewalls/)
- 공유기에서 웹 포트를 포워딩하지 않는다. NUC를 불필요한 subnet router 또는 exit node로 설정하지 않고 Docker 소켓·광범위한 호스트 경로를 웹 컨테이너에 마운트하지 않는다.
- Serve가 신원 헤더를 제공해도 현재 앱은 이를 사용자 계정으로 사용하지 않는다. 신원 헤더를 인증에 도입하려면 localhost 전용 백엔드와 신뢰 경계를 함께 설계해야 한다. [Serve 신원 헤더](https://tailscale.com/docs/features/tailscale-serve)

다음은 NUC용 설정 예시다. 실제 NUC와 tailnet 정책을 확인한 뒤 적용하며 현재 로컬 HTTP 설정과 구분한다.

```dotenv
BIND_HOST=127.0.0.1
APP_PORT=8765
COOKIE_SECURE=true
RETENTION_HOURS=0
LLM_SERVER=http://192.168.136.220:4000
```

호스트의 Serve 실행 예: `tailscale serve --bg --https=443 http://127.0.0.1:8765`. HTTPS / DNS 전제 조건과 기존 Serve 구성을 먼저 확인한다. [CLI 문서](https://tailscale.com/docs/reference/tailscale-cli/serve)

## 문서의 내부 처리에 대한 정확한 설명

내부 로컬 모델을 사용하는 경우 외부 AI 사업자에게 문서 내용을 전송하지 않는다고 안내할 수 있다. 현재 화면에서 외부 LLM 주소를 선택할 수 있으므로, 이를 시스템 전체의 강제 보장으로 바꾸려면 서버의 연결 허용 목록과 송신 제한이 필요하다. 내부 LLM 프록시가 외부 모델로 요청을 전달하지 않는지도 확인해야 한다.

허가한 외부 단말에서 다운로드하면 해당 단말에도 문서 사본이 저장된다. Tailscale 중계 서버를 경유할 수 있지만 중계되는 사용자 통신은 종단간 암호화되며 중계 서버가 복호화할 수 없다는 것이 공식 설명이다. 모델의 내부 처리와 외부 사용자의 암호화된 원격 접속은 구분한다. [Tailscale 암호화 정책](https://tailscale.com/security-policies/encryption-cryptography)

## 운영 확인 항목

NUC 배포 후 실제로 검증해야 할 항목:

1. `ss -lntp`, Docker 포트 설정, `tailscale serve status`, `tailscale funnel status`, 현재 grants/ACL 확인.
2. 허가한 Tailscale 단말에서는 HTTPS 접속 성공, 허가하지 않은 단말과 LAN 직접 접속에서는 실패하는지 확인.
3. 미인증·타 사용자 문서 접근 거절, 로그아웃·비밀번호 변경 뒤 기존 세션 재사용 거절 확인.
4. 허용하지 않은 LLM 주소 거절과 변환 작업의 네트워크·비밀정보 격리 확인.
5. 문서 볼륨을 유지한 컨테이너 재생성, 무제한 보관, 수동 삭제, 별도 백업에서 복구 확인.

인증·세션의 대응 기준: [OWASP 인증](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html), [OWASP 세션 관리](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html), [OWASP SSRF 방어](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html).

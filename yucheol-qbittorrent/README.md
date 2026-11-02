# qBittorrent VPN (yucheol-qbittorrent) — 설치 메모

Synology Container Manager에서 돌리던 Gluetun(Surfshark) + qBittorrent 구성을
Umbrel 커스텀 앱으로 옮긴 패키지. 토렌트 트래픽은 전부 Surfshark(일본) 터널로만
나가고, 터널이 끊기면 qBittorrent는 네트워크 자체가 없어진다 (실주소 노출 불가).

## 설치 순서

1. 이 폴더(`yucheol-qbittorrent`)를 GitHub `yucheol/umbrel-store` 저장소에 업로드
2. Umbrel이 스토어를 동기화할 때까지 대기 (약 5분)
3. 앱 설치
4. **Surfshark 자격증명 파일 만들기** (공개 저장소에 없으므로 설치 후 1회)
   - Umbrel에 SSH로 접속해서 앱 데이터 폴더의 `data` 아래에 파일 2개 생성
     - `surfshark-user.txt` — OpenVPN 사용자명 한 줄
     - `surfshark-password.txt` — OpenVPN 비밀번호 한 줄
   - 위치를 모르면: `find ~/umbrel -type d -name "yucheol-qbittorrent"` 로 확인
     (그 아래 `data` 폴더가 gluetun/qbittorrent 설정 폴더와 같은 곳)
   - 파일을 만든 뒤 앱 재시작 — `exports.sh`가 읽어서 Gluetun에 전달
5. **폴더 접근 권한**: 앱 설정에서 Synology 공유의 `download` 폴더를 선택
   (쓰기 허용 — 앱 안에서는 `/downloads`로 보임)
6. 앱 시작 후 확인
   - Gluetun 로그에 일본 서버 접속이 찍히는지
   - qBittorrent WebUI 임시 비밀번호는 앱 로그(qbittorrent 컨테이너)에 출력됨
     → 로그인 후 설정에서 비밀번호 변경
   - qBittorrent 설정: 기본 저장 경로 `/downloads`, 감시 폴더 `/downloads/watch`

## 미검증 (첫 설치에서 확인)

- Umbrel이 `/dev/net/tun` 장치와 NET_ADMIN 권한을 앱에 그대로 넘기는지
- `exports.sh`의 자격증명 파일 읽기가 동작하는지
  → 실패하면 설치된 앱 폴더의 `docker-compose.yml`에 직접 넣는 방법이 차선책

## 빠진 것 (Synology 구성과 다른 점)

- Gluetun의 HTTP 프록시(8888)·Shadowsocks(8388) 포트는 열지 않음 — 필요하면
  `vpn` 서비스의 ports에 추가
- 토렌트 포트 6881은 Synology 때와 같이 열어 둠 (Surfshark는 포트포워딩을
  지원하지 않아서 수신 개선 효과는 제한적)

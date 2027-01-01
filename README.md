# PVE-dashboard-simple

Proxmox VE host 한 대의 현황과 보안 취약점을 한 화면에 보여 주는 조회 전용 웹 대시보드

## 기능

- 시스템 현황: CPU, 메모리, swap, 루트 디스크, 부하 평균, I/O 대기와 24시간 그래프
- 모든 VM/CT의 상태와 자원 사용량을 표 하나에 표시. 클러스터에서는 host별 하위 탭으로 구분
- QEMU를 업데이트한 뒤 다시 시작하지 않은 VM에 재시작 안내 표시
- 대기 중인 패키지 업데이트 목록
- 설치된 패키지의 취약점과 패치 버전. 6시간마다 공지 확인
  - Proxmox 패키지와 실행 중인 커널: [Proxmox VE Security Advisories](https://forum.proxmox.com/threads/149331/)
  - Debian 패키지: [Debian security tracker](https://security-tracker.debian.org/)
- 취약점을 표 하나에 표시하고 상태, 출처, 대시보드 의존성, 검색어로 필터
  - 대시보드 의존성: Python, OpenSSL, zlib, ca-certificates, dpkg
- 화면 자동 갱신: 현황 3초, 그래프와 보안 60초 간격. 브라우저 탭이 가려져 있으면 멈추고 다시 보이면 바로 갱신

## 요구 사항

- Proxmox VE 9.2.31 이상. 이전 버전은 조회 권한만으로 업데이트 목록을 제공하지 않음
- host에서 인터넷으로 나가는 HTTPS(TCP 443) 연결
- 추가로 설치하는 패키지 없음. Python 표준 라이브러리만 사용

## 설치

모든 명령은 host의 root 셸에서 실행. PVE 웹 UI에서는 `<node 이름> > Shell`

### 1. 준비

- PVE 버전 확인: 웹 UI의 `<node 이름> > Summary` 또는 아래 명령. 9.2.31 이상 필요

  ```sh
  pveversion
  ```

- 버전이 낮으면 먼저 업데이트: 웹 UI의 `<node 이름> > Updates`에서 `Refresh` 후 `Upgrade`, 또는 아래 명령

  ```sh
  apt update && apt full-upgrade
  ```

### 2. 내려받기

- 최신 파일을 현재 폴더에 내려받아 압축 해제

  ```sh
  wget -nv -O- https://github.com/kevin110419/PVE-dashboard-simple/archive/refs/heads/main.tar.gz | tar xz
  ```

- 압축을 푼 폴더로 이동

  ```sh
  cd PVE-dashboard-simple-main
  ```

- root 권한으로 실행하는 스크립트이므로 실행 전에 내용 확인 권장. `q`를 누르면 종료

  ```sh
  less install.sh
  ```

### 3. 설치 스크립트 실행

```sh
bash install.sh
```

1. PVE 조회에 사용할 계정의 번호 입력
   - 권장: `새 계정 만들기`를 선택하고 이름 입력. `dashboard`를 입력하면 `dashboard@pve` 생성. 비밀번호가 없어 웹 UI에 로그인할 수 없는 계정
   - 기존 계정: 아래 최소 권한이 필요하며 더 많은 권한이 있어도 사용 가능. root 계정은 목록에 표시되지 않음

   | 경로 | 권한 | 용도 |
   |---|---|---|
   | `/nodes/<node 이름>` | `Sys.Audit` | 시스템 현황, 업데이트 목록 |
   | `/vms` | `VM.Audit` | VM/CT 현황 |

2. 이후 과정은 자동 진행: 조회 전용 API 토큰 등록, 프로그램 복사, 서비스 시작, 조회 시험
3. `설치 완료`가 표시되면 성공

### 4. 접속 허용 범위 설정

로그인 절차가 없으므로 접속할 기기를 방화벽에서 제한

- PVE 방화벽을 사용하는 경우: 웹 UI의 `<node 이름> > Firewall > Add`에서 허용 규칙 추가

  | 항목 | 값 |
  |---|---|
  | Direction | `in` |
  | Action | `ACCEPT` |
  | Source | 접속할 기기의 IP |
  | Protocol | `tcp` |
  | Dest. port | `8090` |
  | Enable | 선택 |

- 내부망 전체를 허용하는 규칙이 이미 있는 경우: 그 규칙보다 위에 8090 포트의 `DROP` 규칙을 추가하고, 위의 `ACCEPT` 규칙은 `DROP` 규칙보다 위에 배치. 규칙은 위에서부터 차례로 적용
- PVE 방화벽을 사용하지 않는 경우: 같은 내부망의 모든 기기에서 접속 가능

### 5. 확인

- 브라우저에서 `http://<host의 IP>:8090` 접속
- 시작 직후에는 공지를 내려받는 동안 보안 정보가 `확인 중`으로 표시되며, 받은 뒤 1분 안에 자동 갱신
- 서비스 상태 확인. `active (running)`이면 정상

  ```sh
  systemctl status pve-dashboard-simple
  ```

- 압축을 푼 폴더는 삭제 가능

### 갱신

- 2번과 3번을 다시 실행하고 사용하던 계정 선택
- 새 토큰을 등록한 뒤 이전 토큰은 자동 삭제

### 문제 해결

| 표시 | 확인할 내용 |
|---|---|
| `계정에 다음 권한이 없음` | 웹 UI의 `Datacenter > Permissions > Add > User Permission`에서 Path `/`, Role `PVEAuditor`로 권한을 추가한 뒤 다시 실행 |
| `새 토큰을 만들지 못함` | 바로 위에 표시된 PVE 오류와 웹 UI의 `Datacenter > Options > API Token Policy` |
| `대시보드가 PVE를 조회하지 못함` | `journalctl -u pve-dashboard-simple -n 30`으로 최근 기록 30줄 확인 |
| 브라우저에서 연결되지 않음 | 4번의 방화벽 규칙. 주소는 `https`가 아닌 `http` |
| `허용되지 않은 접속` | 도메인 대신 host의 IP로 접속 |
| 보안 정보 `확인 실패` | host에서 인터넷으로 나가는 HTTPS(TCP 443)와 DNS 허용 여부. 10분마다 자동 재시도하며, 계속 실패하면 위 `journalctl` 명령으로 원인 확인 |
| 업데이트 목록 `확인 실패` | PVE 버전이 9.2.31 이상인지 여부 |

## 보안

- **로그인 절차 없음.** 8090 포트에 접속할 수 있는 모든 사람이 VM/CT 이름과 패치되지 않은 취약점 목록을 볼 수 있음. PVE 방화벽에서 접속을 허용할 IP를 제한하고, 인터넷이나 reverse proxy로 공개하지 않을 것
- 공인 IP의 접속과, host 이름이 아닌 도메인을 통한 접속은 거부
- 연결은 암호화되지 않은 HTTP. 계정 정보는 브라우저로 전송하지 않음
- API 토큰은 `/etc/pve-dashboard-simple/token`에 root만 읽을 수 있게 저장. 계정의 권한이 더 많아도 토큰은 위 표의 권한으로 제한
- 서비스는 일반 권한의 임시 계정으로 실행되며 host의 파일을 변경할 수 없음
- 설치된 패키지 목록은 외부로 전송하지 않음. 공지를 내려받아 host에서 비교

외부 연결 대상: `forum.proxmox.com`, `security-tracker.debian.org`

## 판정 기준

- "없음"은 확인에 성공했고 해당 항목이 없을 때만 표시. 확인하지 못한 출처는 "확인 실패"로 표시
- Proxmox 공지는 게시글의 `Fixed in` 항목을 해석. 해석할 수 없으면 상태를 "직접 확인"으로 표시
- 커널은 설치된 버전이 아니라 실행 중인 버전으로 판정. 업데이트 후 재부팅해야 해소
- 취약점은 설치된 패키지의 버전으로 판정하지만, 실행 중인 VM은 다시 시작할 때까지 이전 QEMU로 동작. QEMU 업데이트보다 먼저 시작한 VM에 안내를 표시하고 VM을 종료하거나 다시 시작하면 해제. VM 안에서 실행한 재부팅은 QEMU를 다시 시작하지 않으므로 해제되지 않음
- 시스템 현황, 보안, VM 재시작 안내는 대시보드를 설치한 host에만 해당. 클러스터의 다른 host는 VM/CT 현황만 표시
- Proxmox가 다시 빌드한 Debian 패키지는 Proxmox 공지로만 판정
- VM/CT 내부의 패키지는 확인하지 않음

## 제거

host의 root 셸에서 실행

```sh
account=$(cut -d'!' -f1 /etc/pve-dashboard-simple/token)
token=$(cut -d'=' -f1 /etc/pve-dashboard-simple/token | cut -d'!' -f2)
systemctl disable --now pve-dashboard-simple
pveum user token delete "$account" "$token"
rm -r /usr/local/lib/pve-dashboard-simple /etc/pve-dashboard-simple /etc/systemd/system/pve-dashboard-simple.service
systemctl daemon-reload
```

설치할 때 새로 만든 계정과 `OverviewAudit` 역할은 PVE 웹 UI의 Datacenter > Permissions에서 삭제

## 시험

```sh
python3 -m unittest
```

## 라이선스

- 프로그램: [MIT](LICENSE)
- IBM Plex Sans KR 글꼴: [SIL Open Font License 1.1](web/IBMPlexSansKR-LICENSE.txt)

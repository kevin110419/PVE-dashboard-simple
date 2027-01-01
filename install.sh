#!/usr/bin/env bash
# PVE host에서 root 권한으로 실행. 다시 실행하면 계정 재등록과 프로그램 갱신
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

readonly ROLE=OverviewAudit
# 설치할 때마다 다른 이름을 사용해 새 토큰이 등록된 뒤 이전 토큰을 삭제
TOKEN=pve-dashboard-simple-$(date +%s)
readonly TOKEN
readonly LIB=/usr/local/lib/pve-dashboard-simple CONF=/etc/pve-dashboard-simple
node=$(uname -n)
readonly NODE=${node%%.*}

die() { echo "오류: $*" >&2; exit 1; }

# 표준 입력의 JSON(d)과 나머지 인자(a)로 계산한 Python 식을 출력
json() { python3 -c "import json, sys; d, a = json.load(sys.stdin), sys.argv[1:]; print($1)" "${@:2}"; }

[[ $EUID -eq 0 ]] || die "root 권한 필요 (sudo ./install.sh)"
for command in pveum python3 systemctl; do
    command -v "$command" >/dev/null || die "$command 없음. PVE host에서 실행 필요"
done

is_root() {
    [[ $1 == root@pam ]] || { [[ $1 == *@pam ]] && [[ $(id -u "${1%@pam}" 2>/dev/null) == 0 ]]; }
}

missing_privileges() {
    local need path privilege
    # 존재하지 않는 VMID로 조회해야 /vms의 권한이 모든 VM/CT에 상속되는지 확인 가능
    for need in "/nodes/$NODE Sys.Audit" "/vms/999999999 VM.Audit"; do
        read -r path privilege <<<"$need"
        pveum user permissions "$1" --path "$path" --output-format json |
            json '"" if a[1] in (d or {}).get(a[0], {}) else "  {} 경로의 {}".format(a[0].replace("/999999999", ""), a[1])' "$path" "$privilege"
    done | sed '/^$/d'
}

grant() { # grant --users|--tokens 대상
    local exists
    exists=$(pveum role list --output-format json | json 'any(r["roleid"] == a[0] for r in d)' "$ROLE")
    if [[ $exists != True ]]; then pveum role add "$ROLE" --privs "Sys.Audit VM.Audit"; fi
    pveum acl modify "/nodes/$NODE" "$1" "$2" --roles "$ROLE"
    pveum acl modify /vms "$1" "$2" --roles "$ROLE"
}

# 1. 계정 선택 또는 생성
users=()
list=$(pveum user list --output-format json |
    json '"\n".join(sorted(u["userid"] for u in d if u.get("enable", 1)))')
while read -r user; do
    if [[ -n $user ]] && ! is_root "$user"; then users+=("$user"); fi
done <<<"$list"

echo "대시보드가 PVE를 조회할 때 사용할 계정을 선택 (root 사용 불가)"
PS3="번호: "
user=
select choice in "${users[@]}" "새 계정 만들기"; do
    if [[ -z $choice ]]; then echo "목록에 있는 번호 입력 필요"; continue; fi
    if (( REPLY <= ${#users[@]} )); then user=$choice; fi
    break
done
[[ -n ${choice:-} ]] || die "계정을 선택하지 않음"

if [[ -z $user ]]; then
    read -rp "새 계정 이름 (@pve 앞부분만 입력): " name
    [[ $name =~ ^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$ ]] || die "영문, 숫자, . _ - 만 사용 가능"
    user=$name@pve
    # 비밀번호를 지정하지 않으므로 이 계정으로는 PVE 웹 UI에 로그인할 수 없음
    pveum user add "$user" --comment "pve-dashboard-simple dashboard"
    grant --users "$user"
fi

# 2. 최소 권한 확인. 더 많은 권한을 가진 계정도 사용 가능
missing=$(missing_privileges "$user")
[[ -z $missing ]] || die "$user 계정에 다음 권한이 없음
$missing
PVE 웹 UI의 Datacenter > Permissions에서 추가한 뒤 다시 실행"

# 3. 조회 전용 토큰 등록. 계정의 권한이 더 많아도 토큰은 OverviewAudit 역할로 제한
previous=
if [[ -f $CONF/token ]]; then previous=$(cut -d= -f1 "$CONF/token"); fi
created=$(pveum user token add "$user" "$TOKEN" --privsep 1 --output-format json) ||
    die "새 토큰을 만들지 못함. 기존에 등록한 토큰은 그대로 유지"
secret=$(json 'd["value"]' <<<"$created")
grant --tokens "$user!$TOKEN"
install -d -m 700 "$CONF"
rm -f "$CONF/token"
(umask 077 && printf '%s!%s=%s\n' "$user" "$TOKEN" "$secret" >"$CONF/token")
unset created secret
if [[ -n $previous ]]; then
    pveum user token delete "${previous%%!*}" "${previous#*!}" ||
        echo "이전 토큰 $previous 삭제 실패. PVE 웹 UI의 Datacenter > Permissions > API Tokens에서 삭제 필요" >&2
fi

# 4. 프로그램 설치와 실행
install -d -m 755 "$LIB/web"
install -m 644 server.py "$LIB/"
install -m 644 web/* "$LIB/web/"
install -m 644 pve-dashboard-simple.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --quiet pve-dashboard-simple.service
systemctl restart pve-dashboard-simple.service

# 5. 등록한 계정으로 실제 조회가 되는지 확인
port=$(sed -n 's/^PORT = //p' server.py)
for _ in {1..10}; do
    sleep 1
    if python3 -c 'import sys, urllib.request as u; u.urlopen(sys.argv[1], timeout=30)' \
        "http://127.0.0.1:$port/api/live" 2>/dev/null; then
        echo "설치 완료: http://<이 host의 내부망 IP>:$port"
        exit 0
    fi
done
die "대시보드가 PVE를 조회하지 못함. 확인: journalctl -u pve-dashboard-simple -n 30"

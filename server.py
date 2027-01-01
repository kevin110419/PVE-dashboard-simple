#!/usr/bin/python3
"""PVE host의 현황, 대기 업데이트, 보안 취약점을 보여 주는 조회 전용 웹 서버."""
import functools
import gzip
import html
import http.client
import ipaddress
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = 8090
NODE = socket.gethostname().split(".")[0]
HOSTNAMES = {"localhost", NODE.lower(), socket.getfqdn().lower()}
WEB = Path(__file__).resolve().parent / "web"
DPKG_STATUS = Path("/var/lib/dpkg/status")
APT_LISTS = Path("/var/lib/apt/lists")
DPKG_INFO = Path("/var/lib/dpkg/info")

THREAD_URL = "https://forum.proxmox.com/threads/149331/"
DEBIAN_URL = "https://security-tracker.debian.org/tracker/debsecan/release/1/"
REFRESH, RETRY = 6 * 3600, 600

# 이 대시보드의 의존성: 실행 중에 사용하는 Debian source 패키지
DEPENDENCIES = {"python%d.%d" % sys.version_info[:2], "openssl", "zlib", "ca-certificates", "dpkg"}

token = ""


# --- PVE API ---------------------------------------------------------------

def read_token():
    value = Path(os.environ["CREDENTIALS_DIRECTORY"], "token").read_text().strip()
    if not re.fullmatch(r"[^\s!=]+@[^\s!=]+![\w.-]+=[\w-]+", value):
        sys.exit("등록된 계정 정보의 형식이 잘못됨. install.sh를 다시 실행")
    if value.startswith("root@pam!"):
        sys.exit("root 계정은 사용할 수 없음. install.sh를 다시 실행")
    return value


def pve(path):
    # pvedaemon은 127.0.0.1:85에서만 응답. 1024 미만 포트라 일반 계정의 프로세스가 가로챌 수 없음
    conn = http.client.HTTPConnection("127.0.0.1", 85, timeout=30)
    try:
        conn.request("GET", "/api2/json" + path, headers={"Authorization": "PVEAPIToken=" + token})
        res = conn.getresponse()
        if res.status != 200:
            raise RuntimeError(f"PVE API {path}: HTTP {res.status}")
        return json.load(res)["data"]
    finally:
        conn.close()


def cached(seconds):
    """접속자 수와 관계없이 PVE API 호출 빈도를 제한."""
    def wrap(fn):
        lock, state = threading.Lock(), {"until": 0, "failed": False}

        @functools.wraps(fn)
        def inner():
            with lock:
                if time.monotonic() >= state["until"]:
                    try:
                        state["value"] = fn()
                    except Exception:
                        # 기다리던 요청이 차례로 다시 조회하며 쌓이지 않도록 실패도 함께 전달
                        state.update(until=time.monotonic() + 1, failed=True)
                        raise
                    state.update(until=time.monotonic() + seconds, failed=False)
                elif state["failed"]:
                    raise RuntimeError("같은 조회가 방금 실패함")
                return state["value"]
        return inner
    return wrap


def pick(row, *keys):
    return {k: row.get(k) for k in keys}


def needs_restart(guest, updated):
    """QEMU 업데이트 전에 시작한 VM인지 확인. uptime은 VM 내부가 아니라 QEMU 프로세스의 실행 시간."""
    return (guest.get("node") == NODE and guest.get("type") == "qemu" and bool(guest.get("uptime"))
            and time.time() - guest["uptime"] < updated)


@cached(1)
def live():
    s = pve(f"/nodes/{NODE}/status")
    guests = pve("/cluster/resources?type=vm")
    # dpkg는 패키지를 설치할 때 파일 목록(.list)을 새로 기록
    updated = max((f.stat().st_mtime for f in DPKG_INFO.glob("pve-qemu-kvm*.list")), default=0)
    return {
        "node": {
            "name": NODE,
            "version": s.get("pveversion", "").partition("/")[2].partition("/")[0],
            "kernel": s.get("current-kernel", {}).get("release"),
            "model": s.get("cpuinfo", {}).get("model"),
            "cpus": s.get("cpuinfo", {}).get("cpus"),
            "load": [float(x) for x in s.get("loadavg", [])],
            **pick(s, "uptime", "cpu", "wait"),
            **{k: pick(s.get(k, {}), "used", "total") for k in ("memory", "swap", "rootfs")},
        },
        "guests": sorted(
            ({**pick(g, "vmid", "name", "type", "node", "status", "template", "uptime",
                     "cpu", "maxcpu", "mem", "maxmem", "disk", "maxdisk"),
              "restart": needs_restart(g, updated)} for g in guests),
            key=lambda g: g["vmid"]),
    }


@cached(60)
def history():
    rows = pve(f"/nodes/{NODE}/rrddata?timeframe=day&cf=AVERAGE")
    return [pick(r, "time", "cpu", "loadavg", "memused", "memtotal", "netin", "netout") for r in rows]


def updates():
    return [{"package": u["Package"], "old": u.get("OldVersion"), "new": u["Version"],
             "origin": u.get("Origin"), "title": u.get("Title")}
            for u in pve(f"/nodes/{NODE}/apt/update")]


# --- 버전 비교와 설치 패키지 ---------------------------------------------------

@functools.lru_cache(maxsize=20000)
def version_key(version):
    """deb-version(7)의 비교 규칙을 정렬 키로 변환."""
    epoch, rest = version.split(":", 1) if ":" in version else ("0", version)
    upstream, revision = rest.rsplit("-", 1) if "-" in rest else (rest, "0")

    def order(char):
        return -1 if char == "~" else ord(char) if char.isalpha() else ord(char) + 256

    def key(part):
        return [(tuple(map(order, text)) + (0,), int(digits or 0))
                for text, digits in re.findall(r"(\D*)(\d*)", part)]
    return int(epoch), key(upstream), key(revision)


def installed():
    fields = ("package", "version", "source", "source_version", "maintainer")
    fmt = ("${db:Status-Abbrev}\t${Package}\t${Version}\t${source:Package}"
           "\t${source:Version}\t${Maintainer}\n")
    out = subprocess.run(["dpkg-query", "-W", "-f", fmt], check=True, capture_output=True,
                         encoding="utf-8").stdout
    rows = [line.split("\t") for line in out.splitlines()]
    return [dict(zip(fields, row[1:])) for row in rows if row[0][1:2] == "i"]


# --- Debian security tracker -------------------------------------------------

def debian_findings(raw, packages):
    """설치된 Debian 패키지에 해당하는 취약점. 자료 형식은 debsecan과 같음."""
    names, records = zlib.decompress(raw).split(b"\n\n", 2)[:2]
    if not names.startswith(b"VERSION 1\n"):
        raise ValueError("Debian 취약점 자료의 형식이 변경됨")
    names = names.split(b"\n")[1:]

    by_name = {"S": {}, "B": {}}
    for p in packages:
        # Proxmox가 다시 빌드한 패키지는 Debian 버전과 비교할 수 없어 Proxmox 공지로만 확인
        # linux-libc-dev는 헤더 파일만 있고 실행 코드가 없어 제외
        if "proxmox" in p["maintainer"].lower() or p["package"] == "linux-libc-dev":
            continue
        by_name["S"].setdefault(p["source"].encode(), []).append(p)
        by_name["B"].setdefault(p["package"].encode(), []).append(p)

    found = []
    for line in records.split(b"\n"):
        name, index, flags, unstable, fixed = line.split(b",", 4)
        flags = flags.decode()
        kind = "B" if flags[0] == "B" else "S"
        matches = by_name[kind].get(name)
        if not matches:
            continue
        unstable, fixed = unstable.decode(), fixed.decode().split(" ")
        field = "version" if kind == "B" else "source_version"
        hit = [p for p in matches if p[field] not in fixed
               and not (unstable and version_key(p[field]) >= version_key(unstable))]
        if hit:
            bug, _, text = names[int(index)].split(b",", 2)
            named = sorted({p["package"] for p in hit})
            found.append({
                "source": "Debian",
                "state": "patch" if flags[3] == "F" else "none",
                "id": bug.decode(),
                "url": "https://security-tracker.debian.org/tracker/" + bug.decode(),
                "date": None,
                "packages": named,
                "installed": f"{', '.join(named)} {hit[0]['version']}",
                "patch": None,
                "dependency": hit[0]["source"] in DEPENDENCIES,
                "text": text.decode("utf-8", "replace"),
            })
    return found


# --- Proxmox 보안 공지 ---------------------------------------------------------

POST = re.compile(r'data-content="post-(\d+)".*?<div class="bbWrapper">(.*?)'
                  r'<div class="js-selectToQuoteEnd">', re.S)
FIXED = re.compile(r"^\s*Fixed(?: in)?\s*:(.*?)(?=^\s*(?:References|Mitigations?|Notes?|Edit)\b|\Z)",
                   re.S | re.M)
BOUND = re.compile(r"([a-z][a-z0-9+.-]+)(?:\(-\w+\))?(?:\s+[\d.]+(?=\s*>=))?"
                   r"\s*\(?(?:>=|=>|version\s)?\s*((?:\d+:)?\d[\w.+~-]*)")
RELEASE = re.compile(r"(?:PVE|Proxmox VE|Proxmox Virtual Environment)\s+(\d+)")
KERNEL = re.compile(r"(\d+)\.(\d+)\.(\d+)-(\d+)(?:-bpo\d+)?-pve")


def parse_advisories(page):
    """공지 게시글 한 페이지를 공지 목록으로 변환."""
    found = []
    for post, body in POST.findall(page):
        text = html.unescape(re.sub(r"<[^>]+>", "", body)).replace("\u200b", "")
        subject = re.search(r"Subject:\s*(PSA-\d{4}-\d+)(?:-(\d+))?\s*:?\s*(.+)", text)
        if not subject:
            continue
        date = re.search(r"Advisory date\s*:\s*(\d{4}-\d\d-\d\d)", text)
        affected = re.search(r"Packages?\s*:\s*(.+)", text)
        fixed = FIXED.search(text)
        found.append({
            "id": subject[1], "revision": int(subject[2] or 1), "title": subject[3].strip(),
            "date": date and date[1],
            "affected": affected[1] if affected else "",
            "fixed": fixed[1] if fixed else "",
            "cves": sorted(set(re.findall(r"CVE-\d{4}-\d+", text))),
            "url": f"https://forum.proxmox.com/posts/{post}/",
        })
    return found


def required_version(current, bounds):
    """같은 공지에 계열별 수정 버전이 여럿이면 설치된 계열의 수정 버전을 선택."""
    def series(version, depth):
        return re.findall(r"\d+", version.split(":")[-1])[:depth]
    for depth in (2, 1, 0):
        same = [b for b in bounds if series(b, depth) == series(current, depth)]
        if same:
            return max(same, key=version_key)


def check_advisory(advisory, versions, kernel):
    """('patch', {패키지: 필요한 버전}), ('check', {패키지: None}), None(해당 없음 또는 수정됨) 중 하나."""
    if "proxmox-kernel" in advisory["affected"] + advisory["fixed"]:
        fixes = [tuple(map(int, m)) for m in KERNEL.findall(advisory["fixed"])]
        same = [f for f in fixes if f[:2] == kernel[:2]]
        if same:
            need = max(same)
            return ("patch", {"proxmox-kernel": "%d.%d.%d-%d-pve" % need}) if kernel < need else None
        return ("check", {"proxmox-kernel": None}) if not fixes or kernel[:2] < max(fixes)[:2] else None

    major = versions.get("pve-manager", "").split(".")[0]
    bounds = {}
    for line in advisory["fixed"].splitlines():
        releases = RELEASE.findall(line)
        if releases and major not in releases:
            continue
        for name, version in BOUND.findall(line):
            if name in versions:
                bounds.setdefault(name, []).append(version.rstrip(".~-"))
    if not bounds:
        named = set(re.findall(r"[a-z][a-z0-9+.-]+", advisory["affected"]))
        known = named & versions.keys()
        return ("check", dict.fromkeys(known)) if known else None
    needs = {n: required_version(versions[n], b) for n, b in bounds.items()}
    missing = {n: v for n, v in needs.items() if version_key(versions[n]) < version_key(v)}
    return ("patch", missing) if missing else None


def proxmox_findings(advisories, packages, release):
    versions = {p["source"]: p["source_version"] for p in packages}
    versions.update({p["package"]: p["version"] for p in packages})
    running = KERNEL.search(release)
    kernel = tuple(map(int, running.groups())) if running else (0, 0, 0, 0)

    current = {**versions, "proxmox-kernel": release}

    found = []
    for a in advisories:
        result = check_advisory(a, versions, kernel)
        if not result:
            continue
        state, needs = result
        named = sorted(needs)
        found.append({
            "source": "Proxmox",
            "state": state,
            **pick(a, "id", "url", "date"),
            "packages": named,
            "installed": ", ".join(f"{n} {current[n]}" for n in named),
            "patch": ", ".join(f"{n} {needs[n]}" for n in named) if state == "patch" else None,
            "dependency": False,
            "text": " · ".join([a["title"], *a["cves"]]),
        })
    return found


# --- 외부 자료 수집 -------------------------------------------------------------

def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "pve-dashboard-simple"})
    with urllib.request.urlopen(request, timeout=60) as res:
        data = res.read(32 * 2**20 + 1)
    if len(data) > 32 * 2**20:
        raise ValueError(f"응답이 너무 큼: {url}")
    return data


def fetch_debian():
    codename = platform.freedesktop_os_release()["VERSION_CODENAME"]
    data = fetch(DEBIAN_URL + codename)
    debian_findings(data, [])  # 형식이 바뀌었으면 여기서 실패로 처리해 이전 자료를 유지
    return data


def fetch_proxmox():
    latest, number, last = {}, 1, 1
    while number <= last:
        page = fetch(f"{THREAD_URL}page-{number}").decode("utf-8", "replace")
        found = parse_advisories(page)
        posts = page.split('data-content="post-')[1:]
        if not found or len(found) < sum("PSA-" in post for post in posts):
            # 형식이 바뀐 경우를 "취약점 없음"으로 표시하지 않기 위한 확인
            raise ValueError(f"Proxmox 공지를 해석할 수 없음: {number}페이지")
        for a in found:
            if a["revision"] >= latest.get(a["id"], a)["revision"]:
                latest[a["id"]] = a
        last = max([last, *map(int, re.findall(r"\.149331/page-(\d+)", page))])
        if number == last and "pageNav-jump--next" in page:
            # "다음 페이지" 버튼이 있는데 주소를 찾지 못하면 남은 공지를 놓치므로 실패로 처리
            raise ValueError(f"Proxmox 공지의 다음 페이지를 찾을 수 없음: {number}페이지")
        number += 1
    return sorted(latest.values(), key=lambda a: a["id"], reverse=True)


SOURCES = {"debian": fetch_debian, "proxmox": fetch_proxmox}
feeds = {name: {"checked": None, "failed": False, "data": None} for name in SOURCES}


def refresh_loop():
    while True:
        for name, source in SOURCES.items():
            feed = feeds[name]
            if not feed["failed"] and time.time() - (feed["checked"] or 0) < REFRESH:
                continue
            try:
                feeds[name] = {"checked": time.time(), "failed": False, "data": source()}
            except Exception:
                traceback.print_exc()
                feeds[name] = {**feed, "failed": True}
        time.sleep(RETRY)


@functools.lru_cache(maxsize=1)
def findings(debian_checked, proxmox_checked, dpkg_changed):
    """공지를 새로 받았거나 설치 패키지가 바뀌었을 때만 다시 계산."""
    packages = installed()
    debian, proxmox = feeds["debian"]["data"], feeds["proxmox"]["data"]
    found = (proxmox_findings(proxmox or [], packages, platform.release())
             + (debian_findings(debian, packages) if debian else []))
    return sorted(found, key=lambda f: ("patch", "check", "none").index(f["state"]))


@cached(10)
def security():
    found = findings(feeds["debian"]["checked"], feeds["proxmox"]["checked"],
                     DPKG_STATUS.stat().st_mtime)
    try:
        pending, failed = updates(), False
    except Exception:
        traceback.print_exc()
        pending, failed = [], True
    new = {u["package"]: u["new"] for u in pending}

    def patch(f):
        # Debian 자료에는 수정 버전이 없으므로 대기 중인 업데이트의 버전으로 안내
        if f["source"] == "Debian" and f["state"] == "patch":
            return next((new[p] for p in f["packages"] if p in new), None)
        return f["patch"]
    return {
        "updates": {"items": pending, "failed": failed, "checked": APT_LISTS.stat().st_mtime},
        "sources": {name: pick(feed, "checked", "failed") for name, feed in feeds.items()},
        "vulnerabilities": [{**f, "patch": patch(f)} for f in found],
    }


# --- 웹 서버 ------------------------------------------------------------------

API = {"/api/live": live, "/api/history": history, "/api/security": security}
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css"),
         "/IBMPlexSansKR-Regular.woff2": ("IBMPlexSansKR-Regular.woff2", "font/woff2"),
         "/IBMPlexSansKR-SemiBold.woff2": ("IBMPlexSansKR-SemiBold.woff2", "font/woff2")}


def allowed(client, host):
    """로그인이 없으므로 공인 IP의 접속과, 등록되지 않은 도메인을 통한 접속(DNS rebinding)을 거부."""
    if ipaddress.ip_address(client).is_global:
        return False
    name = re.sub(r":\d+$", "", host).lower()
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return name in HOSTNAMES


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def do_GET(self):
        path = self.path.partition("?")[0]
        if not allowed(self.client_address[0], self.headers.get("Host", "")):
            self.reply(403, "text/plain", "허용되지 않은 접속".encode())
        elif path in FILES:
            name, kind = FILES[path]
            self.reply(200, kind, (WEB / name).read_bytes())
        elif path in API:
            try:
                status, body = 200, API[path]()
            except Exception:
                # 상세 내용은 journal에만 남기고 화면에는 보내지 않음
                traceback.print_exc()
                status, body = 502, {"error": True}
            self.reply(status, "application/json", json.dumps(body).encode())
        else:
            self.reply(404, "text/plain", b"not found")

    def reply(self, status, kind, body):
        compress = kind != "font/woff2" and "gzip" in self.headers.get("Accept-Encoding", "")
        if compress:
            body = gzip.compress(body, 6)
        self.send_response(status)
        if compress:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src data:; script-src 'self'; style-src 'self'; font-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def version_string(self):
        return "pve-dashboard-simple"

    def log_message(self, *args):
        pass


def main():
    global token
    token = read_token()
    threading.Thread(target=refresh_loop, daemon=True).start()
    # shortcut: IPv4로만 접속 가능, IPv6 전용 내부망이 필요해지면 dual-stack socket으로 변경
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()

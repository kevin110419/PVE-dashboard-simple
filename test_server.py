"""실행: python3 -m unittest"""
import json
import threading
import unittest
import urllib.error
import urllib.request
import zlib
from http.server import ThreadingHTTPServer
from unittest import mock

import server


def package(name, version, source=None, maintainer="Debian"):
    return {"package": name, "version": version, "source": source or name,
            "source_version": version, "maintainer": maintainer}


def advisory(affected, fixed):
    return {"affected": affected, "fixed": fixed}


class Versions(unittest.TestCase):
    def test_debian_order(self):
        ordered = ["1.0~rc1-1", "1.0-1~bpo12+1", "1.0-1", "1.0-1+deb13u2", "1.0-1+deb13u10",
                   "1.0a-1", "1.0.1-1", "1.10-1", "1:0.1-1"]
        self.assertEqual(sorted(reversed(ordered), key=server.version_key), ordered)
        self.assertEqual(server.version_key("1.0"), server.version_key("0:1.00-0"))


class Debian(unittest.TestCase):
    def find(self, *packages):
        raw = zlib.compress(
            b"VERSION 1\nCVE-1,,first, with comma\nCVE-2,,second\n\n"
            b"openssl,0,S HF,3.6-1,3.5-1~deb13u2\nbash,1,S   ,,\n\nopenssl,libssl3t64")
        return [(f["id"], f["state"]) for f in server.debian_findings(raw, packages)]

    def test_match(self):
        self.assertEqual(self.find(package("libssl3t64", "3.5-1~deb13u1", "openssl")), [("CVE-1", "patch")])
        self.assertEqual(self.find(package("libssl3t64", "3.5-1~deb13u2", "openssl")), [])
        self.assertEqual(self.find(package("libssl3t64", "3.6-1", "openssl")), [])
        self.assertEqual(self.find(package("bash", "5")), [("CVE-2", "none")])
        self.assertEqual(self.find(package("bash", "5", maintainer="Proxmox Support Team")), [])

    def test_dependency(self):
        raw = zlib.compress(b"VERSION 1\nCVE-1,,x\n\nopenssl,0,S   ,,\nbash,0,S   ,,\n\n")
        found = server.debian_findings(raw, [package("libssl3t64", "1", "openssl"), package("bash", "1")])
        self.assertEqual([(f["packages"], f["dependency"]) for f in found],
                         [(["libssl3t64"], True), (["bash"], False)])


class Proxmox(unittest.TestCase):
    def check(self, item, kernel=(7, 0, 14, 30), **versions):
        return server.check_advisory(item, {k.replace("_", "-"): v for k, v in versions.items()}, kernel)

    def test_package(self):
        item = advisory("qemu-server", "- qemu-server >= 9.2.3 (PVE 9.x)\n- qemu-server >= 8.4.9 (PVE 8.x)")
        self.assertEqual(self.check(item, pve_manager="9.2", qemu_server="9.2.1"),
                         ("patch", {"qemu-server": "9.2.3"}))
        self.assertEqual(self.check(item, pve_manager="8.4", qemu_server="8.3.5"),
                         ("patch", {"qemu-server": "8.4.9"}))
        self.assertIsNone(self.check(item, pve_manager="9.2", qemu_server="9.2.3"))
        typo = advisory("qemu-server", "- qemu-server >= 9.2.3:fix")
        self.assertEqual(self.check(typo, qemu_server="9.2.1"), ("patch", {"qemu-server": "9.2.3"}))
        self.assertIsNone(self.check(item, other="1"))

    def test_series(self):
        item = advisory("pve-qemu-kvm", "- pve-qemu-kvm >= 11.1.1-2 (Qemu 11.1+)\n- pve-qemu-kvm >= 11.0.3-4")
        self.assertIsNone(self.check(item, pve_qemu_kvm="11.0.3-4"))
        self.assertEqual(self.check(item, pve_qemu_kvm="11.1.0-1")[0], "patch")

    def test_unreadable_is_not_safe(self):
        self.assertEqual(self.check(advisory("qemu-server", ""), qemu_server="9.2.1"),
                         ("check", {"qemu-server": None}))

    def test_kernel(self):
        item = advisory("proxmox-kernel-*", "- proxmox-kernel-7.0.14-30-pve (or later)\n"
                                            "- proxmox-kernel-6.17.13-21-pve(-signed)")
        self.assertIsNone(self.check(item))
        self.assertEqual(self.check(item, (7, 0, 14, 9)), ("patch", {"proxmox-kernel": "7.0.14-30-pve"}))
        self.assertEqual(self.check(item, (6, 14, 11, 9)), ("check", {"proxmox-kernel": None}))
        self.assertIsNone(self.check(item, (7, 3, 3, 1)))


def forum(last, *posts):
    """포럼과 형식만 같은 가상의 페이지. posts는 (게시글 번호, 공지 번호, 수정 버전 표기)."""
    return (f'<a href="/threads/example.149331/page-{last}">{last}</a>' + "".join(
        f'<article data-content="post-{number}">\n<div itemprop="text">\n'
        f'<div class="bbWrapper"><h3>Subject: {subject}: example &quot;title&quot;&#8203;<a></a></h3><br />\n'
        f'<b>Advisory date</b>: 2026-01-02<br />\n<br />\n<b>Packages</b>: qemu-server<br />\n<br />\n'
        f'<b>{fixed}<br />\n<br />\n<b>References</b>:<br />\n- CVE-2026-0001</div>\n</div>\n'
        f'<div class="js-selectToQuoteEnd">&nbsp;</div>\n</article>\n'
        for number, subject, fixed in posts)).encode()


class Collect(unittest.TestCase):
    NEXT = b'<a class="pageNav-jump pageNav-jump--next">Next</a>'

    def proxmox(self, *pages):
        with mock.patch("server.fetch", lambda url: pages[int(url.rpartition("-")[2]) - 1]):
            return server.fetch_proxmox()

    def test_proxmox(self):
        """모든 페이지를 읽고, 게시 순서와 관계없이 공지마다 최신 개정판만 남김."""
        found = self.proxmox(
            forum(2, (1, "PSA-2026-00001-1", "Fixed in</b>:<br />\n- qemu-server &gt;= 9.1.1"),
                  (2, "PSA-2026-00002-2", "Fixed</b>:<br />\n- qemu-server &gt;= 9.1.2")) + self.NEXT,
            forum(3, (3, "PSA-2026-00001-2", "Fixed in</b>:<br />\n- qemu-server &gt;= 9.1.3")),
            forum(3, (4, "PSA-2026-00002-1", "Fixed in</b>:<br />\n- qemu-server &gt;= 9.1.4")))
        self.assertEqual([(a["id"], a["revision"], a["url"][-2:], a["fixed"].strip()) for a in found],
                         [("PSA-2026-00002", 2, "2/", "- qemu-server >= 9.1.2"),
                          ("PSA-2026-00001", 2, "3/", "- qemu-server >= 9.1.3")])
        self.assertEqual({k: found[0][k] for k in ("title", "date", "affected", "cves")},
                         {"title": 'example "title"', "date": "2026-01-02", "affected": "qemu-server",
                          "cves": ["CVE-2026-0001"]})

    def test_unreadable_page_is_failure(self):
        post = (1, "PSA-2026-00001-1", "Fixed in</b>:<br />\n- qemu-server &gt;= 9.1.1")
        with self.assertRaises(ValueError):
            self.proxmox(forum(2, post), forum(2))
        with self.assertRaises(ValueError):
            self.proxmox(forum(1, post, (2, "PSA-2026/2", "Fixed</b>:")))
        with self.assertRaises(ValueError):
            self.proxmox(forum(1, post) + self.NEXT)

    def test_unreadable_debian_is_failure(self):
        with mock.patch("server.platform.freedesktop_os_release", lambda: {"VERSION_CODENAME": "x"}, create=True), \
                mock.patch("server.fetch", lambda url: zlib.compress(b"VERSION 2\nCVE-1,,x\n\nbash,0,S   ,,\n\n")), \
                self.assertRaises(ValueError):
            server.fetch_debian()

    def test_failure_keeps_data(self):
        """실패하면 이전 자료와 확인 시각을 유지하고 실패로 표시, 다음 차례에 다시 확인."""
        seen, source = [], mock.Mock(side_effect=[ValueError, "new"])

        def sleep(_):
            seen.append(server.feeds["x"])
            if len(seen) == 2:
                raise InterruptedError
        with mock.patch.multiple("server", SOURCES={"x": source}, traceback=mock.Mock(),
                                 feeds={"x": {"checked": 1, "failed": False, "data": "old"}}), \
                mock.patch("server.time.sleep", sleep), self.assertRaises(InterruptedError):
            server.refresh_loop()
        self.assertEqual(seen[0], {"checked": 1, "failed": True, "data": "old"})
        self.assertEqual((seen[1]["failed"], seen[1]["data"]), (False, "new"))


class Guests(unittest.TestCase):
    def test_restart(self):
        """QEMU 업데이트(1000초 전)보다 먼저 시작한 이 host의 VM만 재시작 안내 대상."""
        def restart(**guest):
            row = {"node": server.NODE, "type": "qemu", "uptime": 2000, **guest}
            return server.needs_restart(row, server.time.time() - 1000)
        self.assertTrue(restart())
        self.assertFalse(restart(uptime=500))
        self.assertFalse(restart(uptime=0))
        self.assertFalse(restart(type="lxc"))
        self.assertFalse(restart(node="other"))


class Cached(unittest.TestCase):
    def test_waiting_requests_share_failure(self):
        calls, failed = [], []

        @server.cached(60)
        def query():
            calls.append(1)
            server.time.sleep(0.1)
            if len(calls) == 1:
                raise OSError
            return "ok"

        def request():
            try:
                query()
            except Exception:
                failed.append(1)
        threads = [threading.Thread(target=request) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((len(calls), len(failed)), (1, 5))
        server.time.sleep(1)
        self.assertEqual((query(), query(), len(calls)), ("ok", "ok", 2))


class Listing(unittest.TestCase):
    def test_patch_version(self):
        """업데이트 버전은 패치가 나온 Debian 취약점에만 표시."""
        def row(source, state, patch=None):
            return {"source": source, "state": state, "packages": ["a"], "patch": patch}
        found = [row("Debian", "patch"), row("Debian", "none"), row("Proxmox", "patch", "a 2"),
                 row("Proxmox", "check")]
        stat = mock.Mock(**{"stat.return_value.st_mtime": 1})
        with mock.patch.multiple("server", findings=lambda *_: found, DPKG_STATUS=stat, APT_LISTS=stat,
                                 updates=lambda: [{"package": "a", "new": "3"}]):
            listed = server.security.__wrapped__()["vulnerabilities"]
        self.assertEqual([f["patch"] for f in listed], ["3", None, "a 2", None])


class Web(unittest.TestCase):
    SECRET = "viewer@pve!pve-dashboard-simple=11111111-2222-3333-4444-555555555555"

    def setUp(self):
        quiet = mock.patch("server.traceback.print_exc")
        quiet.start()
        self.addCleanup(quiet.stop)
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def get(self, path, host="127.0.0.1"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.http.server_port}{path}",
                                         headers={"Host": host})
        try:
            with urllib.request.urlopen(request) as res:
                return res.status, res.read().decode() + str(res.headers)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode() + str(e.headers)

    def test_account_is_never_sent(self):
        def leaking(path):
            if "rrddata" in path:
                raise RuntimeError(self.SECRET)
            row = {"vmid": 100, "user": self.SECRET, "pveversion": "pve-manager/9.3.1/abc"}
            return [row] if "resources" in path else row
        with mock.patch("server.pve", leaking), mock.patch("server.token", self.SECRET):
            for path, status in {"/": 200, "/app.js": 200, "/api/live": 200, "/api/history": 502,
                                 "/../server.py": 404, "/token": 404}.items():
                code, text = self.get(path)
                self.assertEqual(code, status, path)
                self.assertNotIn("viewer", text)
                self.assertNotIn("11111111", text)

    def test_gzip(self):
        request = urllib.request.Request(f"http://127.0.0.1:{self.http.server_port}/app.js",
                                         headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(request) as res:
            self.assertEqual(res.headers["Content-Encoding"], "gzip")
            self.assertEqual(server.gzip.decompress(res.read()), (server.WEB / "app.js").read_bytes())

    def test_access(self):
        self.assertEqual(self.get("/", "attacker.example")[0], 403)
        self.assertEqual(self.get("/", server.NODE + ":8090")[0], 200)
        self.assertFalse(server.allowed("8.8.8.8", "127.0.0.1"))
        self.assertTrue(server.allowed("10.0.0.9", "10.0.0.2:8090"))

    def test_root_is_refused(self):
        with mock.patch.dict("os.environ", CREDENTIALS_DIRECTORY="x"):
            for value in ("root@pam!t=1-2", "broken"):
                with mock.patch("server.Path.read_text", return_value=value), self.assertRaises(SystemExit):
                    server.read_token()


if __name__ == "__main__":
    unittest.main()

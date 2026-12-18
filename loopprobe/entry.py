"""Loop 试平台入口：准备数据目录（密钥、自签证书、空库、标记文件），起只读探测接口，再起 poolsvc。

只用于试平台，不放真账号、不用真密钥。探测接口不打印任何密钥值。
"""
import datetime
import http.client
import ipaddress
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA = os.environ.get("POOL_DATA_DIR", "/data")
MARKER = os.path.join(DATA, "probe-marker.json")
BOOT_LOG = os.path.join(DATA, "probe-boots.log")
CERT = os.environ.get("POOL_CERT_FILE", os.path.join(DATA, "tls", "server.crt"))
KEY = os.environ.get("POOL_KEY_FILE", os.path.join(DATA, "tls", "server.key"))
STARTED = datetime.datetime.now(datetime.timezone.utc).isoformat()


def log(msg):
    print("[loopprobe] " + msg, flush=True)


def make_selfsigned():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    os.makedirs(os.path.dirname(CERT), mode=0o700, exist_ok=True)
    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "pool-probe")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(k.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                           x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(k, hashes.SHA256()))
    fd = os.open(KEY, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()))
    with open(CERT, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    log("generated self-signed cert")


def prepare():
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    marker_existed = os.path.exists(MARKER)
    if not marker_existed:
        with open(MARKER, "w") as f:
            json.dump({"first_written_at": STARTED}, f)
    with open(BOOT_LOG, "a") as f:
        f.write(STARTED + "\n")
    key_existed = os.path.exists(os.path.join(DATA, "pool.key"))
    db_existed = os.path.exists(os.path.join(DATA, "pool.db"))
    if not (os.path.exists(CERT) and os.path.exists(KEY)):
        make_selfsigned()
    r = subprocess.run([sys.executable, "-m", "poolsvc.main", "init"])
    if r.returncode != 0:
        log("init failed rc=%d" % r.returncode)
        sys.exit(r.returncode)
    return {"marker_existed_at_boot": marker_existed, "pool_key_existed_at_boot": key_existed,
            "pool_db_existed_at_boot": db_existed}


def tcp(host, port):
    try:
        with socket.create_connection((host, port), timeout=5):
            return "ok"
    except Exception as e:
        return "fail: %s" % type(e).__name__


def _targets():
    """host:port items from PROBE_TCP_TARGETS (comma separated); empty means skip."""
    return [x.strip() for x in os.environ.get("PROBE_TCP_TARGETS", "").split(",") if x.strip()]


def _check(item):
    try:
        host, _, port = item.rpartition(":")
        return tcp(host, int(port))
    except ValueError:
        return "fail: bad target"


POOL_PORT = int(os.environ.get("POOL_PORT", "8443"))
_HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "te", "trailer", "upgrade"}


def _unverified():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def pool_health_https():
    ctx = _unverified()
    try:
        with urllib.request.urlopen("https://127.0.0.1:%d/health" % POOL_PORT, timeout=5, context=ctx) as r:
            return "%d %s" % (r.status, r.read(200).decode("utf-8", "replace"))
    except Exception as e:
        return "fail: %s" % type(e).__name__


def snapshot(boot):
    sec = os.environ.get("POOL_FEISHU_APP_SECRET", "")
    marker = None
    if os.path.exists(MARKER):
        with open(MARKER) as f:
            marker = json.load(f).get("first_written_at")
    with open(BOOT_LOG) as f:
        boots = [x.strip() for x in f if x.strip()]
    return {
        "started_at": STARTED, "boot_count_in_volume": len(boots), "boots": boots,
        "marker_first_written_at": marker, **boot,
        "fake_secret_env_present": "有" if sec else "没有",
        "feishu_open.feishu.cn:443": tcp("open.feishu.cn", 443),
        **{t: _check(t) for t in _targets()},
        "pool_health_https_inside_container": pool_health_https(),
    }


class H(BaseHTTPRequestHandler):
    boot = {}

    def do_GET(self):
        if self.path.split("?")[0] == "/probe":
            body = json.dumps(snapshot(self.boot), ensure_ascii=False, indent=1).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
        elif self.path.split("?")[0] == "/health":
            body = b"probe-ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
        else:
            return self.forward()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def forward(self):
        """/probe 和 /health 以外的路径原样转到池服务的 HTTPS（本机 8443），预览只开 8080。"""
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in _HOP}
        try:
            conn = http.client.HTTPSConnection("127.0.0.1", POOL_PORT, timeout=30, context=_unverified())
            conn.request(self.command, self.path, body=body, headers=headers)
            up = conn.getresponse()
            data = up.read()
        except Exception as e:
            data = ("pool unreachable: %s" % type(e).__name__).encode()
            self.send_response(502)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        finally:
            try:
                conn.close()
            except Exception:
                pass
        self.send_response(up.status)
        for k, v in up.getheaders():       # 含多条 Set-Cookie，原样
            if k.lower() not in _HOP and k.lower() not in ("server", "date", "content-length"):
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = do_GET

    def log_message(self, fmt, *a):
        log("http " + (fmt % a))


def main():
    boot = prepare()
    H.boot = boot
    log("snapshot at boot: " + json.dumps(snapshot(boot), ensure_ascii=False))
    srv = ThreadingHTTPServer(("0.0.0.0", 8080), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def later():
        time.sleep(8)
        log("snapshot after pool start: " + json.dumps(snapshot(boot), ensure_ascii=False))
    threading.Thread(target=later, daemon=True).start()
    import signal
    child = subprocess.Popen([sys.executable, "-m", "poolsvc.main", "serve"])
    signal.signal(signal.SIGTERM, lambda *_: child.terminate())
    rc = child.wait()
    log("poolsvc exited rc=%d; probe keeps running on 8080" % rc)
    while True:     # 池服务只认 HTTPS 且可能起不来：探测接口仍要能看
        time.sleep(3600)


if __name__ == "__main__":
    main()

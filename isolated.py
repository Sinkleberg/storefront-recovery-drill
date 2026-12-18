"""Pinned isolated WordPress and MariaDB runtime for the storefront drill."""

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import subprocess
import time
import threading

ROOT = Path(__file__).resolve().parent
WORDPRESS = "docker.io/library/wordpress@sha256:5d2c212561c4b5442ebc4d98933a9cbadcf3dee8888ed3fd9ed44667c27cc905"
DATABASE = "docker.io/library/mariadb@sha256:d769e37960821dfdcf096954f6e7ac89f747e116c1bba98e48edd265dfc7deae"
PLUGIN_SHA256 = "3b1bbe109a0ab653863a6c8b4ccbdf75c519fd5ebf51151c54b8ca37b325f242"
LABEL = "org.openai.juicer.storefront-recovery"
CONTEXT = "desktop-linux"
LOCKDOWN = (
    "define('WP_HTTP_BLOCK_EXTERNAL', true);"
    "define('DISABLE_WP_CRON', true);"
    "define('AUTOMATIC_UPDATER_DISABLED', true);"
    "define('DISALLOW_FILE_MODS', true);"
)


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def invoke(args, *, payload=None, timeout=45, check_exit=True):
    # Keep credentials passed to the disposable containers out of exception and receipt text.
    try:
        call = subprocess.run(args, input=payload, capture_output=True, text=not isinstance(payload, bytes), timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("Local command timed out") from None
    if check_exit and call.returncode != 0:
        error = call.stderr.decode("utf-8", errors="replace") if isinstance(call.stderr, bytes) else call.stderr
        raise RuntimeError(f"Local command failed (exit {call.returncode}): {error.strip()[-240:]}")
    return call


class Store:
    def __init__(self, name):
        check(re.fullmatch(r"wcdrill-lab-[a-f0-9]{12}", name), "Invalid owned fixture name")
        self.token = name
        self.db = name + "-db"
        self.wp = name + "-wp"
        self.net = name + "-net"
        self.tag = f"{LABEL}={name}"
        self.created = False
        self.relay = None

    def docker(self, *args, **kwargs):
        return invoke(["docker", "--context", CONTEXT, *args], **kwargs)

    def preflight(self):
        active = self.docker("context", "inspect", CONTEXT, "--format", "{{.Endpoints.docker.Host}}").stdout.strip()
        check(active == "npipe:////./pipe/dockerDesktopLinuxEngine", "Required local Docker Desktop named pipe unavailable")
        self.docker("image", "inspect", WORDPRESS)
        self.docker("image", "inspect", DATABASE)
        for kind, name in (("container", self.db), ("container", self.wp), ("network", self.net)):
            answer = self.docker(kind, "inspect", name, check_exit=False)
            check(answer.returncode != 0, f"Owned resource name collision: {kind}")

    def wait_for(self, label, probe, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if probe():
                return
            time.sleep(.4)
        raise TimeoutError(label)

    def start(self, plugin, parents):
        self.preflight()
        self.docker("network", "create", "--internal", "--label", self.tag, self.net)
        self.created = True
        root_key, app_key = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.docker("run", "-d", "--pull=never", "--name", self.db, "--label", self.tag,
                    "--network", self.net, "--network-alias", "db", "--cpus", "0.75",
                    "--memory", "832m", "--memory-swap", "832m", "--pids-limit", "120",
                    "--tmpfs", "/var/lib/mysql:rw,nosuid,size=536870912",
                    "--tmpfs", "/tmp:rw,nosuid,size=134217728",
                    "-e", "MARIADB_DATABASE=labstore", "-e", "MARIADB_USER=labapp",
                    "-e", f"MARIADB_PASSWORD={app_key}", "-e", f"MARIADB_ROOT_PASSWORD={root_key}", DATABASE)
        self.docker("run", "-d", "--pull=never", "--name", self.wp, "--label", self.tag,
                    "--network", self.net, "--cpus", "1.5",
                    "--memory", "1024m", "--memory-swap", "1024m", "--pids-limit", "120",
                    "--tmpfs", "/var/www/html:rw,nosuid,size=536870912",
                    "--tmpfs", "/tmp:rw,nosuid,size=134217728",
                    "-e", "WORDPRESS_DB_HOST=db", "-e", "WORDPRESS_DB_NAME=labstore",
                    "-e", "WORDPRESS_DB_USER=labapp", "-e", f"WORDPRESS_DB_PASSWORD={app_key}",
                    "-e", "WORDPRESS_CONFIG_EXTRA=" + LOCKDOWN, WORDPRESS)
        bindings = json.loads(self.docker("container", "inspect", self.wp, "--format", "{{json .NetworkSettings.Ports}}").stdout)
        check(not any(bindings.values()), "The WordPress container must have no published port")
        attached = json.loads(self.docker("container", "inspect", self.wp, "--format", "{{json .NetworkSettings.Networks}}").stdout)
        check(list(attached) == [self.net], "Unexpected attached networks")
        check(self.docker("network", "inspect", self.net, "--format", "{{.Internal}}").stdout.strip() == "true", "Fixture network is not internal")
        for name in (self.wp, self.db):
            data, = json.loads(self.docker("container", "inspect", name).stdout)
            conf = data["HostConfig"]
            check(not conf["Privileged"] and not conf["Binds"] and not conf["PortBindings"]
                  and not conf.get("DeviceRequests") and all(m["Type"] == "tmpfs" for m in data["Mounts"]),
                  "Unexpected Docker binding, device or storage")
        self.wait_for("Database bootstrap", lambda: self.docker(
            "exec", self.db, "mariadb-admin", "--protocol=tcp", "--host=127.0.0.1", "ping",
            check_exit=False).returncode == 0, 90)
        self.wait_for("WordPress files", lambda: self.docker(
            "exec", self.wp, "test", "-f", "/var/www/html/wp-config.php", check_exit=False).returncode == 0, 90)
        self.docker("exec", self.wp, "touch", "/tmp/juicer-owned-store")
        self.put_file(ROOT / "store.php", "/tmp/store.php")
        self.docker("exec", self.wp, "php", "-l", "/tmp/store.php")
        self.put_file(ROOT / "relay.php", "/tmp/relay.php")
        self.docker("exec", self.wp, "php", "-l", "/tmp/relay.php")
        self.start_relay()
        for slug in ("stillform", "atelier"):
            theme = "/var/www/html/wp-content/themes/" + slug
            self.docker("exec", self.wp, "mkdir", theme)
            for path in sorted((ROOT / "themes" / slug).iterdir()):
                self.put_file(path, theme + "/" + path.name)
        for name in ("fjord-lamp.jpg", "terra-vase.jpg"):
            self.put_file(ROOT / "images" / name, "/tmp/" + name)
        self.put_file(plugin, "/tmp/woocommerce.zip")
        self.docker("exec", self.wp, "php", "-r",
                    "$z=new ZipArchive(); if($z->open('/tmp/woocommerce.zip')!==true || "
                    "!$z->extractTo('/var/www/html/wp-content/plugins'))exit(2);", timeout=80)
        check(self.php("install", {"origin": self.origin, "password": secrets.token_urlsafe(24)})["status"] == "installed",
              "WordPress core installation failed")
        self.php("activate")
        return self.php("seed", {"parents": parents}, timeout=190)

    def put_file(self, path, destination):
        self.docker("exec", "-i", self.wp, "sh", "-ceu", 'cat > "$1"', "fixture-path", destination,
                    payload=path.read_bytes(), timeout=45)

    def start_relay(self):
        store = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if (self.headers.get("Host") != store.host or not self.path.startswith("/")
                        or self.path.startswith("//")):
                    self.send_error(400)
                    return
                try:
                    data = json.loads(store.docker(
                        "exec", "-i", store.wp, "php", "/tmp/relay.php",
                        payload=json.dumps({"method": self.command, "path": self.path, "host": store.host}),
                        timeout=20,
                    ).stdout)
                except (RuntimeError, ValueError):
                    self.send_error(502)
                    return
                body = base64.b64decode(data["body"], validate=True)
                self.send_response(data["code"])
                for key, value in data["headers"].items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            do_HEAD = do_GET

            def log_message(self, *_):
                pass

        self.relay = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:" + str(self.relay.server_port)
        self.origin = "http://" + self.host
        threading.Thread(target=self.relay.serve_forever, daemon=True).start()

    def php(self, action, data=None, expected=0, timeout=90):
        result = self.docker("exec", "-i", self.wp, "php", "/tmp/store.php", action,
                             payload=json.dumps(data or {}), check_exit=False, timeout=timeout)
        if result.returncode != expected:
            # The CLI emits reason codes; suppress command-line arguments and the secret installer payload.
            raise RuntimeError(f"Fixture {action} returned {result.returncode}: {result.stdout.strip()[-240:]} {result.stderr.strip()[-160:]}")
        return json.loads(result.stdout)

    def cleanup(self):
        active = self.docker("context", "inspect", CONTEXT, "--format", "{{.Endpoints.docker.Host}}").stdout.strip()
        check(active == "npipe:////./pipe/dockerDesktopLinuxEngine", "Refused nonlocal cleanup")
        if self.relay is not None:
            self.relay.shutdown()
            self.relay.server_close()
            self.relay = None
        for name in (self.wp, self.db):
            inspected = self.docker("container", "inspect", name, "--format", "{{json .Config.Labels}}", check_exit=False)
            if inspected.returncode == 0 and json.loads(inspected.stdout).get(LABEL) == self.token:
                if self.docker("container", "inspect", name, "--format", "{{.State.Paused}}").stdout.strip() == "true":
                    self.docker("unpause", name)
                self.docker("rm", "-f", "-v", name)
        inspected = self.docker("network", "inspect", self.net, "--format", "{{json .Labels}}", check_exit=False)
        if inspected.returncode == 0 and json.loads(inspected.stdout).get(LABEL) == self.token:
            self.docker("network", "rm", self.net)

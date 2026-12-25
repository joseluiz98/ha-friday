"""A PyPI of invented libraries, with upload times: the JSON pages that `pypi.Index` and `pypi.PythonFlaws` read, and
the simple index and the files for the real `uv`."""
import hashlib
import io
import json
import subprocess
import tarfile
import threading
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from friday_server_agent.system_ota import flaws as fl
from friday_server_agent.system_ota import pypi

DAY = 86400


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Missing(OSError):
    code = 404


def _metadata(name, version, requires):
    extras = {r.split("extra == '")[1].split("'")[0] for r in requires if "extra ==" in r}
    return (f"Metadata-Version: 2.2\nName: {name}\nVersion: {version}\n"
            + "".join(f"Provides-Extra: {e}\n" for e in sorted(extras))
            + "".join(f"Requires-Dist: {r}\n" for r in requires))


def _wheel(name, version, requires, tag):
    data, info = io.BytesIO(), f"{name.replace('-', '_')}-{version}.dist-info"
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(f"{info}/METADATA", _metadata(name, version, requires))
        z.writestr(f"{info}/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n")
        z.writestr(f"{info}/RECORD", "")
    return data.getvalue()


def _source(name, version, requires):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as t:
        text = _metadata(name, version, requires).encode()
        entry = tarfile.TarInfo(f"{name}-{version}/PKG-INFO")
        entry.size = len(text)
        t.addfile(entry, io.BytesIO(text))
    return data.getvalue()


class LocalPyPI:
    def __init__(self, now):
        self.now, self.files, self.requires, self.vulns = now, {}, {}, []
        self.commands, self.down = [], ()            # `down`: parts of addresses that do not answer
        world = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                kind, _, name = self.path.strip("/").partition("/")
                if kind == "files" and name in world.files:
                    body, mime = world.files[name]["data"], "application/octet-stream"
                elif kind == "simple" and world.of(name):
                    mime = "application/vnd.pypi.simple.v1+json"
                    body = json.dumps({"meta": {"api-version": "1.1"}, "name": name, "files": [
                        {"filename": n, "url": world.url + n, "hashes": {"sha256": f["sha256"]}, "size": len(f["data"]),
                         "upload-time": iso(f["at"]), "yanked": f["yanked"], "requires-python": f["python"] or None}
                        for n, f in world.of(name).items()]}).encode()
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.host = f"http://127.0.0.1:{self._server.server_port}/"
        self.url = self.host + "files/"

    def close(self):
        self._server.shutdown()
        self._server.server_close()

    def of(self, name):
        return {n: f for n, f in self.files.items() if f["name"] == name}

    def publish(self, name, version, *requires, age=30, tag="py3-none-any", yanked=False, python=""):
        """One file, `age` days old. `tag` None: a source package."""
        self.requires.setdefault((name, version), list(requires))
        requires = self.requires[name, version]
        filename = (f"{name.replace('-', '_')}-{version}-{tag}.whl" if tag else f"{name}-{version}.tar.gz")
        data = _wheel(name, version, requires, tag) if tag else _source(name, version, requires)
        self.files[filename] = {"name": name, "version": version, "data": data, "at": self.now - age * DAY,
                                "sha256": hashlib.sha256(data).hexdigest(), "yanked": yanked, "python": python}
        return filename

    def flaw(self, name, affected, *fixed_in, number=1):
        self.vulns.append((name, set(affected), {
            "id": f"GHSA-aaaa-bbbb-{number:04d}", "aliases": [f"CVE-2026-{number:04d}"], "fixed_in": list(fixed_in),
            "withdrawn": None}))

    def page(self, url):
        """The pages of pypi.org, as `web.fetch_page` gives them."""
        if any(part in url for part in self.down):
            raise OSError("down")
        if url == fl.KEV_URL:
            return json.dumps({"vulnerabilities": []}).encode()
        parts = url.removeprefix("https://pypi.org/pypi/").split("/")
        found = self.of(parts[0])
        if len(parts) == 2 and found:
            releases = {}
            for filename, f in found.items():
                releases.setdefault(f["version"], []).append(
                    {"filename": filename, "upload_time_iso_8601": iso(f["at"]), "yanked": f["yanked"],
                     "requires_python": f["python"] or None})
            return json.dumps({"releases": releases}).encode()
        if len(parts) == 3 and (parts[0], parts[1]) in self.requires:
            return json.dumps({"info": {"requires_dist": self.requires[parts[0], parts[1]]}, "vulnerabilities": [
                v for name, affected, v in self.vulns if name == parts[0] and parts[1] in affected]}).encode()
        raise Missing()

    def run(self, cmd, timeout):
        """The real uv, on this index."""
        with open(cmd[cmd.index("compile") + 1], encoding="utf-8") as f:
            self.commands.append((cmd, f.read().split()))
        return subprocess.run([*cmd, "--default-index", self.host + "simple/"], capture_output=True, text=True,
                              timeout=timeout)

    def download(self, url, path, max_bytes=None):
        with open(path, "wb") as f:
            f.write(self.files[url.removeprefix(self.url)]["data"])

    def index(self, folder):
        return pypi.Index(self.page, str(folder))

    def flaws(self, folder):
        return pypi.PythonFlaws(self.page, str(folder))

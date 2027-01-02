"""scripts/check_third_party.py and friday_agent_core.third_party: the inventory of third-party items (spec §10).

Each check runs on a small false repository built in a temporary folder; the last test runs it on the real one.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agents" / "common"))
import check_third_party as ctp  # noqa: E402
from friday_agent_core import third_party as tp  # noqa: E402

CORE = Path("agents/common/friday_agent_core")
INVENTORY = ROOT / CORE / "third_party.json"

def item(name, kind, target="satellite", mode="auto", source="upstream of the test", test="a test",
         way_back="the previous set", board=None, stage=1, installs=None):
    out = {"name": name, "target": target, "kind": kind, "source": source, "mode": mode, "test": test,
           "way_back": way_back, "board": board, "stage": stage}
    if kind == "file":
        out["installs"] = ["/opt/invented/" + name.rsplit("/", 1)[-1]] if installs is None else installs
    return out


class FalseRepo:
    """A temporary repository: `files` maps a path to its text; the inventory and the vault manifest are written too."""

    def __init__(self, files, items=(), vault=None):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (self.root / CORE).mkdir(parents=True, exist_ok=True)
        (self.root / CORE / "third_party.json").write_text(
            json.dumps({"schema": 1, "items": list(items)}), encoding="utf-8")
        (self.root / "vault").mkdir(exist_ok=True)
        (self.root / "vault" / "manifest.json").write_text(json.dumps({"files": vault or {}}), encoding="utf-8")

    def check(self):
        return ctp.check(self.root)

    def close(self):
        self._tmp.cleanup()


def dependabot_gaps(items, declared, dependabot_text):
    """One line for each ota pip item that no requirements file declares in a folder that dependabot reads."""
    pip_dirs = {"/" + d.strip("/") for eco, d in
                re.findall(r'package-ecosystem: "(\w+)"\s+directory: "([^"]+)"', dependabot_text) if eco == "pip"}
    gaps = []
    for it in items:
        if it["kind"] != "pip" or it["mode"] != "ota":
            continue
        places = declared.get((ctp.norm(it["name"]), it["target"]), [])
        if not places:
            gaps.append(f"{it['name']} ({it['target']}) is in no requirements file")
        for place in places:
            folder = "/" + Path(place.split(":", 1)[0]).parent.as_posix()
            if folder not in pip_dirs:
                gaps.append(f"{it['name']} ({it['target']}) is in {place}, a folder dependabot does not read")
    return gaps


class CheckTests(unittest.TestCase):
    def repo(self, files, items=(), vault=None):
        r = FalseRepo(files, items, vault)
        self.addCleanup(r.close)
        return r

    def test_declared_fake_repo_passes(self):
        r = self.repo({
            "satellite/image/customize-chroot.sh": "apt-get install -y -q --no-install-recommends curl\n",
            "satellite/program/app.py": "import directlib\n",
            "satellite/program/requirements.lock": "directlib==1.0\n",
            "satellite/image/build.sh": 'BASE=https://example.org/dl/image-2026.img.xz\ncurl -fL -o "$F" "$BASE"\n',
        }, items=[item("curl", "apt"), item("directlib", "pip"),
                  item("example base image", "image", source="https://example.org/dl/image-2026.img.xz")])
        self.assertEqual(r.check(), [])

    def test_new_apt_package_without_declaration_fails(self):
        r = self.repo({"satellite/image/customize-chroot.sh":
                       "apt-get install -y -q --no-install-recommends curl \\\n  newpkg\n"},
                      items=[item("curl", "apt")])
        problems = r.check()
        self.assertTrue(any("newpkg" in p for p in problems), problems)

    def test_new_pip_line_in_a_lock_fails_only_when_direct(self):
        files = {"satellite/program/requirements.lock": "directlib==1.0\nindirectlib==2.0\n",
                 "satellite/program/app.py": "import directlib\n"}
        problems = self.repo(files).check()
        self.assertTrue(any("directlib" in p for p in problems), problems)
        self.assertFalse(any("indirectlib" in p for p in problems), problems)
        self.assertEqual(self.repo(files, items=[item("directlib", "pip")]).check(), [])

    def test_curl_of_a_binary_fails(self):
        r = self.repo({"satellite/image/fetch.sh":
                       'curl -fL -o "$OUT" "https://example.org/files/thing-2026.img.xz"\n'})
        problems = r.check()
        self.assertTrue(any("thing-2026.img.xz" in p for p in problems), problems)

    def test_vault_file_with_a_public_source_fails(self):
        vault = {"satellite/program/vendor/v.onnx": {"sha256": "0", "size": 1,
                                                     "source": "https://example.org/v.onnx (MIT)"}}
        problems = self.repo({}, vault=vault).check()
        self.assertTrue(any("satellite/program/vendor/v.onnx" in p for p in problems), problems)
        declared = [item("satellite/program/vendor/v.onnx", "file", stage=2, mode="notice")]
        self.assertEqual(self.repo({}, items=declared, vault=vault).check(), [])

    def test_an_exception_without_a_reason_fails_the_check(self):
        rules = {"schema": 1, "overrides": [{"requirement": "gone ; sys_platform == 'never'", "reason": ""}],
                 "source_only": [{"name": "oldlib"}]}
        r = self.repo({str(CORE / "python_exceptions.json"): json.dumps(rules)})
        problems = "\n".join(r.check())
        self.assertIn("gone", problems)
        self.assertIn("oldlib", problems)

    def test_incomplete_item_fails(self):
        empty_source = item("curl", "apt", source="")
        no_way_back = item("curl", "apt")
        del no_way_back["way_back"]
        for bad, field in ((empty_source, "source"), (no_way_back, "way_back")):
            with self.subTest(field=field):
                problems = self.repo({}, items=[bad]).check()
                self.assertTrue(any(field in p and "curl" in p for p in problems), problems)

    def test_declared_item_that_nothing_uses_fails(self):
        problems = self.repo({}, items=[item("unused-pkg", "apt")]).check()
        self.assertTrue(any("unused-pkg" in p for p in problems), problems)

    def test_satellite_apt_items_count_as_installed_when_the_image_reads_the_list(self):
        script = 'PKGS=$(cat $P/apt-packages.txt)\napt-get install -y -q $PKGS\n'
        items = [item("curl", "apt")]
        self.assertEqual(self.repo({"satellite/image/customize-chroot.sh": script}, items=items).check(), [])
        self.assertTrue(any("curl" in p for p in self.repo({}, items=items).check()))

    def test_naming_the_list_without_installing_it_is_not_enough(self):
        for files in ({"satellite/image/other.sh": "echo apt-packages.txt\n"},
                      {"satellite/image/customize-chroot.sh": "# PKGS=$(cat $P/apt-packages.txt)\n"
                                                              "PKGS=$(cat $P/apt-packages.txt)\n"}):
            with self.subTest(files=files):
                problems = self.repo(files, items=[item("curl", "apt")]).check()
                self.assertTrue(any("curl" in p for p in problems), problems)

    def test_a_base_image_in_an_arg_is_read_from_its_default(self):
        r = self.repo({"server/image/Dockerfile": "ARG BASE=python:3.13-slim\nFROM ${BASE}\nRUN echo\n"})
        self.assertTrue(any("base image python:3.13-slim " in p for p in r.check()), r.check())

    def test_undeclared_base_image_of_a_dockerfile_fails(self):
        r = self.repo({"server/image/Dockerfile": "FROM python:3.13-slim\nRUN echo\n"})
        problems = r.check()
        self.assertTrue(any("python:3.13-slim" in p for p in problems), problems)

    def test_pip_name_in_a_dockerfile_needs_declaration(self):
        dockerfile = 'FROM python:3.13-slim\nRUN pip install --no-cache-dir "faster-whisper==1.2.1" numpy==2.5.4\n'
        problems = self.repo({"server/asr/Dockerfile": dockerfile}, items=[item("numpy", "pip", target="server")]).check()
        self.assertTrue(any("faster-whisper" in p for p in problems), problems)
        self.assertFalse(any("numpy" in p for p in problems), problems)

    def test_a_pin_in_a_requirements_file_needs_declaration_and_an_install_with_dash_r_does_not(self):
        files = {"server/aec/requirements.txt": "# the image's pins\n-r base.txt\nlivekit==1.1.21\n",
                 "server/aec/Dockerfile": "COPY requirements.txt /w/\n"
                                          "RUN pip install --no-cache-dir -r requirements.txt\n"}
        problems = self.repo(files).check()
        self.assertTrue(any("livekit" in p for p in problems), problems)
        self.assertFalse(any("base.txt" in p or "Dockerfile" in p for p in problems), problems)
        self.assertEqual(self.repo(files, items=[item("livekit", "pip", target="server")]).check(), [])

    def test_the_satellite_list_is_the_old_list_plus_the_two_new_packages(self):
        """The image installed these 15 packages by hand in customize-chroot.sh before the inventory; 2 are new (spec §8.1)."""
        before = ["python3", "python3-venv", "python3-pip", "alsa-utils", "libasound2-plugins", "libportaudio2",
                  "libusb-1.0-0", "rsync", "openssh-client", "libavahi-compat-libdnssd1", "libpipewire-0.3-0t64",
                  "ca-certificates", "curl", "xz-utils", "network-manager"]
        inventory = tp.load()
        self.assertEqual(tp.required_packages(inventory, None), sorted(before + ["dpkg-repack", "python3-usb"]))

    def test_the_real_repository_passes(self):
        self.assertEqual(ctp.check(ROOT), [])


class GapTests(unittest.TestCase):
    """Review 1, I1 to I5: each form of a new dependency that got through."""
    repo = CheckTests.repo

    def assertFlagged(self, files, needle, items=(), vault=None):
        problems = self.repo(files, items=items, vault=vault).check()
        self.assertTrue(any(needle in p for p in problems), f"{files}: {problems}")

    def assertClean(self, files, items=(), vault=None):
        self.assertEqual(self.repo(files, items=items, vault=vault).check(), [], files)

    def test_apt_forms(self):
        for command, needle in (("apt-get -y install mutant-a", "mutant-a"),
                                ("apt-get -o Dpkg::Use-Pty=0 -q install mutant-a", "mutant-a"),
                                ('apt-get install -y "mutant-b"', "mutant-b"),
                                ("apt-get install -y mutant-c=1.0", "mutant-c"),
                                ("apt-get install -y mutant-c/trixie-backports", "mutant-c"),
                                ("apt-get install -y $MORE", "$MORE"),
                                ('apt-get install -y "${EXTRA[@]}"', "EXTRA"),
                                ("apt-get install -y -q --no-install-recommends $PKGS", "$PKGS")):
            with self.subTest(command=command):
                self.assertFlagged({"satellite/image/x.sh": command + "\n"}, needle)

    def test_apt_redirections_and_comments_are_not_packages(self):
        self.assertClean({"satellite/image/x.sh": "# apt-get install mutant-z\n"
                                                  "apt-get install -y curl >/dev/null 2>&1) || true\n"},
                         items=[item("curl", "apt")])

    def test_the_package_list_line_is_excepted_only_where_it_reads_the_list(self):
        line = "apt-get install -y -q --no-install-recommends $PKGS\n"
        script = "PKGS=$(cat $P/apt-packages.txt)\n" + line
        self.assertClean({"satellite/image/customize-chroot.sh": script})
        self.assertFlagged({"satellite/image/customize-chroot.sh": script, "satellite/image/y.sh": line}, "$PKGS")

    def test_npm_forms(self):
        for files, needle in (({"satellite/x.sh": "npm install -g mutant-d\n"}, "mutant-d"),
                              ({"server/image/Dockerfile": "RUN npm i -g mutant-d@1.2.3\n"}, "mutant-d"),
                              ({"server/x.sh": "npm install @scope/mutant-d@1\n"}, "@scope/mutant-d"),
                              ({"server/x.sh": "npm install -g $TOOL\n"}, "$TOOL"),
                              ({"server/image/package.json": '{"dependencies": {"mutant-d": "1.0.0"}}'}, "mutant-d")):
            with self.subTest(files=files):
                self.assertFlagged(files, needle)

    def test_declared_npm_passes_and_an_unused_one_fails(self):
        items = [item("used", "npm", target="server")]
        files = {"server/image/package.json": '{"dependencies": {"used": "1.0.0"}}'}
        self.assertClean(files, items=items)
        self.assertFlagged(files, "leftover", items=items + [item("leftover", "npm", target="server")])

    def test_pip_forms(self):
        for files in ({"satellite/x.sh": "pip install mutant-e\n"},
                      {"satellite/migrations/0099_x.sh": '"$VENV/bin/pip" install -q mutant-e==1.0\n'},
                      {"agents/satellite/x.sh": 'nice -n 10 "$VENV/bin/pip" install -q --no-deps mutant-e\n'},
                      {"server/x.sh": "python3 -m pip install 'mutant-e>=1'\n"},
                      {"server/image/Dockerfile": "RUN /opt/pc/bin/pip install -c /opt/x.lock mutant-e\n"}):
            with self.subTest(files=files):
                self.assertFlagged(files, "mutant-e")
        self.assertFlagged({"server/x.sh": "pip install $EXTRA\n"}, "$EXTRA")

    def test_the_image_that_the_system_ota_builds_takes_no_version_of_the_day(self):
        """Nobody looks at that build, and what came out this morning did not wait its week."""
        items = [item("lib", "pip", target="server"), item("tool", "npm", target="server")]
        image, tool = "server/image/Dockerfile", {"server/image/package.json": '{"dependencies": {"tool": "1.0.0"}}'}
        for line in ("pip install --upgrade pip", "pip install --no-build-isolation lib",
                     "pip install --no-build-isolation 'lib>=1'", "npm install -g tool@1.0.0", "npm install",
                     "pip install -c x.lock -r requirements.txt"):       # pip fetches what builds a source package
            with self.subTest(line=line):
                self.assertFlagged({image: f"RUN pip install --require-hashes -r r.txt lib==1.0 && {line}\n", **tool},
                                   f"{image}:1: ", items=items)
        self.assertClean({image: "RUN npm ci && pip install --require-hashes -r r.txt \\\n"
                                 " && pip install --no-build-isolation -c x.lock lib==1.0\n", **tool}, items=items)

    def test_pip_option_values_are_not_packages(self):
        self.assertClean({"satellite/x.sh": '"$D/venv/bin/pip" install -q --find-links "$W" '
                                            '-r "$R/program/requirements.lock" -c $C\n'})

    def test_download_forms(self):
        for command, needle in (("wget https://x.example/mutant-f.bin", "mutant-f.bin"),
                                ("curl https://x.example/mutant-g.sh | sh", "mutant-g.sh"),
                                ("curl -fsSL https://get.mutant.example | sudo bash", "get.mutant.example"),
                                ("curl -s https://x.example/mutant-h.tgz | tar -xz -C /opt", "mutant-h.tgz"),
                                ("curl -s https://x.example/mutant-i.bin > /opt/i", "mutant-i.bin"),
                                ("curl -OL https://x.example/mutant-j.bin", "mutant-j.bin"),
                                ("git clone --depth 1 https://x.example/org/mutant-k.git /opt/k", "mutant-k")):
            with self.subTest(command=command):
                self.assertFlagged({"satellite/x.sh": command + "\n"}, needle)
                url = re.search(r"https://\S+", command).group(0)
                self.assertClean({"satellite/x.sh": command + "\n"},
                                 items=[item("mutant", "file", source=url, stage=2)])

    def test_status_checks_are_not_downloads(self):
        self.assertClean({"server/x.sh": 'curl -fsk -o /dev/null https://x.example/health\n'
                                         'curl -s https://x.example/api/state\n'
                                         'curl -s http://127.0.0.1:8700/status > "$OUT"\n'})

    def test_a_reused_basename_is_not_covered(self):
        declared = [item("satellite/program/vendor/v.onnx", "file", source="https://good.example/v.onnx", stage=2)]
        self.assertFlagged({"satellite/x.sh": "wget https://evil.example/v.onnx\n"}, "v.onnx", items=declared)
        self.assertFlagged({}, "satellite/models2/v.onnx", items=declared,
                           vault={"satellite/models2/v.onnx": {"source": "https://evil.example/v.onnx"}})

    def test_files_without_extension_are_read_by_their_shebang(self):
        self.assertFlagged({"agents/satellite/friday-x-apply": "#!/bin/sh\napt-get install -y mutant-a\n"},
                           "mutant-a")
        self.assertFlagged({"agents/satellite/friday-y-apply": "#!/usr/bin/env python3\nimport mutantlib\n"},
                           "mutantlib")

    def test_a_declaration_covers_its_own_target_only(self):
        server = {"server/aec/Dockerfile": "RUN apt-get install -y curl && pip install lib\n"}
        satellite = {"satellite/x.sh": "apt-get install -y curl\n", "satellite/program/a.py": "import lib\n"}
        items = [item("curl", "apt", target="server"), item("lib", "pip", target="server")]
        self.assertClean(server, items=items)
        for needle in ("apt package curl", "library lib"):
            self.assertFlagged(satellite, needle, items=items)
        self.assertFlagged(server, "apt item curl", items=[item("curl", "apt"), item("lib", "pip", target="server")])

    def test_a_product_import_that_is_not_ours_needs_a_declaration_without_a_lock(self):
        for code in ("    import mutantlib  # optional\n", "import os, mutantlib\n", "from mutantlib.sub import x\n"):
            with self.subTest(code=code):
                self.assertFlagged({"satellite/program/a.py": "def f():\n" + code}, "mutantlib")
        self.assertClean({"satellite/program/a.py": "import os, json\nimport b\nfrom c import d\n"
                                                    "from . import e\n",
                          "satellite/program/b.py": "", "satellite/program/c/__init__.py": ""})

    def test_imports_of_a_vendored_file_are_read(self):
        self.assertFlagged({"satellite/program/vendor/x.py": "import mutantlib\n"}, "mutantlib")

    def test_imports_of_a_vault_python_file_come_from_the_table(self):
        vault = {"satellite/program/vendor/xvf_host.py": {"source": "tools/x/xvf_host.py"}}
        self.assertFlagged({}, "libusb-package", vault=vault)
        self.assertFlagged({}, "satellite/program/vendor/new.py",
                           vault={"satellite/program/vendor/new.py": {"source": "tools/x/new.py"}})

    def test_vault_file_with_a_bare_host_as_source_fails(self):
        vault = {"server/models/m.onnx": {"source": "tools/export.py from huggingface.co/org/model (Apache-2.0)"}}
        self.assertFlagged({}, "server/models/m.onnx", vault=vault)
        self.assertClean({}, vault=vault, items=[item("server/models/m.onnx", "file", target="server", stage=2)])

    def test_firmware_and_stage_three_items_need_no_use(self):
        self.assertClean({}, items=[item("linux-image-x", "apt", stage=3), item("Board firmware", "firmware", stage=3)])

    def test_a_file_item_needs_absolute_installs(self):
        for installs in ([], ["relative/path"], "/not/a/list"):
            with self.subTest(installs=installs):
                self.assertFlagged({}, "installs", items=[item("f", "file", stage=2, installs=installs)])


class RealInventoryTests(unittest.TestCase):
    """The rows that the review asked for, and statements of the inventory that can be checked."""

    def setUp(self):
        self.items = {(i["name"], i["target"]): i for i in tp.load()}

    def test_the_firmware_rows_of_spec_section_4(self):
        for name, mode in (("linux-image-rpi-v8", "auto"), ("raspi-firmware", "auto"), ("firmware-brcm80211", "auto"),
                           ("XVF3800 board firmware", "button"), ("Jabra speakerphone firmware", "notice")):
            with self.subTest(name=name):
                it = self.items[(name, "satellite")]
                self.assertEqual((it["mode"], it["stage"]), (mode, 3))
        for name in ("linux-image-rpi-v8", "raspi-firmware", "firmware-brcm80211"):
            self.assertNotIn(name, tp.required_packages(tp.load(), None))

    def test_the_libraries_and_the_model_that_were_absent(self):
        for key in (("libusb-package", "satellite"), ("smbus2", "satellite"), ("av", "satellite"),
                    ("server/models/ecapa_voxceleb.onnx", "server")):
            with self.subTest(key=key):
                self.assertIn(key, self.items)

    def test_each_ota_pip_item_is_in_a_requirements_file_that_dependabot_reads(self):
        text = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        self.assertEqual(dependabot_gaps(tp.load(), ctp.requirement_uses(ROOT), text), [])

    def test_an_ota_item_of_any_target_without_a_dependabot_file_is_a_gap(self):
        text = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        items = [{"name": "invented-lib", "kind": "pip", "target": "satellite", "mode": "ota"}]
        gaps = dependabot_gaps(items, {}, text)
        self.assertEqual(len(gaps), 1, gaps)
        self.assertIn("invented-lib", gaps[0])

    def test_an_ota_item_in_a_folder_dependabot_does_not_read_is_a_gap(self):
        text = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        items = [{"name": "invented-lib", "kind": "pip", "target": "server", "mode": "ota"}]
        gaps = dependabot_gaps(items, {("invented-lib", "server"): ["server/invented/requirements.txt:1"]}, text)
        self.assertEqual(len(gaps), 1, gaps)

    def test_a_pip_item_that_names_verify_image_is_in_its_import_line(self):
        text = (ROOT / "satellite/image/verify_image.sh").read_text(encoding="utf-8")
        line = re.search(r'"import (spake2[^"]*)"', text).group(1)
        imported = {m.strip() for m in line.split(",")}
        module = {"pyusb": "usb", "libusb-package": "libusb_package",
                  "ai-edge-litert": "ai_edge_litert.interpreter", "webrtc-noise-gain": "webrtc_noise_gain"}
        for (name, target), it in self.items.items():
            if it["kind"] == "pip" and target == "satellite" and "verify_image" in it["test"]:
                self.assertIn(module.get(name, name), imported)

    def test_each_server_apt_item_names_the_dockerfile_and_release_that_install_it(self):
        for dockerfile, release in (("server/image/Dockerfile", "trixie"), ("server/aec/Dockerfile", "trixie")):
            text = (ROOT / dockerfile).read_text(encoding="utf-8")
            for name, places in ctp.apt_uses(ROOT).items():
                if any(rel.startswith(dockerfile + ":") for rel in places):
                    source = self.items[(name, "server")]["source"]
                    self.assertIn(release, source, name)
                    self.assertIn(dockerfile, source, name)
            self.assertTrue(text)

    def test_declared_files_are_absolute_paths_on_the_satellite(self):
        files = tp.declared_files(tp.load())
        self.assertIn("/usr/local/bin/sendspin-cli", files)
        self.assertIn("/opt/friday/current/program/vendor/xvf_host.py", files)
        self.assertTrue(all(f.startswith("/") for f in files), files)

    def test_base_packages_are_next_to_the_inventory(self):
        base = tp.base_packages()
        self.assertIn("raspi-firmware", base)
        self.assertNotIn("", base)


class ImageScriptTests(unittest.TestCase):
    def test_stage_stops_when_the_package_list_is_empty(self):
        text = (ROOT / "satellite/image/stage.sh").read_text(encoding="utf-8")
        snippet = re.search(r"<<'PY'\n(.*?)\nPY\n", text, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "third_party.json"
            empty.write_text(json.dumps({"schema": 1, "items": []}), encoding="utf-8")
            r = subprocess.run([sys.executable, "-I", "-", str(ROOT / CORE / "third_party.py"), str(empty)],
                               input=snippet, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def _verify(self, tmp, **env):
        sudo = Path(tmp) / "sudo"
        # like chroot: it reads what stands on stdin, and here no package is installed
        sudo.write_text('#!/bin/sh\ncase "$*" in *"dpkg -s"*) cat >/dev/null ;; esac\nexit 1\n', encoding="utf-8")
        sudo.chmod(0o755)
        base = {k: v for k, v in os.environ.items() if k != "APT_LIST"}
        return subprocess.run(["bash", str(ROOT / "satellite/image/verify_image.sh")], capture_output=True, text=True,
                              env={**base, "MNT": tmp, "SUDO": str(sudo), "TMPDIR": tmp, **env}).stderr

    def test_verify_image_fails_without_the_package_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("APT_LIST", self._verify(tmp))

    def test_verify_image_checks_every_package_of_the_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = Path(tmp) / "list"
            names.write_text("invented-a\ninvented-b\n", encoding="utf-8")
            err = self._verify(tmp, APT_LIST=str(names))
        self.assertIn("package invented-a is not installed", err)
        self.assertIn("package invented-b is not installed", err)


class ThirdPartyModuleTests(unittest.TestCase):
    def test_required_packages_are_the_common_ones_plus_the_board(self):
        items = [item("a", "apt", board=None), item("b", "apt", board="jabra"), item("c", "apt", board="xvf3800"),
                 item("d", "apt", target="server"), item("e", "pip", board=None), item("a", "apt", board=None)]
        self.assertEqual(tp.required_packages(items, "jabra"), ["a", "b"])
        self.assertEqual(tp.required_packages(items, "xvf3800"), ["a", "c"])
        self.assertEqual(tp.required_packages(items, None), ["a"])

    def test_declared_files_are_what_the_satellite_file_items_install(self):
        items = [item("x.py", "file", stage=2, installs=["/opt/b", "/opt/a"]),
                 item("t", "file", target="server", stage=2), item("curl", "apt")]
        self.assertEqual(tp.declared_files(items), ["/opt/a", "/opt/b"])

    def test_load_reads_schema_one_and_refuses_other_schemas(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "third_party.json"
            path.write_text(json.dumps({"schema": 1, "items": [item("curl", "apt")]}), encoding="utf-8")
            self.assertEqual(tp.load(path)[0]["name"], "curl")
            path.write_text(json.dumps({"schema": 2, "items": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                tp.load(path)


if __name__ == "__main__":
    unittest.main()

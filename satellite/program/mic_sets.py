"""One set of voices for each microphone (spec 2026-12-29-since-boot-diagnostics §5): the enrolment recordings, the
verifier of each word, the thresholds and the volume. The XVF3800 and the Jabra hear differently: what one learned
refuses the same person on the other (29/12: 14 of 25 clips accepted, against 24 of 25 with its own enrolment).

The set in use lives where it always did (~/vozes, ~/modelos, config.json). The others wait in ~/mic_sets/<board>.tar.
`activate` runs at the start of the program, before anything reads a voice, because the program starts again at every
plug or unplug. When the new microphone has no set here, the one in use stays ("borrowed") and the agent asks the VM
for the set that another satellite made with it (agent: mic_watch.py).

Only the files of a set move (`cadastro.json` and `atual/` of each person, the verifiers, the settings). All the rest of
~/vozes stays: the old recordings that a voice learning uses, the rejected ones, the caches, the negatives.
Safe against a power cut: the new set is unpacked aside first, and the state names the step to repeat.
Run as `mic_sets.py export` by the nightly upload. Stdlib and the program's own modules only.
"""
import contextlib
import fcntl
import io
import json
import os
import re
import shutil
import sys
import tarfile
import time

import configuracao as cfgmod
import placa

HOME = "/home/jose"
CFG = "/etc/friday-satelite/config.json"
BOARDS = ("xvf3800", "jabra")
SETTINGS = ("limiar_palavra", "limiar_palavra_manual", "limiar_voz_palavra", "limiar_verificador",
            "whisper_min_ratio_db", "quiet_floor_dbfs", "volume", "volume_pct", "volume_alertas")
WORD_SETTINGS = ("limiar", "limiar_manual", "verificador")
VERIFIER = re.compile(r"^[a-z0-9_]{1,40}_verificador\.pkl$")
MEMBER = re.compile(r"^(settings\.json|modelos/[a-z0-9_]{1,40}_verificador\.pkl"
                    r"|vozes/[a-z][a-z_]{0,39}/(cadastro\.json|atual/[A-Za-z0-9_.-]{1,80}))$")
MAX_TOTAL = 300 << 20
LOCK_S = 30.0  # the program and the upload are two processes; a save takes a few seconds


class Refused(ValueError):
    """The set is not one of ours."""


class MicSets:
    def __init__(self, home=HOME, cfg=CFG, now=time.time):
        self.cfg_path, self._now = cfg, now
        self.voices, self.models = os.path.join(home, "vozes"), os.path.join(home, "modelos")
        self.sets = os.path.join(home, "mic_sets")
        self.aside = os.path.join(self.sets, ".new")
        self.state_path = os.path.join(home, "satelite", "estado", "mic_set.json")

    # ---- state: {"mic", "since"} + "borrowed" (the board whose set stands in) + "installing" (a step to repeat)
    def state(self) -> dict:
        try:
            with open(self.state_path) as f:
                st = json.load(f)
            return st if isinstance(st, dict) and st.get("mic") in BOARDS else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, **st) -> None:
        os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
        with open(self.state_path + ".tmp", "w") as f:
            json.dump(st, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.state_path + ".tmp", self.state_path)

    def path(self, board) -> str:
        return os.path.join(self.sets, board + ".tar")

    @contextlib.contextmanager
    def _locked(self):
        os.makedirs(self.sets, mode=0o700, exist_ok=True)
        with open(os.path.join(self.sets, ".lock"), "w") as f:
            end = time.monotonic() + LOCK_S
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > end:
                        raise
                    time.sleep(0.2)
            yield  # closing the file releases it

    # ---- the set in use
    def _people(self):
        try:
            names = sorted(os.listdir(self.voices))
        except OSError:
            return []
        return [n for n in names if not n.startswith("_") and os.path.isfile(os.path.join(self.voices, n, "cadastro.json"))]

    def _files(self):
        """[(name in the set, path)] of the set in use. Recordings in progress, caches and rejected ones stay out."""
        out = []
        for person in self._people():
            base = os.path.join(self.voices, person)
            out.append((f"vozes/{person}/cadastro.json", os.path.join(base, "cadastro.json")))
            now = os.path.join(base, "atual")
            for n in sorted(os.listdir(now)) if os.path.isdir(now) else []:
                out.append((f"vozes/{person}/atual/{n}", os.path.join(now, n)))
        for n in sorted(os.listdir(self.models)) if os.path.isdir(self.models) else []:
            if VERIFIER.match(n):
                out.append((f"modelos/{n}", os.path.join(self.models, n)))
        return [(n, p) for n, p in out if MEMBER.match(n) and os.path.isfile(p)]

    def _settings(self, cfg) -> dict:
        keys = {k: cfg.get(k) for k in SETTINGS}
        keys["limiar_palavra_manual"] = bool(keys["limiar_palavra_manual"])
        return {"keys": keys, "verifier": bool(cfg.get("verificador")),
                "words": {e["nome"]: {k: e[k] for k in WORD_SETTINGS if k in e}
                          for e in cfg.get("palavras_extras") or [] if isinstance(e, dict) and e.get("nome")}}

    def _look(self):
        files, settings = self._files(), self._settings(cfgmod.carregar(self.cfg_path))
        return files, settings, json.dumps(
            [settings, [(n, os.path.getsize(p), os.stat(p).st_mtime_ns) for n, p in files]], sort_keys=True)

    def save(self, board) -> bool:
        """The set in use goes to <board>.tar. False: nothing changed since the last time, or it changed meanwhile (a
        voice learning ended now): then the tar would be a mix, and the next call makes it."""
        files, settings, stamp = self._look()
        seal = self.path(board) + ".stamp"
        try:
            with open(seal) as f:
                if f.read() == stamp and os.path.isfile(self.path(board)):
                    return False
        except OSError:
            pass
        os.makedirs(self.sets, mode=0o700, exist_ok=True)
        tmp = self.path(board) + ".tmp"
        with open(tmp, "wb") as raw:
            os.fchmod(raw.fileno(), 0o600)
            with tarfile.open(fileobj=raw, mode="w") as tar:
                data = json.dumps(settings).encode()
                info = tarfile.TarInfo("settings.json")
                info.size, info.mtime = len(data), int(self._now())
                tar.addfile(info, io.BytesIO(data))
                for name, p in files:
                    tar.add(p, arcname=name, recursive=False)
            raw.flush()
            os.fsync(raw.fileno())
        if self._look()[2] != stamp:
            os.remove(tmp)
            return False
        os.replace(tmp, self.path(board))
        with open(seal, "w") as f:
            f.write(stamp)
        return True

    # ---- another set comes into use
    @staticmethod
    def check(path) -> dict:
        """Reads every member before anything is touched. Returns the settings; raises Refused."""
        try:
            with tarfile.open(path, "r:") as tar:
                members, total = tar.getmembers(), 0
                for m in members:
                    total += m.size
                    if not (m.isfile() and MEMBER.match(m.name)) or ".." in m.name or total > MAX_TOTAL:
                        raise Refused(m.name[:80])
                f = tar.extractfile("settings.json")
                s = json.load(f)
        except (OSError, KeyError, ValueError, tarfile.TarError) as e:
            raise Refused(f"{type(e).__name__}: {e}") from None
        if not (isinstance(s, dict) and isinstance(s.get("keys"), dict) and isinstance(s.get("words"), dict)
                and all(isinstance(w, dict) for w in s["words"].values())):
            raise Refused("settings.json")
        return s

    def _unpack(self, board) -> dict:
        """<board>.tar goes to a folder aside; nothing in use changes. Returns the settings to write; raises Refused."""
        cfg = self._merge(cfgmod.carregar(self.cfg_path), self.check(self.path(board)))
        shutil.rmtree(self.aside, ignore_errors=True)
        for folder in ("vozes", "modelos"):
            os.makedirs(os.path.join(self.aside, folder), mode=0o700)
        with tarfile.open(self.path(board), "r:") as tar:
            for m in tar.getmembers():
                if m.name == "settings.json":
                    continue
                dest = os.path.join(self.aside, m.name)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                with tar.extractfile(m) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
                os.chmod(dest, 0o600)
                os.utime(dest, (m.mtime, m.mtime))
        os.sync()  # on the card before any rename: a cut must not leave empty files under the final names
        return cfg

    def _swap(self, cfg) -> None:
        """The files aside become the set in use: only renames, so a full card does not stop it in the middle."""
        voices, models = os.path.join(self.aside, "vozes"), os.path.join(self.aside, "modelos")
        os.makedirs(self.voices, exist_ok=True)
        people = os.listdir(voices)
        for person in sorted(set(self._people()) | set(people)):
            here, new = os.path.join(self.voices, person), os.path.join(voices, person)
            os.makedirs(here, exist_ok=True)
            shutil.rmtree(os.path.join(here, "atual"), ignore_errors=True)
            if os.path.isdir(os.path.join(new, "atual")):
                os.rename(os.path.join(new, "atual"), os.path.join(here, "atual"))
            if os.path.isfile(os.path.join(new, "cadastro.json")):  # last: it says that the person is known
                os.replace(os.path.join(new, "cadastro.json"), os.path.join(here, "cadastro.json"))
            elif os.path.isfile(os.path.join(here, "cadastro.json")):
                os.remove(os.path.join(here, "cadastro.json"))
            if not os.listdir(here):
                os.rmdir(here)
        got = os.listdir(models)
        for n in os.listdir(self.models):
            if VERIFIER.match(n) and n not in got:
                os.remove(os.path.join(self.models, n))
        for n in got:
            os.replace(os.path.join(models, n), os.path.join(self.models, n))
        cfgmod.gravar(self.cfg_path, cfg)
        os.sync()

    def _merge(self, cfg, settings) -> dict:
        keys = {k: v for k, v in settings["keys"].items() if k in SETTINGS and v is not None}
        extras = []
        for e in cfg.get("palavras_extras") or []:
            saved = settings["words"].get(e.get("nome")) or {}
            e = {k: v for k, v in e.items() if k not in WORD_SETTINGS or k == "limiar"}
            e.update({k: v for k, v in saved.items() if k in WORD_SETTINGS and k != "verificador"})
            if saved.get("verificador"):  # a path of ours, never one that came in the set
                e["verificador"] = os.path.join(self.models, f"{e['nome']}_verificador.pkl")
            extras.append(e)
        try:
            return cfgmod.validar_mudancas(cfg, {
                **keys, "palavras_extras": extras,
                "verificador": os.path.join(self.models, "friday_verificador.pkl") if settings.get("verifier") else None})
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            raise Refused(f"settings: {e}") from None

    def _use(self, board, owner) -> dict:
        try:
            cfg = self._unpack(board)
        except Refused as e:
            self._put_aside(board)
            return dict(self._borrow(board, owner), refused=str(e))
        except OSError as e:  # a full card: the set in use stays whole; tried again at another start
            return dict(self._borrow(board, owner), error=f"{type(e).__name__}: {e}")
        self._write_state(mic=board, since=self._now(), installing=True)
        self._swap(cfg)
        self._write_state(mic=board, since=self._now())
        shutil.rmtree(self.aside, ignore_errors=True)
        return {"mic_set": "installed", "mic": board}

    def _put_aside(self, board) -> None:
        if os.path.isfile(self.path(board)):  # or each start would try it again
            os.replace(self.path(board), self.path(board) + ".refused")

    def _borrow(self, board, owner) -> dict:
        self._write_state(mic=board, since=self._now(), **({} if owner == board else {"borrowed": owner}))
        return {"mic_set": "borrowed", "mic": board, "from": owner}

    def activate(self, board) -> dict | None:
        """The report line, or None when there is nothing to do."""
        if board not in BOARDS:
            return None
        with self._locked():
            return self._activate(board)

    def _activate(self, board) -> dict | None:
        st = self.state()
        if not st:  # the first start with this code: what is here was made with this microphone
            self._write_state(mic=board, since=self._now())
            return {"mic_set": "first", "mic": board}
        if any(os.path.isdir(os.path.join(self.voices, p, "anterior")) for p in self._people()):
            return {"mic_set": "postponed", "why": "a voice learning was cut; the next start does it"}
        if st.get("installing"):  # a cut in the middle: the set in use is not whole; the same step again
            try:
                self._swap(self._unpack(st["mic"]))
            except Refused:  # it was good when the step began: a damaged card. What is here is all there is
                self._put_aside(st["mic"])
            st = {"mic": st["mic"]}
            self._write_state(mic=st["mic"], since=self._now())
        owner, ready = st.get("borrowed") or st["mic"], os.path.isfile(self.path(board))
        if st["mic"] == board and not (st.get("borrowed") and ready):
            return None
        if owner == board and not ready:  # its own set never left
            self._write_state(mic=board, since=self._now())
            return {"mic_set": "back", "mic": board}
        if not st.get("borrowed"):  # a borrowed set was saved when its own microphone left
            self.save(owner)
        return self._use(board, owner) if ready else self._borrow(board, owner)

    def learned(self, board) -> None:
        """A voice learning was approved with this microphone: the set is its own from now on. Never raises."""
        st = self.state()
        if board in BOARDS and st and (st["mic"] != board or st.get("borrowed") or st.get("installing")):
            try:
                self._write_state(mic=board, since=self._now())
            except OSError as e:
                print(json.dumps({"mic_set": "failed", "error": f"{type(e).__name__}: {e}"}), flush=True)

    def export(self) -> str | None:
        """The upload: the set in use is saved under the microphone that made it. Returns that board."""
        with self._locked():
            st = self.state()
            if not st or st.get("installing"):
                return None
            if not st.get("borrowed"):
                self.save(st["mic"])
            return st.get("borrowed") or st["mic"]


def at_start(sets=None, board=None) -> None:
    """Never stops the program: with a failure the set in use stays, and one line tells why."""
    try:
        line = (sets or MicSets()).activate(board or placa.ler_placa())
    except Exception as e:  # noqa: BLE001
        line = {"mic_set": "failed", "error": f"{type(e).__name__}: {e}"}
    if line:
        print(json.dumps(line, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["export"]:
        print(MicSets().export() or "")

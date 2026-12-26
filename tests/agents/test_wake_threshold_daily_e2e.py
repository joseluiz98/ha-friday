"""End to end: one voice learning, from the verifier file to the next morning's threshold change (owner, 19/12;
spec 2026-12-19-wake-threshold-daily-apply, "End-to-end desk test").

Every hop runs its real code, in one process, on temp folders and plain-http loopback servers:

  verifier file (hop 1)
    -> satellite agent `wake_rates.upload` (hop 2) -> VM `wake_rates.add_routes` upload route -> queue
    -> VM `run_queued` with the real `rates` and `choose` (hop 3; only the two containers are replaced)
    -> next morning: the Pi program's daily step (`Satelite._limiar_diario_passo`, hop 4) on a worker thread, the real
       `_agente` (urllib) -> the real loopback app (`local.make_app`) -> satellite agent `wake_rates.result`/`upload`
       -> the VM routes; then the config on disk, the notice and the journal line.

Why here: this folder runs on the VM under pytest (python:3.14-slim, aiohttp) with the sockets enabled; the three code
bases (Pi program, satellite agent, server agent) only meet in one process here. HAOS has no aiohttp and
`satellite/program` has no server agent, so neither of the other two test runs could host it.

Hop 1 is a verifier FILE made once by the real learning on generated sounds (the fixture): the real learning
(`treino_verificador`) needs numpy, scikit-learn and openWakeWord, which this container lacks. `test_hop1_*` says so out loud.
"""
import asyncio
import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import pickle
import sys
from pathlib import Path
from unittest import mock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

ROOT = Path(__file__).resolve().parents[2]
for sub in ("agents/server", "agents/satellite", "agents/common"):
    sys.path.insert(0, str(ROOT / sub))
from friday_satellite_agent import local, wake_rates as sat_wr  # noqa: E402
from friday_server_agent import voice_decisions as vd, wake_rates as vm_wr  # noqa: E402

# The Pi program and its hardware fakes come last: its fakes module `setdefault`s fake numpy/aiohttp into sys.modules.
sys.path.append(str(ROOT / "satellite" / "program"))
import test_satelite_ligacao as tsl  # noqa: E402  (the module, not its classes: pytest must not collect them here)

fs = tsl.fs
SAT = "sat-cccccc"
TOKEN = "tok"
LOCAL_PASSWORD = "local-pass"
NIGHT = datetime.datetime(2026, 12, 20, 3, 0).timestamp()
MORNING = datetime.datetime(2026, 12, 20, 6, 15)  # the first minute of the window, inclusive
HEAVY = ("numpy", "scipy", "sklearn", "openwakeword", "threadpoolctl")


class FakeUpdater:
    """What the satellite agent's `updater` gives: the VM's address, the OTA bearer and the pinned-certificate hook."""
    sat_id = SAT

    def __init__(self, url):
        self._s = {"url": url, "fingerprint": "a" * 64}
        self.http = type("H", (), {"_ssl": staticmethod(lambda fp: False)})()  # plain http in the test

    def settings(self):
        return self._s

    def token(self):
        return TOKEN


@pytest.fixture(autouse=True)
def _decisions_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(vd, "DIR", str(tmp_path / "decisions"))


FIXTURE = Path(__file__).parent / "fixtures" / "wake_threshold_verifier_synthetic.pkl"


def synthetic_verifier(models_dir: Path, name: str = ".verificador-friday-e2e.pkl") -> Path:
    """Hop 1's output: the learning's temp file. By default the fixture `wake_threshold_verifier_synthetic.pkl`: a verifier
    that the REAL learning code (`treino_verificador.executar`: openWakeWord features, cross-validation table, scikit-learn
    training, `pickle.dump`) made on 19/12/2026 in the `wakeword-trainer` image from GENERATED sounds only (noise, a hum
    and chirp bursts; no household audio, no recording of any person). 50 KB; the pipeline only moves and hashes it (see
    desk-check.md). If the file is absent, a small synthetic pickle stands in."""
    p = models_dir / name
    p.write_bytes(FIXTURE.read_bytes() if FIXTURE.is_file() else pickle.dumps({"synthetic": True, "coef": [0.5, -0.25, 1.0]}))
    return p


def canned_scoring(tv_tops=(0.22, 0.26, 0.28)):
    """The nightly count of 40 h of ambient, the way `run_job` hands it to `rates`: TV fires that rise and stop below
    0.3 (no-word, judge score far under the cut) and 4 calls that the judge marks, firing at every threshold up to 0.4.
    By hand: no-word fires per hour 0.075 at 0.2 (3/40), 0.05 at 0.25 (2/40), 0 from 0.3; calls woken 4/4 up to 0.4,
    so the brake is 0.4 and `choose` rises from 0.2 to the first threshold under 0.03/h = 0.3."""
    f = "ambiente_20261219_{:06d}.wav"
    fires, scores = [], {}

    def event(file, t, top, score):
        scores[vm_wr.key(file, t)] = {"friday": score}
        fires.extend({"L": lp, "f": file, "t": t} for lp in vm_wr.THRESHOLDS if lp <= top)

    for i, top in enumerate(tv_tops):
        event(f.format(100000 + i * 100), 10.0, top, -20.0)  # TV: far below the cut of -8.41
    for i in range(4):
        event(f.format(200000 + i * 100), 10.0, 0.4, -5.0)  # calls: above the cut
    return fires, scores


def fake_runner(seen, tv_tops=(0.22, 0.26, 0.28)):
    """Replaces the two containers. Honours `run_job`'s contract: the real `rates`, then `ok`, `judged`, `seconds`."""
    fires, scores = canned_scoring(tv_tops)

    def runner(sat, meta, model, verifier):
        seen.append({"sat": sat, "meta": meta, "model": model, "verifier": verifier})
        ths = list(vm_wr.THRESHOLDS) + ([float(meta["previous"])] if isinstance(meta.get("previous"), (int, float)) else [])
        out = vm_wr.rates(fires, scores, list(meta.get("words") or [meta["word"]]), 40.0, ths)
        out.update(ok=True, judged=7, seconds=0)
        return out
    return runner


def split_runner(sat, meta, model, verifier):
    """20 days where the brake passes by one call (95 of 100 woken at 0.5) and one TV fire a day up to 0.4: the rule
    picks 0.5, but the days resampled pick 0.4 almost as often (26/12)."""
    fires, scores, by_day = [], {}, {}

    def event(file, t, top, score):
        scores[vm_wr.key(file, t)] = {"friday": score}
        fires.extend({"L": lp, "f": file, "t": t} for lp in vm_wr.THRESHOLDS if lp <= top)

    for d in range(1, 21):
        by_day[f"202612{d:02d}"] = 2.0
        for i in range(5):
            event(f"ambiente_202612{d:02d}_150000.wav", 100.0 * i + 10, 0.4 if (d > 15 and i == 4) else 0.5, -5.0)
        event(f"ambiente_202612{d:02d}_200000.wav", 10.0, 0.4, -20.0)
    out = vm_wr.rates(fires, scores, ["friday"], 40.0, vm_wr.THRESHOLDS, hours_by_day=by_day)
    out.update(ok=True, judged=120, seconds=0)
    return out


class World(tsl.Base):
    """The Pi program (hardware faked) + its loopback app + the satellite agent + the VM routes, all in one loop."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        base = Path(self.d)
        self.models, self.queue, self.results = base / "modelos", base / "queue", base / "results"
        for p in (self.models, self.queue, self.results):
            p.mkdir()
        (self.models / "friday.onnx").write_bytes(b"onnx-base-model")
        for p in (mock_patch(fs.pw, "MODELOS", str(self.models)),
                  mock_patch(fs.pw, "MODELO_PRINCIPAL", str(self.models / "friday.onnx")),
                  mock_patch(fs.pw, "VERIFICADOR_PRINCIPAL", str(self.models / "friday_verificador.pkl")),
                  mock_patch(fs, "LIMIAR_DIARIO_ESTADO", str(base / "estado" / "limiar_diario.json"))):
            p.start()
            self.addCleanup(p.stop)
        # VM routes (hop 2/3 server side); every request is logged
        self.vm_requests = []
        vm_app = web.Application()
        vm_wr.add_routes(vm_app, check=lambda sat, tok: tok == TOKEN, queue=str(self.queue), results=str(self.results),
                         hours_of=lambda s: 40.0)

        @web.middleware
        async def log(request, handler):
            self.vm_requests.append((request.method, request.path, request.query.get("word")))
            return await handler(request)
        vm_app.middlewares.append(log)
        self.vm = TestServer(vm_app, host="127.0.0.1")
        await self.vm.start_server()
        self.addAsyncCleanup(self.vm.close)
        self.updater = FakeUpdater(f"http://127.0.0.1:{self.vm.port}")

        # satellite agent's loopback app (the real routes, the real functions)
        async def on_event(tipo, dados):
            pass

        async def on_wake_rates(body):
            return await sat_wr.upload(self.updater, body, models_dir=str(self.models))

        async def on_wake_rates_result(body):
            return await sat_wr.result(self.updater, body)
        self.agent = TestServer(local.make_app(LOCAL_PASSWORD, on_event, None, None, on_wake_rates, on_wake_rates_result),
                                host="127.0.0.1")
        await self.agent.start_server()
        self.addAsyncCleanup(self.agent.close)

        # the program: automatic threshold 0.5, talking to that agent through its real `_agente`
        s = self.s
        s.cfg.update(agente_url=f"http://127.0.0.1:{self.agent.port}", senha_porta_local=LOCAL_PASSWORD,
                     limiar_palavra=0.5, limiar_palavra_manual=False, palavras_extras=[], comodo="sala")
        s.maestro.estado = "parada"
        self.avisos = []
        s.emissor.emitir = lambda tipo, dados: self.avisos.append((tipo, dados))
        fs.cfgmod.gravar(fs.CFG, s.cfg)  # the config file the program wrote at its last change
        self.runner_calls = []

    # -- hops --------------------------------------------------------------------------------------------------
    def install_verifier(self) -> tuple[Path, str]:
        """Hop 1 then the install: the learning's temp file, and `_fim_do_treino`'s `os.replace` to the final name."""
        tmp = synthetic_verifier(self.models)
        self.tmp_verifier = tmp
        sha = hashlib.sha256(tmp.read_bytes()).hexdigest()
        return tmp, sha

    async def hop2_upload(self, tmp: Path, previous=0.5) -> dict:
        body = {"word": "friday", "verifier": str(tmp), "model": str(self.models / "friday.onnx"),
                "voice_threshold": self.s.cfg["limiar_voz_palavra"], "previous": previous, "words": ["friday"],
                "device": "sala"}
        return await sat_wr.upload(self.updater, body, models_dir=str(self.models))

    def install(self, tmp: Path) -> Path:
        final = Path(fs.pw.verificador_de("friday"))
        os.replace(tmp, final)  # what `_fim_do_treino` does: the file, then the config that points at it
        novo = fs.cfgmod.validar_mudancas(self.s.cfg, fs.pw.mudancas_de_config(self.s.cfg, {"friday": {"limiar_palavra": 0.5}}))
        fs.cfgmod.gravar(fs.CFG, novo)
        self.s.ao_mudar_config(novo, origem="config")
        self.avisos.clear()  # the learning's own emits are not the morning's
        return final

    def hop3_night(self, runner=None, at=NIGHT):
        return vm_wr.run_queued(runner or fake_runner(self.runner_calls), queue=str(self.queue),
                                results=str(self.results), now=lambda: at)

    async def hop4_morning(self, agora=MORNING):
        """The program's daily step the way `_limiar_diario_tique` runs it: a worker thread, `_no_loop` back on the loop."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            decisions = await asyncio.to_thread(self.s._limiar_diario_passo, agora, self.s._no_loop)
        lines = [json.loads(l) for l in out.getvalue().splitlines() if l.startswith("{")]
        journal = [j for j in lines if "limiar_diario" in j]  # the step's own lines (the agent calls say "aprendizagem")
        assert all(j["aprendizagem"] == "limiar_diario" for j in lines if "aprendizagem" in j)  # not a voice learning
        return decisions, journal

    def changed_notices(self):
        return [d for t, d in self.avisos if t == "aviso" and d.get("aviso") == "wake_threshold_changed"]


def mock_patch(target, name, value):
    return mock.patch.object(target, name, value)


class TestOneLearningToTheNextMorning(World):
    async def test_hop1_is_a_synthetic_verifier_and_says_so(self):
        missing = [m for m in HEAVY if importlib.util.find_spec(m) is None]
        # Not silent: the real learning needs all of HEAVY. If this container ever has them, make hop 1 the real one.
        self.assertTrue(missing, "this container has the real learning's libraries now: run treino_verificador here")
        tmp, sha = self.install_verifier()
        self.assertTrue(tmp.is_file() and len(sha) == 64)

    async def test_the_day_after_a_learning_the_threshold_follows_the_night(self):
        tmp, sha = self.install_verifier()
        # hop 2: the learning's upload, from the temp file (as `_treinar` does), then the install of the same bytes
        answer = await self.hop2_upload(tmp)
        self.assertEqual(answer, {"ok": True, "queued": True, "hours": 40.0, "min_hours": 34})
        final = self.install(tmp)
        self.assertEqual(hashlib.sha256(final.read_bytes()).hexdigest(), sha)  # the install keeps the bytes
        slot = f"{SAT}__friday"
        self.assertEqual(sorted(os.listdir(self.queue / slot)), ["meta.json", "model.onnx", "verifier.pkl"])
        self.assertEqual(self.vm_requests, [("POST", "/v1/training/wake_rates", None)])
        # hop 3: the night
        self.assertEqual(self.hop3_night(), [slot])
        saved = json.loads((self.results / f"{slot}.json").read_text())
        self.assertEqual(saved["proposal"]["threshold"], 0.3)
        self.assertEqual(saved["proposal"]["braked"], False)
        self.assertEqual(saved["verifier_sha256"], sha)
        self.assertEqual(saved["hours"], 40.0)
        self.assertEqual(saved["rates"]["0.2"], 0.075)
        self.assertEqual(saved["rates"]["0.25"], 0.05)
        self.assertEqual(saved["rates"]["0.3"], 0.0)
        self.assertEqual(saved["calls"], 4)
        (call,) = self.runner_calls
        self.assertEqual((call["model"], call["verifier"]), (b"onnx-base-model", final.read_bytes()))
        self.assertEqual({k: call["meta"][k] for k in ("word", "words", "previous", "device")},
                         {"word": "friday", "words": ["friday"], "previous": 0.5, "device": "sala"})
        trace = {"hop1_sha256": sha[:12], "hop1_bytes": final.stat().st_size, "hop2_answer": answer,
                 "hop3_rates": saved["rates"], "hop3_woken": saved["woken"], "hop3_calls": saved["calls"],
                 "hop3_proposal": saved["proposal"], "hop3_result_sha256": saved["verifier_sha256"][:12],
                 "hop3_runner_meta": call["meta"]}
        # hop 4: the morning
        before = json.loads(Path(fs.CFG).read_text())
        self.assertEqual(before["limiar_palavra"], 0.5)
        decisions, journal = await self.hop4_morning()
        self.assertEqual([(d["palavra"], d["acao"], d["anterior"], d["novo"]) for d in decisions],
                         [("friday", "aplicar", 0.5, 0.3)])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)
        self.assertEqual(json.loads(Path(fs.CFG).read_text())["limiar_palavra"], 0.3)
        self.assertEqual(self.changed_notices(), [{"aviso": "wake_threshold_changed", "word": "Friday", "old": 0.5,
                                                   "new": 0.3, "rate": 0.0}])
        self.assertEqual([(j["limiar_diario"], j["acao"], j["novo"]) for j in journal], [("friday", "aplicar", 0.3)])
        trace.update(hop4_config_before=before["limiar_palavra"], hop4_config_after=self.s.cfg["limiar_palavra"],
                     hop4_notice=self.changed_notices(), hop4_journal=journal, hop4_vm_requests=self.vm_requests)
        if os.environ.get("FRIDAY_E2E_TRACE"):
            print("E2E-TRACE " + json.dumps(trace, sort_keys=True), file=sys.__stdout__)
        # the VM was asked once for the result, and nothing was uploaded in the morning
        self.assertEqual(self.vm_requests[1:], [("GET", "/v1/training/wake_rates", "friday")])
        # the same day again (30 min later): nothing more
        decisions, _ = await self.hop4_morning(MORNING.replace(minute=45))
        self.assertEqual(decisions, [])
        self.assertEqual(len(self.changed_notices()), 1)

    async def test_empty_results_folder_uploads_the_installed_verifier_and_changes_nothing(self):
        _, sha = self.install_verifier()
        final = self.install(self.tmp_verifier)  # a verifier is installed but the VM has nothing (e.g. a new VM)
        decisions, journal = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["motivo"]) for d in decisions], [("enviar", "vm sem verificador")])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos, [])
        slot = f"{SAT}__friday"
        self.assertEqual(sorted(os.listdir(self.queue / slot)), ["meta.json", "model.onnx", "verifier.pkl"])
        self.assertEqual((self.queue / slot / "verifier.pkl").read_bytes(), final.read_bytes())
        self.assertEqual(json.loads((self.queue / slot / "meta.json").read_text())["previous"], 0.5)
        self.assertEqual([(j["acao"], j["motivo"]) for j in journal], [("enviar", "vm sem verificador")])
        # next night the VM measures it, the next morning the threshold follows
        self.assertEqual(self.hop3_night(), [slot])
        saved = json.loads((self.results / f"{slot}.json").read_text())
        self.assertEqual(saved["verifier_sha256"], sha)
        decisions, _ = await self.hop4_morning(MORNING.replace(day=21))
        self.assertEqual([(d["acao"], d["novo"]) for d in decisions], [("aplicar", 0.3)])

    async def test_a_result_of_another_verifier_uploads_again_and_changes_nothing(self):
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        self.hop3_night()
        slot = f"{SAT}__friday"
        self.assertTrue((self.results / f"{slot}.json").is_file())
        Path(fs.pw.verificador_de("friday")).write_bytes(b"another verifier, trained after the night's measure")
        decisions, _ = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["motivo"]) for d in decisions], [("enviar", "outro verificador")])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(json.loads(Path(fs.CFG).read_text())["limiar_palavra"], 0.5)
        self.assertEqual(self.changed_notices(), [])
        # the upload dropped the old result (measured with the old verifier) and queued the new bytes
        self.assertFalse((self.results / f"{slot}.json").exists())
        self.assertEqual((self.queue / slot / "verifier.pkl").read_bytes(), b"another verifier, trained after the night's measure")

    async def test_a_manual_threshold_never_changes_and_the_vm_is_not_asked(self):
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        self.hop3_night()
        self.s.cfg["limiar_palavra_manual"] = True
        n = len(self.vm_requests)
        decisions, journal = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["motivo"]) for d in decisions], [("nada", "manual")])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos, [])
        self.assertEqual(len(self.vm_requests), n)
        self.assertEqual([j["motivo"] for j in journal], ["manual"])

    async def test_a_disabled_verifier_is_neither_measured_nor_applied(self):
        """Desk-check bug 1: the owner switches the verifier off in the config (`verificador: null`) and the file stays.
        The night's number assumes the verifier filters the fires; without it the word wakes on far more, so the
        threshold must not follow it, and the VM must not be asked."""
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        self.hop3_night()
        self.s.cfg["verificador"] = None
        n = len(self.vm_requests)
        decisions, journal = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["motivo"]) for d in decisions], [("nada", "verificador desligado")])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.5)
        self.assertEqual(self.avisos, [])
        self.assertEqual(len(self.vm_requests), n)
        self.assertEqual([j["motivo"] for j in journal], ["verificador desligado"])

    async def test_two_words_in_one_morning_are_decided_apart(self):
        """The extra word has no judge cut on the VM (`CUTS`): its proposal is "not judged", so it never moves, while
        the main word applies in the same pass. Its verifier is uploaded when the VM has none."""
        self.s.cfg["palavras_extras"] = [{"nome": "sexta_feira", "arquivo": str(self.models / "sexta_feira.onnx"),
                                          "limiar": 0.4, "verificador": str(self.models / "sexta_feira_verificador.pkl")}]
        (self.models / "sexta_feira.onnx").write_bytes(b"onnx-extra")
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        (self.models / "sexta_feira_verificador.pkl").write_bytes(pickle.dumps({"synthetic": "extra"}))
        self.hop3_night()  # only the main word is queued
        decisions, _ = await self.hop4_morning()
        self.assertEqual([(d["palavra"], d["acao"]) for d in decisions], [("friday", "aplicar"), ("sexta_feira", "enviar")])
        self.assertEqual((self.s.cfg["limiar_palavra"], self.s.cfg["palavras_extras"][0]["limiar"]), (0.3, 0.4))
        self.assertEqual(self.hop3_night(), [f"{SAT}__sexta_feira"])  # the same night's pass: friday was measured already
        self.assertEqual(vm_wr.result_of(SAT, "sexta_feira", str(self.results))["proposal"]["reason"], "not_judged")
        decisions, _ = await self.hop4_morning(MORNING.replace(day=21))
        self.assertEqual([(d["palavra"], d["acao"], d["motivo"]) for d in decisions if d["palavra"] == "sexta_feira"],
                         [("sexta_feira", "nada", "a palavra ainda não tem juiz validado no som da sala")])
        self.assertEqual(self.s.cfg["palavras_extras"][0]["limiar"], 0.4)

    async def test_a_move_inside_the_noise_keeps_the_value_and_closes_the_day(self):
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        self.s.cfg["limiar_palavra"] = 0.42
        fs.cfgmod.gravar(fs.CFG, self.s.cfg)
        self.hop3_night(split_runner)
        saved = vm_wr.result_of(SAT, "friday", str(self.results))["proposal"]
        self.assertEqual((saved["threshold"], sorted(saved["support"])), (0.5, ["0.4", "0.5"]))
        self.assertLess(saved["support"]["0.5"], 0.9)
        decisions, journal = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["motivo"]) for d in decisions], [("nada", fs.vfmod.MOTIVO_RUIDO)])
        self.assertEqual([j["motivo"] for j in journal], [fs.vfmod.MOTIVO_RUIDO])
        self.assertEqual(json.loads(Path(fs.CFG).read_text())["limiar_palavra"], 0.42)
        self.assertEqual(self.avisos, [])
        self.assertEqual(json.loads(Path(fs.LIMIAR_DIARIO_ESTADO).read_text()), {"friday": "2026-12-20"})

    async def test_a_result_of_the_night_before_does_not_close_the_day(self):
        """Controller ruling 19/12: the VM may finish tonight's measure after 06:15. Until then it holds last night's:
        "same value" on it must not resolve the day, so the fresh result later the same morning still applies."""
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        self.s.cfg["limiar_palavra"] = 0.3  # last night's result says 0.3 too
        slot = f"{SAT}__friday"
        self.assertEqual(self.hop3_night(at=NIGHT - 86400), [slot])  # computed_at: the night before
        decisions, _ = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["motivo"]) for d in decisions], [("nada", "mesmo valor")])
        self.assertFalse(os.path.exists(fs.LIMIAR_DIARIO_ESTADO))  # the day stays open
        self.assertEqual(self.avisos, [])
        # the VM finishes tonight's pass (the room changed: 0.25 now) and the 06:45 retry applies it
        self.assertEqual(self.hop3_night(fake_runner(self.runner_calls, tv_tops=(0.22, 0.22, 0.22))), [slot])
        decisions, _ = await self.hop4_morning(MORNING.replace(minute=45))
        self.assertEqual([(d["acao"], d["anterior"], d["novo"]) for d in decisions], [("aplicar", 0.3, 0.25)])
        self.assertEqual(json.loads(Path(fs.CFG).read_text())["limiar_palavra"], 0.25)
        self.assertEqual(len(self.changed_notices()), 1)
        self.assertEqual(json.loads(Path(fs.LIMIAR_DIARIO_ESTADO).read_text()), {"friday": "2026-12-20"})

    async def test_an_old_result_with_a_new_value_still_applies(self):
        tmp, _ = self.install_verifier()
        await self.hop2_upload(tmp)
        self.install(tmp)
        self.hop3_night(at=NIGHT - 86400)  # last night's, same verifier, proposes 0.3 against the 0.5 in use
        decisions, _ = await self.hop4_morning()
        self.assertEqual([(d["acao"], d["novo"]) for d in decisions], [("aplicar", 0.3)])
        self.assertEqual(self.s.cfg["limiar_palavra"], 0.3)

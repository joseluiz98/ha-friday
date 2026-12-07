"""Replay of a stuck conversation (spec 2026-12-06 gate-dropped-is-silence) through the real satellite state machine
and, when the audio is available, the real voice gate. Writes nothing. Run in the friday image with --network host:
python tools/voice_gate_replay/replay.py --fixtures DIR --sat-id ID [--logged-only]"""
import argparse, asyncio, dataclasses, glob, json, os, re, sys, wave

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(ROOT, "satellite", "program"), os.path.join(ROOT, "voice_gateway")]
HERE = os.path.dirname(os.path.abspath(__file__))
MIN_SCORED_S = 1.5   # shorter clips are tails of a segment: rescoring them alone would judge something else
STEP = 0.1


def seconds(hms):
    h, m, s = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def clock(t):
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}"


def settings():
    """The satellite's factory settings, with speech_max_s=0 as on the MK2 that night."""
    from configuracao import PADROES
    from maestro import Ajustes
    values = {f.name: PADROES[f.name] for f in dataclasses.fields(Ajustes) if f.name in PADROES}
    values["speech_max_s"] = 0
    return Ajustes(**values)


def run_maestro(data):
    """Feeds the logged events and verdicts on a virtual clock; returns (closed_at, record) or (None, None)."""
    from maestro import Maestro
    m = Maestro(settings(), mudo_inicial=False)
    feed = [(seconds(e["t"]), e["name"], e["value"]) for e in data["events"]]
    feed += [(seconds(v["t"]), "voice_gate", v["action"]) for v in data["verdicts"]]
    feed.sort(key=lambda x: x[0])
    now = feed[0][0]
    for t, name, value in feed + [(feed[-1][0] + 60, "tique", None)]:
        while now < t:
            now = min(t, now + STEP)
            for kind, arg in m.evento("tique", now):
                if kind == "registrar":
                    return now, arg
        actions = m.evento(name, t, value)
        if name == "palavra":
            m.turnos_pi(True)
        for kind, arg in actions:
            if kind == "registrar":
                return t, arg
    return None, None


async def rescore(path, sat_id):
    """One kept clip through a fresh gate as a follow-up segment; nothing is refined, stored or logged."""
    import voice_gate as vg
    from pipecat.clocks.system_clock import SystemClock
    from pipecat.frames.frames import InputAudioRawFrame, UserStartedSpeakingFrame, UserStoppedSpeakingFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessorSetup
    from pipecat.utils.asyncio.task_manager import TaskManager

    records = []

    async def nothing(*a):
        return True

    class NoStore:
        def gravar(self, *a):
            pass

    gate = vg.PortaoDeVoz(sat_id, vg.cliente_pontuar, nothing, lambda rec, n: records.append((n, rec)), NoStore(),
                          nothing, sessao="replay", prazo_s=30.0)
    await gate.setup(FrameProcessorSetup(clock=SystemClock(), task_manager=TaskManager(), pipeline_worker=None))

    async def push(frame, direction=FrameDirection.DOWNSTREAM):
        pass
    gate.push_frame = push

    async def send(frame):
        await gate.process_frame(frame, FrameDirection.DOWNSTREAM)

    await send(UserStartedSpeakingFrame())  # an empty first turn, so the clip is judged as a follow-up
    await send(UserStoppedSpeakingFrame())
    with wave.open(path, "rb") as w:
        pcm = w.readframes(w.getnframes())
    await send(UserStartedSpeakingFrame())
    await send(InputAudioRawFrame(audio=pcm, sample_rate=16000, num_channels=1))
    await send(UserStoppedSpeakingFrame())
    for _ in range(600):
        found = [rec for n, rec in records if n >= 2]
        if found:
            rec = found[0]
            return rec["action"], max((w_["score"] for w_ in rec["windows"]), default=None)
        await asyncio.sleep(0.05)
    return "no_verdict", None


async def compare(fixtures, sat_id, data):
    logged = {v["turn"]: v["action"] for v in data["verdicts"]}
    clips = {int(re.search(r"_t(\d+)_", p).group(1)): p for p in glob.glob(os.path.join(fixtures, "voz-*_t*.wav"))}
    differ = scored = 0
    for turn in sorted(clips):
        with wave.open(clips[turn], "rb") as w:
            length = w.getnframes() / w.getframerate()
        if length < MIN_SCORED_S:
            continue
        action, best = await rescore(clips[turn], sat_id)
        scored += 1
        differ += action != logged.get(turn)
        print(f"turn={turn} logged={logged.get(turn)} rescored={action} best={best if best is None else round(best, 3)}")
    print(f"rescored={scored} differ={differ}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--fixtures", required=True)
    p.add_argument("--sat-id", default="")
    p.add_argument("--logged-only", action="store_true")
    p.add_argument("--data", default=os.path.join(HERE, "incident_20261206.json"))
    a = p.parse_args()
    if not os.path.isdir(a.fixtures):
        print("SKIP: no fixtures")
        return
    with open(a.data) as f:
        data = json.load(f)
    if not a.logged_only:
        asyncio.run(compare(a.fixtures, a.sat_id, data))
    closed, record = run_maestro(data)
    if record is None:
        print("closed_at=never")
        return
    print(f"closed_at={clock(closed)} reason={record['como_fechou']} duration_s={record['duracao_s']}")


if __name__ == "__main__":
    main()

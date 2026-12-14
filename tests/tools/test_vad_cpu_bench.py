import array
import importlib.util
import pathlib
import struct
import wave

import pytest

_P = pathlib.Path(__file__).resolve().parents[2] / "tools" / "satellite_measurements" / "vad_cpu_bench.py"
_spec = importlib.util.spec_from_file_location("vad_cpu_bench", _P)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


class FakeClock:
    """A clock that only moves when the fake VAD spends time or the bench sleeps: CPU time is whatever the VAD burns."""

    def __init__(self):
        self.t = 0.0
        self.cpu = 0.0

    def wall(self):
        return self.t

    def cpu_time(self):
        return self.cpu

    def sleep(self, s):
        self.t += s


class FakeVad:
    def __init__(self, clock, name, chunk, cost_s, wall_extra_s=0.0):
        self.clock, self.name, self.chunk, self.cost_s, self.wall_extra_s = clock, name, chunk, cost_s, wall_extra_s
        self.calls, self.resets = 0, 0
        self.detail = "fake"

    def reset(self):
        self.resets += 1

    def process(self, chunk):
        assert len(chunk) == self.chunk
        self.calls += 1
        self.clock.cpu += self.cost_s
        self.clock.t += self.cost_s + self.wall_extra_s
        return 0.5


def _samples(seconds):
    return array.array("h", [0] * int(seconds * bench.SAMPLE_RATE))


def _clocks(c):
    return {"clock": c.wall, "cpu_clock": c.cpu_time, "sleep": c.sleep}


def test_paced_cpu_pct_is_cpu_time_over_wall_time():
    c = FakeClock()
    vad = FakeVad(c, "today", 1280, cost_s=0.008)  # 8 ms of CPU per 80 ms frame
    r = bench.measure(vad, _samples(10), pace=True, warmup_s=1, measure_s=5, **_clocks(c))
    assert r["cpu_pct_median"] == pytest.approx(10.0, abs=0.01)
    assert r["late_frames"] == 0
    assert r["frames"] == 62 and r["audio_s"] == pytest.approx(4.96)  # 5 s of 80 ms frames, whole frames only
    assert vad.resets == 1  # the warm-up is followed by a reset, then the timed pass


def test_each_vad_is_fed_its_own_frame_size():
    assert bench.TodayVad.chunk == 1280 and bench.Silero62.chunk == 512
    assert len(bench.chunks(_samples(1), 512)) == 31  # 16000 // 512, the tail is dropped
    assert len(bench.chunks(_samples(1), 1280)) == 12


def test_a_vad_that_cannot_keep_up_is_reported_late_and_cannot_pass():
    c = FakeClock()
    slow = FakeVad(c, "silero62", 512, cost_s=0.040)  # 40 ms of work for a 32 ms frame
    s = bench.measure(slow, _samples(4), pace=True, warmup_s=0.5, measure_s=3, **_clocks(c))
    assert s["late_frames"] > 0 and s["cpu_pct_median"] >= 99.9
    t = bench.measure(FakeVad(c, "today", 1280, cost_s=0.001), _samples(4), pace=True, warmup_s=0.5, measure_s=3, **_clocks(c))
    assert bench.compare(t, s)["pass"] is False and bench.compare(t, s)["fell_behind"] is True


def test_compare_applies_the_five_point_rule():
    def r(cpu):
        return {"cpu_pct_median": cpu, "late_frames": 0}
    assert bench.compare(r(20.0), r(24.9))["pass"] is True
    assert bench.compare(r(20.0), r(25.1))["pass"] is False
    assert bench.compare(r(20.0), r(18.0))["pass"] is True  # cheaper than today passes
    assert bench.compare(r(20.0), r(24.0))["delta_points"] == pytest.approx(4.0)


def test_main_reports_pass_and_fail(tmp_path, monkeypatch, capsys):
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack("<hh", 100, -100) * 16000 * 6)
    onnx = tmp_path / "silero.onnx"
    onnx.write_bytes(b"not a model")
    real_measure = bench.measure

    def run(today_cost, silero_cost):
        c = FakeClock()
        monkeypatch.setattr(bench, "TodayVad", lambda: FakeVad(c, "today", 1280, today_cost))
        monkeypatch.setattr(bench, "Silero62", lambda path: FakeVad(c, "silero62", 512, silero_cost))
        monkeypatch.setattr(bench, "sha256_of", lambda p: bench.SILERO_SHA256)
        monkeypatch.setattr(bench, "measure", lambda vad, samples, pace, repeats=1, **k: real_measure(
            vad, samples, pace, repeats, warmup_s=0.5, measure_s=4.0, **_clocks(c)))
        monkeypatch.setattr(bench.time, "perf_counter", c.wall)  # the bench's own default clocks never get used
        code = bench.main(["--wav", str(wav), "--silero", str(onnx), "--repeats", "2"])
        return code, capsys.readouterr().out

    code, out = run(0.004, 0.005)  # 5 % vs 15.6 %: far beyond +5 points
    assert code == 1 and "RESULT: FAIL" in out
    code, out = run(0.004, 0.002)
    assert code == 0 and "RESULT: PASS" in out and "delta (silero62 - today)" in out


def test_main_refuses_a_wrong_model_file(tmp_path, capsys):
    onnx = tmp_path / "silero.onnx"
    onnx.write_bytes(b"x")
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000)
    assert bench.main(["--wav", str(wav), "--silero", str(onnx)]) == 2
    assert "sha256 differs" in capsys.readouterr().err


def test_wav_must_be_16k_16bit(tmp_path):
    for rate, width, msg in ((8000, 2, "16000 Hz"), (16000, 1, "16-bit")):
        p = tmp_path / f"{rate}_{width}.wav"
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(width)
            w.setframerate(rate)
            w.writeframes(b"\0" * 1000)
        with pytest.raises(bench.BenchError, match=msg):
            bench.read_wav(str(p))


def test_read_wav_picks_one_channel_and_caps_the_length(tmp_path):
    p = tmp_path / "s.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(struct.pack("<hh", 7, -7) * 16000 * 3)
    assert set(bench.read_wav(str(p), channel=0, seconds=2)) == {7} and len(bench.read_wav(str(p), channel=0, seconds=2)) == 32000
    assert set(bench.read_wav(str(p), channel=1)) == {-7}
    with pytest.raises(bench.BenchError, match="channel"):
        bench.read_wav(str(p), channel=2)


def test_howto_prints_url_and_hash(capsys):
    assert bench.main(["--howto"]) == 0
    out = capsys.readouterr().out
    assert bench.SILERO_URL in out and bench.SILERO_SHA256 in out

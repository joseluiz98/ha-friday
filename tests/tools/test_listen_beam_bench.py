import importlib.util
import pathlib

_P = pathlib.Path(__file__).resolve().parents[2] / "tools" / "satellite_measurements" / "listen_beam_bench.py"
_spec = importlib.util.spec_from_file_location("listen_beam_bench", _P)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)

HIST = [0] * 3 + [50] + [0] * 8


def resumo(**kw):
    base = {"rms_db_p20": -40, "rms_db_p50": -33, "rms_db_p80": -28, "az_selecionado_hist": list(HIST)}
    base.update(kw)
    return base


def test_states_cover_both_routings():
    a, b = bench.estados(178.0)
    assert ("AEC_FIXEDBEAMSONOFF", [0]) in a["escritas"] and ("AUDIO_MGR_OP_R", [7, 3]) in a["escritas"]
    assert ("AUDIO_MGR_OP_L", [8, 0]) in a["escritas"]
    assert ("AEC_FIXEDBEAMSONOFF", [1]) in b["escritas"] and ("AUDIO_MGR_OP_L", [6, 0]) in b["escritas"]
    assert ("AUDIO_MGR_OP_R", [7, 3]) in b["escritas"]  # channel 1 stays auto-select


def test_same_channel1_passes():
    a = resumo()
    assert comparar_ok(a, resumo(rms_db_p50=-33.6)) is True


def test_level_drop_fails():
    assert comparar_ok(resumo(), resumo(rms_db_p50=-36.0)) is False


def test_selection_moved_fails():
    assert comparar_ok(resumo(), resumo(az_selecionado_hist=[0] * 6 + [50] + [0] * 5)) is False


def test_summary_percentiles_and_sectors():
    # 30-degree sectors; a selected azimuth of 95 degrees (radians input) falls in sector 3
    import math
    r = bench.resumir([-40.0, -33.0, -28.0, -33.0, -33.0], [math.radians(95)] * 5)
    assert r["rms_db_p50"] == -33.0 and r["rms_db_p20"] == -40.0
    assert r["az_selecionado_hist"][3] == 5 and sum(r["az_selecionado_hist"]) == 5


def comparar_ok(a, b):
    return bench.comparar(a, b)["canal1_igual"]

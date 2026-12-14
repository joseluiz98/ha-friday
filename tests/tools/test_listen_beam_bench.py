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


class FakeLink:
    def write(self, registro, valores):
        return True

    def read(self, registro):
        return None


def test_nan_and_inf_azimuths_are_skipped_not_crashing():
    # 05/12 fix wave: AUDIO_MGR_SELECTED_AZIMUTHS is NaN when no beam has speech; that must not kill the run
    import math
    r = bench.resumir([-40.0, -33.0, -28.0], [math.radians(95), float("nan"), float("inf"), math.radians(95)])
    assert sum(r["az_selecionado_hist"]) == 2 and r["az_selecionado_hist"][3] == 2


def test_empty_rms_block_raises_clear_error():
    import pytest
    with pytest.raises(ValueError, match="sem blocos de RMS"):
        bench.resumir([], [0.0])


def test_raw_blocks_are_on_disk_before_a_late_failure(tmp_path):
    # the 6 minutes of data survive when block 2 explodes: the raw file already holds block 1
    import math
    chamadas = []

    def gravar(link, segundos):
        chamadas.append(1)
        if len(chamadas) == 2:
            raise RuntimeError("arecord falhou")
        return [-33.0, -34.0], [math.radians(95)]

    def rotear(link, theta):
        return True

    import pytest
    with pytest.raises(RuntimeError, match="arecord falhou"):
        bench.medir(FakeLink(), rotear, 178.0, ciclos=1, segundos=1.0, saida=str(tmp_path), pausa_s=0, gravar=gravar)
    import json
    bruto = json.loads((tmp_path / "dados_brutos.json").read_text())
    assert bruto["A"]["rms_db"] == [-33.0, -34.0]
    assert bruto["A"]["az_rad"] == [math.radians(95)]
    assert bruto.get("B", {}).get("rms_db", []) == []


def test_state_b_uses_the_satellite_routing_and_restores_at_end(tmp_path):
    escolhas = []

    def rotear(link, theta):
        escolhas.append(theta)
        return True

    def gravar(link, segundos):
        return [-33.0], [0.0]

    bench.medir(FakeLink(), rotear, 178.0, ciclos=1, segundos=1.0, saida=str(tmp_path), pausa_s=0, gravar=gravar)
    assert escolhas == [178.0, None]  # A is written by hand, B goes through rotear_ocioso, then restore


def test_b_routing_refused_stops_the_run(tmp_path):
    import pytest

    def rotear(link, theta):
        return theta is None  # the board refuses the listening beam

    with pytest.raises(RuntimeError, match="roteamento B"):
        bench.medir(FakeLink(), rotear, 178.0, ciclos=1, segundos=1.0, saida=str(tmp_path), pausa_s=0,
                    gravar=lambda link, s: ([-33.0], [0.0]))


def test_settle_delay_after_each_routing_switch(tmp_path):
    from unittest import mock
    with mock.patch.object(bench.time, "sleep") as sleep:
        bench.medir(FakeLink(), lambda link, theta: True, 178.0, ciclos=1, segundos=1.0, saida=str(tmp_path),
                    pausa_s=2.0, gravar=lambda link, s: ([-33.0], [0.0]))
    assert [c.args[0] for c in sleep.call_args_list] == [2.0, 2.0]


def test_empty_rms_block_in_the_run_stops_it_and_keeps_the_raw_file(tmp_path):
    # a dead arecord returns an empty block: the run stops at that block, not at the end, and the raw file exists
    import pytest
    with pytest.raises(ValueError, match="bloco A sem RMS"):
        bench.medir(FakeLink(), lambda link, theta: True, 178.0, ciclos=1, segundos=1.0, saida=str(tmp_path),
                    pausa_s=0, gravar=lambda link, s: ([], []))
    assert (tmp_path / "dados_brutos.json").exists()

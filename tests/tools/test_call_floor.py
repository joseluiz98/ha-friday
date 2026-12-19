"""The floor of the wake word threshold is one number in four places (18/12/2026). The dataset never makes a negative
from a clip whose verifier score is at or above it, because the satellite can accept such a clip. If a process may
set a lower threshold, the dataset must follow: this test fails until all four agree."""
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_dataset_floor_is_the_lowest_threshold_any_process_can_set():
    rules = _load("dataset_rules_floor", "tools/wakeword/training/dataset_rules.py")
    score = _load("wake_rates_score_floor", "tools/wakeword/training/wake_rates_score.py")
    sys.path.insert(0, str(ROOT / "satellite/program"))
    try:
        palavra_modelo = _load("palavra_modelo_floor", "satellite/program/palavra_modelo.py")
    finally:
        sys.path.remove(str(ROOT / "satellite/program"))
    from friday_server_agent import wake_rates

    verificador = (ROOT / "satellite/program/verificador.py").read_text()
    assert f"ENTRADA_VERIFICADOR = {rules.PISO_CHAMADA}" in verificador
    assert f"LIMIARES_PALAVRA = ({rules.PISO_CHAMADA}," in verificador
    assert rules.PISO_CHAMADA == palavra_modelo.ENTRADA_FIXA == score.ENTRY == min(wake_rates.THRESHOLDS)

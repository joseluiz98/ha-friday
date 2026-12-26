"""Prioridade de memória das units do satélite (OOMScoreAdjust). Quem morre primeiro quando a memória acaba: o
programa de voz é o último (-500); o agente, depois (200); o envio das gravações, primeiro (800). Lê os arquivos do
repositório; não toca no sistema."""
import configparser
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

UNITS = [
    ("satellite/program/friday-satelite.service", "-500"),
    ("agents/satellite/friday-satellite-agent.service", "200"),
    ("satellite/sync/friday-sync-recordings.service", "800"),
]


def _service(rel):
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str  # chaves do systemd são sensíveis a maiúsculas
    cp.read(REPO / rel, encoding="utf-8")
    return cp["Service"]


@pytest.mark.parametrize("rel,valor", UNITS)
def test_oom_score_adj_of_each_unit(rel, valor):
    assert _service(rel).get("OOMScoreAdjust") == valor


@pytest.mark.parametrize("rel,valor", UNITS)
def test_oom_line_has_a_comment_above_it(rel, valor):
    linhas = (REPO / rel).read_text(encoding="utf-8").splitlines()
    i = next(n for n, l in enumerate(linhas) if l.startswith("OOMScoreAdjust="))
    assert linhas[i - 1].startswith("#"), f"{rel}: sem comentário com o motivo acima de OOMScoreAdjust"


def test_voice_unit_survives_a_killed_child():
    # com o cgroup de memória ligado, o padrão do systemd para a unit inteira quando o kernel mata um filho
    assert _service("satellite/program/friday-satelite.service").get("OOMPolicy") == "continue"


def test_upload_unit_has_no_memory_max():
    # MemoryMax=150M não tinha efeito neste kernel e dizia algo falso
    assert "MemoryMax" not in _service("satellite/sync/friday-sync-recordings.service")

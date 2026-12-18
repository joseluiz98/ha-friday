"""The brain skill `falar-em-casa` lists every delivery result the voice gateway returns and keeps the Telegram rule in
step with them (owner, 18/12: a spoken reminder returns `falado`, so it is not copied to Telegram)."""
import pathlib

SKILL = pathlib.Path(__file__).resolve().parents[2] / "brain" / "skills" / "falar-em-casa" / "SKILL.md"


def test_skill_documents_falado_and_the_telegram_rule():
    txt = SKILL.read_text()
    for resultado in ("entregue", "falado", "nao_entregue", "calado", "fora_de_casa", "sem_satelite", "erro"):
        assert f"| `{resultado}` |" in txt, resultado
    assert "não é `entregue` nem `falado`" in " ".join(txt.split())

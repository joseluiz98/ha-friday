"""Prioridade de memória de um processo do satélite: o kernel mata primeiro quem tem o maior oom_score_adj. A voz
começa em -500 (unit do systemd); os filhos herdam esse valor, e o processo que não é voz se põe atrás com
`yield_memory`. Só biblioteca padrão: sobe o próprio valor, o que não exige privilégio."""

PATH = "/proc/self/oom_score_adj"


def yield_memory(score: int = 300) -> None:
    """Põe este processo atrás da voz: sobe o oom_score_adj para `score`, e só sobe (baixar exige privilégio; um valor
    já mais alto fica como está). Sem /proc, ou sem leitura do valor, não muda nada."""
    try:
        with open(PATH) as f:
            atual = int(f.read())
        if atual < score:
            with open(PATH, "w") as f:
                f.write(str(score))
    except (OSError, ValueError):
        pass

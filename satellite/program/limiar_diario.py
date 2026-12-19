"""O passo da manhã do limiar da palavra: o que fazer, por palavra, com o resultado noturno da VM (spec
2026-12-19-wake-threshold-daily-apply). Puro: sem rede e sem configuração global; quem fala com a VM e grava a
configuração é o programa (friday_satelite.py). Só aplica o limiar se o resultado foi medido com o MESMO verificador
que está instalado (`verifier_sha256`); senão manda o verificador de novo e não muda nada."""
import datetime
import hashlib

import palavras
import verificador

HORA_INICIO = (6, 15)   # a VM termina a medida de madrugada; 06:15 já é depois
HORA_FIM = (9, 30)      # depois disso não insiste: amanhã tem outra
REPETIR_S = 1800        # com conversa ou aprendizado aberto, tenta de novo em 30 min


def sha256_de(caminho):
    """sha256 (hex) do arquivo, ou None se ele não existe ou não pode ser lido."""
    h = hashlib.sha256()
    try:
        with open(caminho, "rb") as f:
            for bloco in iter(lambda: f.read(1 << 20), b""):
                h.update(bloco)
    except OSError:  # ausente ou ilegível: não dá para provar qual é; a palavra fica como está
        return None
    return h.hexdigest()


def na_janela(agora) -> bool:
    """True das 06:15 às 09:30, inclusive."""
    return HORA_INICIO <= (agora.hour, agora.minute) <= HORA_FIM


def resultado_de_hoje(resposta, agora) -> bool:
    """O resultado foi medido nesta madrugada (data local de `computed_at` = a de hoje)? A VM pode terminar depois das
    06:15; até lá o que ela guarda é a medida da noite anterior. Sem `computed_at` legível: não vale como de hoje."""
    t = resposta.get("computed_at") if isinstance(resposta, dict) else None
    if not isinstance(t, (int, float)) or isinstance(t, bool):
        return False
    try:
        return datetime.datetime.fromtimestamp(t).date() == agora.date()
    except (OverflowError, OSError, ValueError):
        return False


def decidir(cfg, palavra, sha_instalado, resposta) -> dict:
    """`resposta`: o que `/v1/local/wake_rates/result` devolveu para a palavra. Devolve {"acao": "nada", "motivo"},
    {"acao": "enviar", "motivo"} (mandar o verificador instalado à VM) ou {"acao": "aplicar", "anterior", "novo",
    "taxa"}. O limiar do dono (manual) é checado primeiro e nunca muda; depois, o verificador ligado na configuração."""
    anterior, manual = palavras.limiar_em_uso(cfg, palavra)
    if manual:
        return {"acao": "nada", "motivo": "manual"}
    if not palavras.verificador_em_uso(cfg, palavra):  # desligado na configuração: a medida da noite supõe o filtro
        return {"acao": "nada", "motivo": "verificador desligado"}
    if sha_instalado is None:
        return {"acao": "nada", "motivo": "sem verificador"}
    if not isinstance(resposta, dict):
        return {"acao": "nada", "motivo": "vm fora: sem resposta"}
    if not resposta.get("ok"):
        if resposta.get("error") == "none":
            return {"acao": "enviar", "motivo": "vm sem verificador"}
        return {"acao": "nada", "motivo": f"vm fora: {resposta.get('error')}"}
    if resposta.get("verifier_sha256") != sha_instalado:
        return {"acao": "enviar", "motivo": "outro verificador"}
    novo, motivo = verificador.escolher_limiar(resposta, anterior, False)
    if motivo is not None:
        return {"acao": "nada", "motivo": motivo}
    novo = round(novo, 2)
    if anterior is not None and novo == round(anterior, 2):
        return {"acao": "nada", "motivo": "mesmo valor"}
    return {"acao": "aplicar", "anterior": anterior, "novo": novo, "taxa": (resposta.get("proposal") or {}).get("rate")}

"""English names of the satellite settings (owner, 26/12/2026). The program keeps its own names in memory; the file and
the local port show the English name AND the old one, so a rollback finds every value.

An old name that is in the file wins: only a program older than 0.6.0 can make the two differ."""

NAMES = {
    "espera_inicial_s": "initial_wait_s", "espera_resposta_s": "reply_wait_s", "cerebro_fim_s": "brain_end_wait_s",
    "continuacao_s": "follow_up_window_s", "limiar_palavra": "wake_threshold",
    "limiar_palavra_manual": "wake_threshold_manual", "limiar_voz_palavra": "wake_voice_threshold",
    "janela_voz_palavra": "wake_voice_window", "verificador": "verifier", "limiar_verificador": "verifier_threshold",
    "modo_friday": "friday_mode", "palavras_extras": "extra_wake_words", "volume_alertas": "alarm_volume",
    "nao_perturbe": "do_not_disturb", "mudo": "mute", "sons": "sounds", "sons_turno": "turn_sounds", "comodo": "room",
    "gravar_ativacoes": "record_activations", "gravar_ambiente_ate": "record_ambient_until",
    "gravar_ambiente_janela": "record_ambient_window", "pre_gravacao_s": "pre_roll_s",
    "endereco_friday": "gateway_address", "agente_url": "agent_url", "porta_local": "local_port",
    "senha_porta_local": "local_port_password", "eco_portao_db": "echo_gate_db",
    "xvf_conversa_canal0": "xvf_conversation_channel0",
}
WORD_NAMES = {"nome": "name", "arquivo": "file", "limiar": "threshold", "limiar_manual": "threshold_manual",
              "modo": "mode", "paciencia": "patience", "verificador": "verifier"}
MODES = {"ativa": "active", "sombra": "shadow", "desligada": "off"}
SOUNDS = {"inicio": "start", "fim": "end", "erro": "error", "alarme": "alarm", "lembrete": "reminder",
          "anuncio": "announcement", "nao_perturbe_ligou": "do_not_disturb_on",
          "nao_perturbe_desligou": "do_not_disturb_off", "aprendizagem_intro": "learning_intro",
          "aprendizagem_mudar_lugar": "learning_move", "aprendizagem_fala_livre": "learning_free_speech",
          "aprendizagem_fim": "learning_end", "aprendizagem_cancelada": "learning_cancelled"}
RETIRED = frozenset({"volume_sons"})  # never used by the program
PASSWORD = "senha_porta_local"  # one name only in the file: see with_english
_BACK = {v: k for k, v in NAMES.items()}


def _swap(d, table):
    return {table.get(k, k): v for k, v in d.items()} if isinstance(d, dict) else d


def _value(key, value, to_english):
    """The value of `key` (a name of the program), with the names and the modes inside it in the other language."""
    def pick(table):
        return table if to_english else {v: k for k, v in table.items()}

    def mode(v):
        return pick(MODES).get(v, v) if isinstance(v, str) else v
    if key == "modo_friday":
        return mode(value)
    if key == "sons":
        return _swap(value, pick(SOUNDS))
    if key == "palavras_extras" and isinstance(value, list):
        field, out = "mode" if to_english else "modo", []
        for word in value:
            word = _swap(word, pick(WORD_NAMES))
            out.append({**word, field: mode(word[field])} if isinstance(word, dict) and field in word else word)
        return out
    return value


def to_program(data):
    """A dict of the file or of the port, in the names of the program."""
    if not isinstance(data, dict):
        return data
    out = {k: v for k, v in data.items() if k not in _BACK and k not in RETIRED}
    for english, old in _BACK.items():
        if english in data and old not in data:
            out[old] = _value(old, data[english], False)
    return out


def with_english(cfg):
    """`cfg` of the program with each English name next to the old one. The port password is the exception: it has
    only its old name in the file. A rollback's older program shows every key of the file except its own password,
    so an English copy would go out in clear. `to_program` still reads the English name (a later release needs it)."""
    return {**cfg, **{NAMES[k]: _value(k, v, True) for k, v in cfg.items() if k in NAMES and k != PASSWORD}}


WORD_LISTS = ("palavras_extras", "extra_wake_words")


def twice(changes):
    """The English names of the settings that a request gives under both names: a top-level setting ("mute") or a
    setting of a wake word ("extra_wake_words.threshold"). Sorted, each once."""
    if not isinstance(changes, dict):
        return []
    found = {NAMES[k] for k in NAMES if k in changes and NAMES[k] in changes}
    for lista in WORD_LISTS:
        if not isinstance(changes.get(lista), list):
            continue
        nome = NAMES.get(lista, lista)
        for word in changes[lista]:
            if isinstance(word, dict):
                found |= {f"{nome}.{english}" for old, english in WORD_NAMES.items()
                          if old in word and english in word}
    return sorted(found)


REFUSED = "chave não alterável: "


def message(text):
    """An error text with the English name of the setting: the head ("limiar_palavra: fora de ...") or the name after
    "chave não alterável: " (validar_mudancas refuses by the old name)."""
    if text.startswith(REFUSED):
        name = text[len(REFUSED):]
        return REFUSED + NAMES.get(name, name)
    head, sep, rest = text.partition(":")
    return NAMES.get(head, head) + sep + rest

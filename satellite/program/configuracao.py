"""Identificador e configuração do satélite (spec §2.1). Um arquivo só, nada fixo no código."""
import datetime, json, os, re, secrets, tempfile

import escala

# 17/12 (dono): teto do ducking da música, % do controle `Music` enquanto se fala. Igual em toda placa. O mesmo número
# está em agents/satellite/.../capabilities.py (DUCK_MAX): o teste test_ducking_level_cap_is_the_programs_cap confere.
MUSIC_DUCK_MAX = 50

PADROES = {
    "espera_inicial_s": 4, "continuacao_s": 5, "cerebro_fim_s": 8, "espera_resposta_s": 8, "limiar_palavra": 0.5,
    "limiar_voz_palavra": 0.6,  # a palavra só vale com voz humana junto (VAD); 0 desliga
    # 03/11/2026: quadros de 80 ms em que a porta de voz procura voz (máximo do VAD). 6 = 0,48 s, o de sempre; a nota
    # do modelo sobe no fim da palavra, quando a voz já passou (ensaio vad_gate_trial.py: 10 = 0,8 s recupera "Friday"
    # com música)
    "janela_voz_palavra": 6,
    # volume_pct = o volume (0–100; None = usar o que o aparelho tem); volume = a posição dele, 1–11 (guardada para o
    # rollback). volume_alertas = escala falada 1–10 (spec 2026-10-12 §1 e §2)
    # volume_sons: previsto na spec de 05/10 (sons de turno −12 dB abaixo da voz), NUNCA aplicado: os sons tocam no
    # volume geral. Fora da página do HA desde 10/11; a chave segue aceita só para não quebrar config antiga.
    "volume": None, "volume_pct": None, "volume_alertas": 6, "volume_sons": -12, "nao_perturbe": False,
    # 17/11: tons de fábrica = conjunto ElevenLabs escolhido pelo dono em 20/10 (migração 0003 troca os antigos)
    "sons": {"inicio": "inicio_elevenlabs.wav", "fim": "fim_elevenlabs_20261020.wav", "erro": "erro_b.wav",
             "volume": "volume_a.wav", "alarme": "alarme_elevenlabs.wav", "lembrete": "lembrete_elevenlabs.wav", "anuncio": "anuncio_elevenlabs.wav",
             "nao_perturbe_ligou": "nao_perturbe_ligou.wav", "nao_perturbe_desligou": "nao_perturbe_desligou.wav",
             "aprendizagem_intro": "aprendizagem_intro.wav", "aprendizagem_mudar_lugar": "aprendizagem_mudar_lugar.wav", "aprendizagem_fala_livre": "aprendizagem_fala_livre.wav", "aprendizagem_fim": "aprendizagem_fim.wav", "aprendizagem_cancelada": "aprendizagem_cancelada.wav"},
    "endereco_friday": None, "pre_gravacao_s": 0.4,
    "porta_local": 8700,
    "comodo": None,  # cômodo onde o satélite fica (vai para a Friday em cada conversa); None = não informado
    # guarda ~3,5 s em volta de cada "Friday" detectada (análise de falsos); 18/11 (dono): ligado de fábrica (migração 0007)
    "gravar_ativacoes": True,
    "verificador": None,  # spec 2026-10-15 D13: caminho do verificador pessoal; None = detector de hoje
    "limiar_verificador": 0.3,  # nota base a partir da qual o verificador decide
    # spec 2026-10-20: razão 2-6 kHz / 100-600 Hz (dB) a partir da qual a palavra é sussurro; None desliga.
    # 5,5 = calibração de 20/10 (dados_sussurro/calibracao_20261020.md)
    "whisper_min_ratio_db": 5.5,
    # spec 2026-12-08 §6 (room_floor.py): sala quieta = piso de ruído abaixo deste valor (dBFS). Só nela a palavra vale
    # como sussurro e o detector de fim de fala ouve com `quiet_gain_db` a mais (0 = sem ganho). None desliga a regra
    # do sussurro (vale como antes) e o ganho
    "quiet_floor_dbfs": -50.0, "quiet_gain_db": 12.0,
    # spec 2026-10-21 §6.2/§11: ducking da música (% do controle `Music` enquanto se fala; 0–MUSIC_DUCK_MAX) e quanto
    # esperar depois do fim da conversa/alerta para a música voltar a 100%
    "music_duck_percent": 15, "music_restore_s": 1.0,
    # spec 2026-10-29: agente local que recebe eventos (ativação, config, conversa); None desliga
    "agente_url": "http://127.0.0.1:8701",
    # spec 2026-10-29 (integração HA): mudo = corta a captura do Jabra por software (padrão: microfone aberto);
    # sons_turno = toca os sons de início e fim de turno (padrão: tocam, como sempre)
    "mudo": False, "sons_turno": True,
    # spec 2026-11-17 (XVF3800): atraso do sistema (amostras a 16 kHz, fábrica 12) e trava de feixe (switch Beam lock)
    "xvf_sys_delay": 12, "beam_lock": True,
    # 18/11 (dono, opção b): no XVF a conversa vai ao Gemini pelo canal 0 do chip (com a supressão do eco residual);
    # palavra, VAD e gravações seguem no canal 1. 26/12: na abertura e com música vai o canal 1
    # (conversation_channel.py). False = tudo pelo canal 1, como antes
    "xvf_conversa_canal0": True,
    # spec 2026-11-04: portão de eco, dBFS; None = desligado (o áudio passa inalterado). Ligar só depois de medir.
    "eco_portao_db": None,
    # 04/11 (teste do dono): fecha o microfone quando a pessoa para de falar e só reabre quando ela responde
    "close_mic_awaiting_reply": False,
    # 10/11: com o cérebro pendente, não fecha o microfone com a pessoa falando (espera a próxima pausa)
    "keep_listening_while_speaking": True,
    # 04/11: continuação no estilo Alexa. Sem continuação com música tocando nem depois de comando da casa; pausa de fim
    # de fala (s) que o DetectorFala e o VAD do Gemini esperam (0,8 = o de sempre)
    "no_follow_up_while_music": True, "no_follow_up_after_home_commands": True, "end_of_speech_pause_s": 0.8,
    # 27/11 (music_wake.py): with music playing, a word with a sure base score skips its verifier and its voice gate
    # drops to music_voice_threshold, until music_hold_s after it stops. None = auto (on, 26/12); bool = forced
    "music_relaxed_wake": None, "music_voice_threshold": 0.35, "music_hold_s": 5.0,
    # 21/11: com ela falando nada vai ao Gemini; só a palavra a interrompe (a resposta vira recado)
    "only_wake_word_interrupts": True,
    "alarm_ramp_s": 0,  # alarme crescente (0 = desligado): segundos para o alarme subir ao volume de alertas
    # 26/11 (two-beam listening): dois feixes (quem fala x TV); azimute da TV em graus, None = sem TV
    "two_beam_listening": True, "tv_azimuth_deg": None, "tv_elevation_deg": 0,
    # Tarefa 12 (tv-proof): feixe de escuta no canal 0 do XVF3800 (só idle); ganho em dB sobre o canal do feixe;
    # voice_gate False vai à oferta do bot e desliga o portão de voz dele (só para medir)
    "listen_beam": True, "listen_gain_db": 11.0, "voice_gate": True,
    "pi_turns_without_lock": True,  # Tarefa 13b: sem a trava de feixe, a Pi ainda dirige os turnos (turn_mode pi_unlocked)
    "caller_margin_db": 3.0, "tv_margin_db": 6.0, "caller_silence_s": 1.5, "turn_max_s": 60,
    "speech_max_s": 15,  # R13: teto de fala contínua (s) antes de a conversa fechar por `fala_longa`
    # spec 2026-10-24 (wakeword-retrain): palavras configuráveis. `modo_friday` e o `modo` de cada extra:
    # ativa (acorda) | sombra (só registra) | desligada (carregada, mas não ouvida). Config antiga = como hoje.
    "modo_friday": "ativa", "palavras_extras": [  # 18/11 (dono): as duas palavras ativas de fábrica; sem verificador até o cadastro de voz
        {"nome": "sexta_feira", "arquivo": "/home/jose/modelos/sexta_feira.onnx", "limiar": 0.5, "modo": "ativa",
         "paciencia": 2}],
    # 02/11/2026: gravação contínua do ambiente até "AAAA-MM-DDTHH:MM" (hora local, até 24 h à frente); None = desligada
    "gravar_ambiente_ate": None,
    # 09/11/2026: janela diária "HH:MM-HH:MM" (hora local) guardada aqui; grava todo dia sem depender do HA nem da rede
    # 18/11 (dono): de fábrica "08:00-22:00" (migração 0007 liga nos já instalados que não adotaram nenhuma das duas)
    "gravar_ambiente_janela": "08:00-22:00",
}
MODOS_PALAVRA = ("ativa", "sombra", "desligada")
PRE_GRAVACAO_MAX_S = 2  # o programa dimensiona o buffer `recentes` por este máximo
# chave -> (tipos aceitos, mínimo, máximo); a senha nunca é alterável pela porta
_REGRAS = {
    "espera_inicial_s": ((int, float), 1, 30), "continuacao_s": ((int, float), 0, 60),
    "cerebro_fim_s": ((int, float), 0, 60),
    "limiar_palavra": ((int, float), 0.05, 0.99), "limiar_palavra_manual": ((bool,), None, None),
    "limiar_voz_palavra": ((int, float), 0, 0.99),
    "janela_voz_palavra": ((int,), 1, 25),
    "volume": ((int,), 0, 11), "volume_pct": ((int,), 0, 100), "volume_alertas": ((int,), 1, 10),
    "volume_sons": ((int, float), -40, 0), "nao_perturbe": ((bool,), None, None),
    "pre_gravacao_s": ((int, float), 0, PRE_GRAVACAO_MAX_S), "gravar_ativacoes": ((bool,), None, None),
    "comodo": ((str,), 1, 40),  # texto: mínimo e máximo valem para o tamanho
    "espera_resposta_s": ((int, float), 2, 30),
    "verificador": ((str, type(None)), 1, 200), "limiar_verificador": ((int, float), 0.05, 0.99),
    "whisper_min_ratio_db": ((int, float, type(None)), -10, 40),
    "quiet_floor_dbfs": ((int, float, type(None)), -90, -20), "quiet_gain_db": ((int, float), 0, 24),
    "music_duck_percent": ((int,), 0, MUSIC_DUCK_MAX), "music_restore_s": ((int, float), 0, 10),
    "agente_url": ((str, type(None)), 1, 200),
    "mudo": ((bool,), None, None), "sons_turno": ((bool,), None, None), "xvf_sys_delay": ((int,), 0, 256), "beam_lock": ((bool,), None, None),
    "xvf_conversa_canal0": ((bool,), None, None),
    "speech_max_s": ((int, float), 5, 120), "alarm_ramp_s": ((int, float), 0, 120),
    "eco_portao_db": ((int, float, type(None)), -90, 0),
    "close_mic_awaiting_reply": ((bool,), None, None), "keep_listening_while_speaking": ((bool,), None, None),
    "no_follow_up_while_music": ((bool,), None, None), "no_follow_up_after_home_commands": ((bool,), None, None),
    "music_relaxed_wake": ((bool, type(None)), None, None), "music_voice_threshold": ((int, float), 0, 0.99),
    "music_hold_s": ((int, float), 0, 30),
    "only_wake_word_interrupts": ((bool,), None, None),
    "end_of_speech_pause_s": ((int, float), 0.5, 2.0),
    "two_beam_listening": ((bool,), None, None),
    "listen_beam": ((bool,), None, None), "listen_gain_db": ((int, float), 0, 30), "voice_gate": ((bool,), None, None),
    "pi_turns_without_lock": ((bool,), None, None),
    "tv_azimuth_deg": ((int, float, type(None)), 0, 359.9), "tv_elevation_deg": ((int, float), 0, 80),
    "caller_margin_db": ((int, float), 0, 20), "tv_margin_db": ((int, float), 0, 20),
    "caller_silence_s": ((int, float), 0.5, 5), "turn_max_s": ((int, float), 10, 300),
}


SONS_DE_TURNO = ("inicio", "fim")


def som_permitido(cfg: dict, nome: str) -> bool:
    """`sons_turno` falso pula só os sons de início e fim de turno; alarme, volume, erro etc. seguem tocando."""
    return nome not in SONS_DE_TURNO or cfg.get("sons_turno", True) is not False


def validar_palavras_extras(lista) -> list:
    """spec 2026-10-24: cada extra é {nome, arquivo, limiar, modo[, paciencia, verificador]}; nome = arquivo sem .onnx, único e != "friday".
    Não checa se o arquivo existe: isso é da rota /wakewords (a validação roda também sem arquivo)."""
    def erro(motivo):
        return ValueError(f"palavras_extras: {motivo}")
    if not isinstance(lista, list):
        raise erro("precisa ser uma lista")
    saida, vistos = [], set()
    for e in lista:
        if not isinstance(e, dict):
            raise erro("cada item precisa ser um objeto")
        faltam = [k for k in ("nome", "arquivo", "limiar", "modo") if k not in e]
        if faltam:
            raise erro(f"campo faltando: {', '.join(faltam)}")
        nome, arquivo, limiar, modo = e["nome"], e["arquivo"], e["limiar"], e["modo"]
        if not isinstance(nome, str) or not isinstance(arquivo, str) or not nome or not arquivo:
            raise erro("nome e arquivo precisam ser texto")
        if nome != os.path.splitext(os.path.basename(arquivo))[0]:
            raise erro(f"nome '{nome}' difere do arquivo")
        if nome == "friday":
            raise erro("'friday' é reservado")
        if nome in vistos:
            raise erro(f"nome duplicado: {nome}")
        vistos.add(nome)
        if modo not in MODOS_PALAVRA:
            raise erro(f"modo é um de {MODOS_PALAVRA}")
        if isinstance(limiar, bool) or not isinstance(limiar, (int, float)) or not (0.05 <= limiar <= 0.99):
            raise erro("limiar fora de 0.05..0.99")
        item = {"nome": nome, "arquivo": arquivo, "limiar": float(limiar), "modo": modo}
        if "paciencia" in e:  # 02/11: quadros seguidos acima do limiar para disparar (opcional; sem ele, 1)
            p = e["paciencia"]
            if isinstance(p, bool) or not isinstance(p, int) or not (1 <= p <= 5):
                raise erro("paciencia é um inteiro de 1 a 5")
            item["paciencia"] = p
        if "verificador" in e:  # 02/11: verificador de voz próprio da extra (caminho do .pkl; opcional)
            v = e["verificador"]
            if not isinstance(v, str) or not (1 <= len(v) <= 200):
                raise erro("verificador é o caminho do .pkl (texto de 1 a 200)")
            item["verificador"] = v
        if "limiar_manual" in e:  # Task 11b: limiar posto à mão pelo dono (o aprendizado de voz não muda)
            if not isinstance(e["limiar_manual"], bool):
                raise erro("limiar_manual é verdadeiro ou falso")
            if e["limiar_manual"]:
                item["limiar_manual"] = True
        saida.append(item)
    return saida


def _posicao_gravada(pct: int) -> int:
    """A chave `volume` do config.json, nunca abaixo de 1: após um rollback, a versão anterior deixa o XVF3800 quase
    mudo na posição 0. Só o que é gravado; a posição falada e a das respostas continuam podendo ser 0."""
    return max(1, escala.posicao_de_pct(pct))


def pct_efetivo(cfg: dict):
    """O volume em %. `volume_pct` vale enquanto combina com `volume`; se não combina, um programa antigo (rollback)
    mudou `volume`, que é a mudança mais nova. None = nenhum dos dois."""
    pct, pos = cfg.get("volume_pct"), cfg.get("volume")
    if pct is None:
        return None if pos is None else escala.grade(pos)
    if pos is not None and _posicao_gravada(pct) != pos:
        return escala.grade(pos)
    return pct


def _par_volume(cfg: dict, pct) -> None:
    if pct is not None:
        cfg["volume_pct"], cfg["volume"] = pct, _posicao_gravada(pct)


def ler_ou_criar_id(caminho: str) -> str:
    if os.path.exists(caminho):
        with open(caminho) as f:
            return f.read().strip()
    sid = "sat-" + secrets.token_hex(3)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    with open(caminho, "w") as f:
        f.write(sid + "\n")
    return sid


def gravar(caminho: str, cfg: dict):
    pasta = os.path.dirname(caminho) or "."
    fd, tmp = tempfile.mkstemp(dir=pasta, prefix=".config-")
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, caminho)


CASA = "/etc/friday-satelite/house.json"  # valores da casa gravados na imagem (endereço da VM); nunca no repo


def _casa(caminho: str) -> dict:
    try:
        with open(caminho) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def promover_versao(pasta: str) -> None:
    """install.sh grava FRIDAY_VERSION.pending; só ao arrancar o código novo está carregado, então só aqui ele vira
    FRIDAY_VERSION (que o agente informa à integração). Um reinício adiado deixa a versão antiga visível até lá."""
    pend = os.path.join(pasta, "FRIDAY_VERSION.pending")
    if os.path.exists(pend):
        os.replace(pend, os.path.join(pasta, "FRIDAY_VERSION"))


class ConfiguracaoIncompleta(RuntimeError):
    """Falta um valor da casa sem o qual o satélite não fala com a F.R.I.D.A.Y."""


def exigir_endereco(cfg: dict, casa: str = CASA) -> None:
    """Sem `endereco_friday` o satélite liga e nunca conecta; parar já, dizendo qual chave e qual arquivo."""
    if not cfg.get("endereco_friday"):
        raise ConfiguracaoIncompleta(
            f"endereco_friday ausente: grave-o em {casa} (a imagem o escreve no build) ou no config.json")


def _duck_valido(valor) -> int:
    """Valor guardado do ducking: acima do teto vira o teto (build com teto maior, arquivo editado à mão); abaixo de 0
    vira 0 (desligado); lixo vira o padrão. `carregar` não validava nada disto e o ducker aceita qualquer número."""
    if isinstance(valor, bool) or not isinstance(valor, int):
        return PADROES["music_duck_percent"]
    return max(0, min(valor, MUSIC_DUCK_MAX))


def carregar(caminho: str, casa: str = CASA) -> dict:
    cfg = dict(PADROES)
    da_casa = _casa(casa)
    cfg.update(da_casa)
    if os.path.exists(caminho):
        with open(caminho) as f:
            gravado = json.load(f)
        # 17/11: o firstboot grava PADROES (endereco_friday null) no config.json; um null ali não apaga o valor da casa
        cfg.update({k: v for k, v in gravado.items() if not (v is None and da_casa.get(k) is not None)})
        # sons: mescla, senão um config.json antigo (só inicio/fim/erro) apagaria os sons novos
        cfg["sons"] = dict(PADROES["sons"], **(gravado.get("sons") or {}))
    _par_volume(cfg, pct_efetivo(cfg))
    cfg["music_duck_percent"] = _duck_valido(cfg.get("music_duck_percent"))
    if not cfg.get("senha_porta_local"):
        cfg["senha_porta_local"] = secrets.token_urlsafe(32)
        gravar(caminho, cfg)
    elif not os.path.exists(caminho):
        gravar(caminho, cfg)
    return cfg


def _id_ativacao_valido(valor) -> bool:
    return isinstance(valor, str) and re.fullmatch(r"[0-9a-f]{12}", valor) is not None


def turn_proposals_ok(cfg: dict, arg) -> bool:
    """Spec 2026-12-14 (escopo): a conversa que uma pessoa abre (palavra ou botão verde), sem sussurro, com a regra
    "só a palavra interrompe" ligada. Entrega, timer e apresentação (a Pi abre; `arg` traz a chave deles, sem a
    palavra) e o sussurro seguem como antes."""
    if cfg.get("only_wake_word_interrupts") is False:
        return False
    if not arg:
        return True
    return bool(arg.get("wake_word")) and not arg.get("whisper")


def dados_conexao(sid: str, cfg: dict, extras: dict = None, turn_proposals: bool = False) -> dict:
    """request_data da oferta WebRTC: origem, id e, se configurado, o cômodo. `extras`: {"entrega": id} ou
    {"timer": {...}} quando a própria Pi abre a conversa (spec 2026-10-12 §2 e §3). `turn_proposals`: a Pi fala o
    protocolo de turnos (spec 2026-12-14); só vai quando verdadeiro."""
    dados = {"origem": "satelite", "satelite_id": sid}
    if turn_proposals:
        dados["turn_proposals"] = 1
    if extras:
        dados.update(extras)
        if dados.get("pi_turns") is not True:  # só vai quando verdadeiro (two-beam: a Pi decide os turnos)
            dados.pop("pi_turns", None)
    dados.pop("captured_at", None)  # a hora da captura é da trava, não do servidor
    if cfg.get("comodo"):
        dados["comodo"] = cfg["comodo"]
    if cfg.get("nao_perturbe"):
        dados["nao_perturbe"] = True  # a Friday sabe e não entrega resposta atrasada (D11)
    if cfg.get("voice_gate") is False:  # Tarefa 12: o bot só desliga o portão de voz quando a config pede
        dados["voice_gate"] = False
    if extras and extras.get("activation_id") is not None and not _id_ativacao_valido(extras["activation_id"]):
        dados.pop("activation_id", None)  # formato fixo (12 hex); qualquer outra coisa não vai ao bot
    pausa = cfg.get("end_of_speech_pause_s", 0.8)
    if pausa != 0.8:  # 04/11: o bot ajusta a pausa de fim de fala do Gemini; em 0,8 nada muda
        dados["end_of_speech_pause_s"] = pausa
    return dados


def dois_feixes_permitido(cfg: dict, placa: str) -> bool:
    """Escuta por dois feixes só na XVF3800 e com a regra "só a palavra interrompe" ligada."""
    return (placa == "xvf3800" and cfg.get("two_beam_listening") is not False
            and cfg.get("only_wake_word_interrupts") is not False)


def motivo_v046(cfg: dict, placa: str, arg) -> str:
    """Por que uma conversa NÃO tenta dois feixes (None = pode tentar): `not_permitted`, `whisper` ou `no_wake_word`."""
    if not dois_feixes_permitido(cfg, placa):
        return "not_permitted"
    if arg and arg.get("whisper"):
        return "whisper"
    return None if arg and arg.get("wake_word") else "no_wake_word"


CHAVES_DOIS_FEIXES = ("two_beam_listening", "tv_azimuth_deg", "tv_elevation_deg", "caller_margin_db", "tv_margin_db",
                      "caller_silence_s", "turn_max_s", "only_wake_word_interrupts")


def resumo_dois_feixes(cfg: dict, placa: str) -> dict:
    """Corpo do `two_beam_config` (rastreabilidade): o que está ligado e, se não pode, por quê."""
    permitido = dois_feixes_permitido(cfg, placa)
    por_que = (None if permitido else "board" if placa != "xvf3800"
               else "off" if cfg.get("two_beam_listening") is False else "only_word_off")
    return {"enabled": cfg.get("two_beam_listening") is not False, "permitted": permitido, "why_not": por_que,
            "tv_azimuth_deg": cfg.get("tv_azimuth_deg"), "tv_elevation_deg": cfg.get("tv_elevation_deg"),
            "caller_margin_db": cfg.get("caller_margin_db"), "tv_margin_db": cfg.get("tv_margin_db"),
            "caller_silence_s": cfg.get("caller_silence_s"), "turn_max_s": cfg.get("turn_max_s")}


def validar_mudancas(atual: dict, mudancas: dict) -> dict:
    if not isinstance(mudancas, dict):
        raise ValueError("corpo precisa ser um objeto")
    novo = dict(atual)
    for k, v in mudancas.items():
        if k == "palavras_extras":  # spec 2026-10-24
            novo[k] = validar_palavras_extras(v)
            continue
        if k == "gravar_ambiente_ate":  # 02/11 (ambiente.py)
            import ambiente
            novo[k] = ambiente.interpretar_ate(v, datetime.datetime.now())
            continue
        if k == "gravar_ambiente_janela":  # 09/11 (ambiente.py)
            import ambiente
            novo[k] = ambiente.interpretar_janela(v)
            continue
        if k == "modo_friday":
            if v not in MODOS_PALAVRA or not isinstance(v, str):
                raise ValueError(f"modo_friday: um de {MODOS_PALAVRA}")
            novo[k] = v
            continue
        if k == "speech_max_s" and v == 0 and not isinstance(v, bool):  # 10/11: 0 desliga o teto (R13)
            novo[k] = 0
            continue
        if k not in _REGRAS:
            raise ValueError(f"chave não alterável: {k}")
        tipos, minimo, maximo = _REGRAS[k]
        if v is None and type(None) in tipos:  # D13: "verificador": null desliga
            novo[k] = None
            continue
        if isinstance(v, bool) and bool not in tipos:
            raise ValueError(f"{k}: tipo inválido")
        if not isinstance(v, tipos):
            raise ValueError(f"{k}: tipo inválido")
        medida = len(v.strip()) if isinstance(v, str) else v
        if minimo is not None and not (minimo <= medida <= maximo):
            raise ValueError(f"{k}: fora de {minimo}..{maximo}")
        novo[k] = v
    if mudancas.get("volume_pct") is not None:
        _par_volume(novo, novo["volume_pct"])
    elif mudancas.get("volume") is not None:
        _par_volume(novo, escala.grade(novo["volume"]))
    return novo

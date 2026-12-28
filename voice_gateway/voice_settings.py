"""Configurações da voz escolhidas no Home Assistant (/srv/friday/state/voice-settings.json, Task 15).

O servidor da F.R.I.D.A.Y. (agente) grava o arquivo; o bot lê a cada conversa, sem cache e sem reinício.
O Gemini Live não tem parâmetro de velocidade de fala (só voz e idioma em speech_config), então velocidade
e modo breve viram FATOS no texto de abertura da voz (skill designing-for-friday: fato, não ordem)."""
import json
import os
import re

import local_config

ARQUIVO = os.environ.get("FRIDAY_VOICE_SETTINGS_FILE", "/srv/friday/state/voice-settings.json")
VOZES = {"Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede", "Callirrhoe", "Autonoe",
         "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina", "Erinome", "Algenib", "Rasalgethi",
         "Laomedeia", "Achernar", "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird",
         "Zubenelgenubi", "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat"}
RITMOS = ("slow", "normal", "fast")
MODELO_PADRAO = "models/gemini-4-live"
_MODELO_ANTIGO = "gemini-3.8-live"  # the only saved choice the one-time move to Gemini 4 replaces
TTS_MODELO_PADRAO = "models/gemini-3.8-flash-tts"
# Gemini 3.8 TTS reads the text word for word, so an instruction in the text is spoken. The pace goes in
# speech_metadata.style, with the words of the Gemini documentation ("Pacing and pauses").
_ESTILO_RITMO = {"slow": "speaking slowly", "fast": "speaking rapidly"}
_MODELO = re.compile(r"(models/)?[A-Za-z0-9][A-Za-z0-9._-]{0,80}")


def migrate_voice_model(settings: dict) -> tuple:
    """One-time move of a saved Gemini 3.8 Live choice to Gemini 4 Live (plan 2026-12-14 Task 3).

    Returns (new dict, whether it changed). The marker `migrated_to_gemini4` is set the first time the file is seen,
    whatever it holds, so a later explicit choice of 3.8 in the select is kept; the replaced choice stays in
    `model_before_gemini4`. Any other saved model (3.9, extended thinking) is a deliberate choice and stays."""
    if settings.get("migrated_to_gemini4"):
        return settings, False
    novo = dict(settings)
    modelo_salvo = novo.get("model")
    if isinstance(modelo_salvo, str) and modelo_salvo.removeprefix("models/") == _MODELO_ANTIGO:
        novo["model_before_gemini4"] = modelo_salvo
        novo["model"] = MODELO_PADRAO
    novo["migrated_to_gemini4"] = True
    return novo, True


def _gravar(caminho, dados) -> None:
    tmp = f"{caminho}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
        f.write("\n")
    try:  # keep the mode and owner the server agent gave the file
        st = os.stat(caminho)
        os.chmod(tmp, st.st_mode & 0o7777)
        os.chown(tmp, st.st_uid, st.st_gid)
    except OSError:
        pass
    os.replace(tmp, caminho)


def ler(caminho=None) -> dict:
    """Só os campos válidos; arquivo ausente ou ilegível = {} (valem as variáveis de ambiente).
    A primeira leitura de um arquivo sem a marca aplica a migração para o Gemini 4 Live e a grava (best effort)."""
    caminho = caminho or ARQUIVO
    try:
        with open(caminho, encoding="utf-8") as f:
            dados = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(dados, dict):
        return {}
    dados, mudou = migrate_voice_model(dados)
    if mudou:
        try:
            _gravar(caminho, dados)
        except OSError:
            pass  # the answer below already carries the migration; the next conversation tries again
    saida = {}
    if dados.get("voice") in VOZES:
        saida["voice"] = dados["voice"]
    if isinstance(dados.get("model"), str) and _MODELO.fullmatch(dados["model"]):
        saida["model"] = dados["model"] if dados["model"].startswith("models/") else "models/" + dados["model"]
    if dados.get("speaking_rate") in RITMOS:
        saida["speaking_rate"] = dados["speaking_rate"]
    if isinstance(dados.get("brief_mode"), bool):
        saida["brief_mode"] = dados["brief_mode"]
    return saida


def fatos(cfg: dict) -> str:
    partes = []
    ritmo = cfg.get("speaking_rate")
    if ritmo == "slow":
        partes.append("A velocidade de fala que o " + local_config.owner() + " escolheu nas configurações para a sua voz é lenta.")
    elif ritmo == "fast":
        partes.append("A velocidade de fala que o " + local_config.owner() + " escolheu nas configurações para a sua voz é rápida.")
    if cfg.get("brief_mode"):
        partes.append("O modo breve está ligado nas configurações: o " + local_config.owner() + " escolheu respostas faladas curtas.")
    return " ".join(partes)


def voz(cfg=None, ambiente=None) -> str:
    """Nome da voz de TODA a conversa (sessão Live e TTS sussurrado): arquivo > FRIDAY_VOICE > Charon."""
    cfg = ler() if cfg is None else cfg
    ambiente = os.environ if ambiente is None else ambiente
    return cfg.get("voice") or ambiente.get("FRIDAY_VOICE") or "Charon"


def modelo(cfg=None, ambiente=None) -> str:
    cfg = ler() if cfg is None else cfg
    ambiente = os.environ if ambiente is None else ambiente
    return cfg.get("model") or ambiente.get("FRIDAY_GEMINI_MODEL") or MODELO_PADRAO


def tts(cfg=None, ambiente=None) -> dict:
    """A identidade do TTS (anúncios e sussurro), numa fonte só: voz = a da conversa, modelo do TTS, ritmo das
    configurações. Trocar a voz no futuro = mudar aqui (ou o arquivo de configurações)."""
    cfg = ler() if cfg is None else cfg
    ambiente = os.environ if ambiente is None else ambiente
    return {"voice": voz(cfg, ambiente),
            "model": ambiente.get("FRIDAY_TTS_MODEL") or ambiente.get("FRIDAY_WHISPER_TTS_MODEL") or TTS_MODELO_PADRAO,
            "rate": cfg.get("speaking_rate") or "normal"}


def tts_style(rate: str, base: str = "") -> str | None:
    """The `speech_metadata.style` of a TTS request: the base style (e.g. "whispers") and the pace. None = no style."""
    return ", ".join(p for p in (base, _ESTILO_RITMO.get(rate)) if p) or None

"""Telegram push for OTA failures, through the `oc` shortcut (OpenClaw inside the friday container).

Pushes wait in a persisted list (`store_pushes`, owned by the caller) until the quiet-hours window opens.
The shortcut needs the container of the voice, which an update can have broken. So an urgent push that it does not take
goes to `unsent` too, one time: Home Assistant then sends it to the phone. It stays in the list for Telegram.
"""
from __future__ import annotations

import subprocess
import time

from friday_agent_core.ota import retry

SEND_TIMEOUT_S = 30


def _left_alpha(tag: str) -> str:
    return f"A {tag} saiu do canal alpha e não será oferecida de novo; a próxima versão substitui."


def format_exhausted(device: str, tag: str, stage: str, error: str, staying_on: str | None,
                     withdrawn: bool = False) -> str:
    stay = f"Segue na versão {staying_on}." if staying_on else "Segue na versão anterior."
    left = f"{_left_alpha(tag)} " if withdrawn else ""
    return (f"F.R.I.D.A.Y.: a atualização {tag} de {device} falhou em {stage} ({error}) "
            f"depois de 5 tentativas. {left}{stay}")


def format_withdrawn(device: str, tag: str, stage: str, error: str, staying_on: str | None) -> str:
    stay = f"Segue na versão {staying_on}." if staying_on else "Segue na versão anterior."
    of = "do servidor" if device == "o servidor" else f"de {device}"
    return (f"F.R.I.D.A.Y.: a atualização {tag} {of} falhou em {stage} ({error}) e voltou atrás. "
            f"{_left_alpha(tag)} {stay}")


def format_rollback_failed(tag: str, error: str, withdrawn: bool = False) -> str:
    left = f" {_left_alpha(tag)}" if withdrawn else ""
    return (f"F.R.I.D.A.Y.: a atualização {tag} do servidor falhou e a volta à versão anterior também ({error}). "
            f"O servidor pode estar fora do ar; as tentativas automáticas pararam.{left}")


def format_blocked(tag: str, reason: str, missing: list[str]) -> str:
    why = ("o acesso ao Proxmox perdeu permissões: " + ", ".join(missing)) if reason == "missing_privileges" \
        else "falta espaço no disco da VM" if reason == "disk" else "o Proxmox não consegue tirar snapshot da VM"
    return (f"F.R.I.D.A.Y.: a atualização {tag} do servidor não foi iniciada: {why}, e esta atualização não poderia "
            "ser desfeita se falhasse. Nada foi alterado no servidor; a atualização só segue depois que o problema for corrigido.")


def format_first_failure(tag: str, stage: str, error: str, retry_at: float | None, now: float,
                         staying_on: str | None) -> str:
    stay = f"Segue na versão {staying_on}." if staying_on else "Segue na versão anterior."
    if retry_at is None:
        again = "Ela aguarda você para tentar de novo."
    else:
        minutes = max(1, round((retry_at - now) / 60))
        when = f"~{minutes} min" if minutes < 90 else f"~{round(minutes / 60)} h"
        again = f"Tenta de novo em {when}."
    return f"F.R.I.D.A.Y.: a atualização {tag} do servidor falhou em {stage} ({error}). {again} {stay}"


def format_promoted(tag: str) -> str:
    return f"F.R.I.D.A.Y. {tag} passou na prova do alpha e agora é a versão stable."


def format_block_too_late(tag: str) -> str:
    return (f"F.R.I.D.A.Y. {tag}: o bloqueio da promoção chegou tarde demais; a versão já estava sendo promovida "
            "e agora é a stable.")


def format_system_failed(number: str, room: str, error: str) -> str:
    return (f"F.R.I.D.A.Y.: a atualização do sistema {number} em {room} falhou ({error}) e voltou atrás. "
            "O satélite continua funcionando.")


def format_system_no_answer(number: str, room: str) -> str:
    return (f"F.R.I.D.A.Y.: {room} não respondeu depois da atualização do sistema {number}. "
            "Pode ser preciso religar o satélite na tomada.")


def format_system_broken(number: str, room: str, tried: bool = True) -> str:
    """`tried` False: no way back was tried, because the satellite has none."""
    return (f"F.R.I.D.A.Y.: {room} não consegue funcionar depois da atualização do sistema {number}, "
            + ("e a volta também falhou." if tried else "e não há cópia da versão anterior para voltar atrás."))


def format_system_severe_no_alpha(number: str) -> str:
    return (f"F.R.I.D.A.Y.: há uma correção grave no conjunto {number}, mas nenhum satélite está em alpha para "
            "prová-la. Promova na página System OTA ou ponha um satélite em alpha.")


SYSTEM_NO_WAY_BACK = "o satélite não consegue guardar uma cópia da versão atual para voltar atrás"


def format_system_held(items: str, reason: str) -> str:
    return f"F.R.I.D.A.Y.: {items} está retido há 14 dias nas atualizações do sistema. Motivo: {reason}."


def format_system_held_by_fault(room: str) -> str:
    return (f"F.R.I.D.A.Y.: {room} teve um problema há mais de 24 horas e ainda não mostrou que voltou ao normal. "
            "As atualizações do sistema em teste nesse satélite esperam por isso. Deixe o satélite ligado e com a voz "
            "ligada.")


def format_system_gave_up(items: str, room: str | None = None) -> str:
    where = f" em {room}" if room else ""
    return f"F.R.I.D.A.Y.: depois de 6 tentativas, {items} ficou retido{where} nas atualizações do sistema."


def format_system_stays(number: str, room: str, error: str) -> str:
    """The owner asked for the way back, and the satellite could not start it."""
    return (f"F.R.I.D.A.Y.: {room} não conseguiu voltar atrás da atualização do sistema {number} ({error}) e "
            "continua com ela.")


def format_system_new_debian(codename: str) -> str:
    return (f"F.R.I.D.A.Y.: saiu um Debian novo ({codename}). Os satélites continuam no atual; a troca precisa de "
            "um cartão novo.")


def format_system_server_failed(number: str, error: str) -> str:
    return (f"F.R.I.D.A.Y.: a atualização do sistema {number} do servidor falhou ({error}) e voltou atrás. "
            "O servidor continua funcionando como antes.")


def format_system_server_broken(number: str, error: str) -> str:
    return (f"F.R.I.D.A.Y.: a atualização do sistema {number} do servidor falhou e a volta também ({error}). "
            "O servidor pode estar fora do ar.")


def format_system_server_fault_stays(number: str, waits: bool = False) -> str:
    """The previous image does not work either, so the fault is not of the set. `waits`: for the owner, from now on."""
    return (f"F.R.I.D.A.Y.: o servidor não está funcionando. Voltar atrás da atualização do sistema {number} não "
            "resolveu: a causa é outra." + (
                " Já é a segunda vez, então ela só entra de novo quando você apertar Retomar na página System OTA."
                if waits else ""))


SYSTEM_SERVER_WAITS = {     # why the server did not change; any other text is an error, and is shown as it is
    "heavy_idle": "não houve 30 minutos sem uso",
    "busy": "sempre havia uma conversa ou um trabalho dela em andamento",
    "ota": "há uma atualização da F.R.I.D.A.Y. na frente",
    "satellite": "sempre havia um satélite em atualização",
    "reminder": "sempre havia um lembrete para a hora seguinte",
    "held": "as versões novas falharam e estão retidas",
    "proof": "a atualização anterior ainda está em prova",
    "disk": "falta espaço no disco da VM",
}


def format_system_server_stuck(days: int, why: str) -> str:
    return (f"F.R.I.D.A.Y.: há {days} dias as atualizações do sistema não chegam ao servidor. "
            f"Motivo: {SYSTEM_SERVER_WAITS.get(why, why)}.")


class Notifier:
    def __init__(self, chat: str, run=subprocess.run, clock=time.time, tz=None, unsent=None):
        if not chat or not chat.strip():
            raise ValueError("telegram chat is empty")
        self.chat = chat.strip()
        self._run = run
        self._clock = clock
        self._tz = tz
        self._unsent = unsent

    def queue(self, text: str, store_pushes: list[dict], urgent: bool = False) -> None:
        """`urgent` ignores the quiet hours: the push is due now."""
        now = self._clock()
        store_pushes.append({"at": now, "text": text, "urgent": True} if urgent
                            else {"at": retry.push_at(now, self._tz), "text": text})

    def _send(self, text: str) -> bool:
        cmd = ["oc", "message", "send", "--channel", "telegram", "--target", self.chat, "-m", text]
        try:
            res = self._run(cmd, timeout=SEND_TIMEOUT_S, capture_output=True, text=True)
        except (OSError, subprocess.SubprocessError):
            return False
        return res.returncode == 0

    def flush(self, store_pushes: list[dict]) -> int:
        now = self._clock()
        kept, sent = [], 0
        for push in store_pushes:
            due = push.get("at", 0) <= now
            if due and self._send(push["text"]):
                sent += 1
                continue
            kept.append(push)
            if due and push.get("urgent") and self._unsent:
                self._unsent(push["text"])
                push["urgent"] = False      # told
        store_pushes[:] = kept
        return sent


class NullNotifier:
    """No FRIDAY_TELEGRAM_CHAT: pushes stay queued in the state (visible in HA) and are never sent. An urgent one goes the
    other way once, as when Telegram does not take it."""

    def __init__(self, unsent=None):
        self._unsent = unsent

    def queue(self, text: str, store_pushes: list[dict], urgent: bool = False) -> None:
        store_pushes.append({"at": 0, "text": text, "urgent": True} if urgent else {"at": 0, "text": text})

    def flush(self, store_pushes: list[dict]) -> int:
        for push in store_pushes:
            if push.get("urgent") and self._unsent:
                self._unsent(push["text"])
                push["urgent"] = False      # told
        return 0


def notifier_for(chat: str | None, unsent=None):
    """The real Notifier when a Telegram chat is configured; a blank or missing chat gives the NullNotifier."""
    return Notifier(chat, unsent=unsent) if chat and chat.strip() else NullNotifier(unsent)

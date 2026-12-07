"""Telegram push for OTA failures, through the `oc` shortcut (OpenClaw inside the friday container).

Pushes wait in a persisted list (`store_pushes`, owned by the caller) until the quiet-hours window opens.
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
        else "o Proxmox não consegue tirar snapshot da VM"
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


class Notifier:
    def __init__(self, chat: str, run=subprocess.run, clock=time.time, tz=None):
        if not chat or not chat.strip():
            raise ValueError("telegram chat is empty")
        self.chat = chat.strip()
        self._run = run
        self._clock = clock
        self._tz = tz

    def queue(self, text: str, store_pushes: list[dict]) -> None:
        store_pushes.append({"at": retry.push_at(self._clock(), self._tz), "text": text})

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
            if push.get("at", 0) <= now and self._send(push["text"]):
                sent += 1
            else:
                kept.append(push)
        store_pushes[:] = kept
        return sent


class NullNotifier:
    """No FRIDAY_TELEGRAM_CHAT: pushes stay queued in the state (visible in HA) and are never sent."""

    def queue(self, text: str, store_pushes: list[dict]) -> None:
        store_pushes.append({"at": 0, "text": text})

    def flush(self, store_pushes: list[dict]) -> int:
        return 0


def notifier_for(chat: str | None):
    """The real Notifier when a Telegram chat is configured; a blank or missing chat gives the NullNotifier."""
    return Notifier(chat) if chat and chat.strip() else NullNotifier()

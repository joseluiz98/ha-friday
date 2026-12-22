"""Creates, lists and cancels reminder jobs of the brain with one fixed delivery shape.

Every reminder goes to Telegram and to the satellite webhook; the job's final reply is the text delivered. The
webhook names the satellite where the reminder was asked, and the bot rings that one.
Usage: criar.sh create --name NAME (--at ISO | --cron EXPR) --message TEXTO --from (SATELLITE_ID | telegram)
                       [--tools-extra T ...] [--thinking N]
       criar.sh list
       criar.sh cancel ID
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

WEBHOOK_URL = "http://127.0.0.1:7860/reminder"
_SATELLITE_ID = re.compile(r"sat-[0-9a-f]{6}")
TIMEZONE = "America/Sao_Paulo"
REMINDER_TOOLS: list[str] = ["read", "web_search", "web_fetch", "memory_search", "memory_get"]
FORBIDDEN_TOOLS: frozenset[str] = frozenset(
    {"message", "conversations_send", "conversations_turn", "sessions_send", "sessions_spawn", "tts"})
PREAMBLE = (
    "This is a scheduled reminder for {DONO}. Your final reply is the reminder: the scheduler sends it to {DONO} "
    "on Telegram and rings it at home. This run has no send tool, so answer with the text itself, in the language "
    "of the reminder."
)


def run_gateway(method: str, params: dict) -> dict:
    out = subprocess.run(["openclaw", "gateway", "call", method, "--params", json.dumps(params), "--json"],
                         capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


def _schedule(at, cron, now):
    if at is not None:
        when = datetime.fromisoformat(at)
        if when.tzinfo is None:
            when = when.replace(tzinfo=ZoneInfo(TIMEZONE))
        if when <= now:
            raise ValueError("o horário já passou")
        return {"kind": "at", "at": when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return {"kind": "cron", "expr": cron, "tz": TIMEZONE}


def _webhook(origin: str | None) -> str:
    """A bot from before 22/12/2026 ignores the query and rings the first satellite; a new path would get a 404 there."""
    if origin == "telegram":
        return WEBHOOK_URL
    if origin and _SATELLITE_ID.fullmatch(origin):
        return f"{WEBHOOK_URL}?satellite={origin}"
    raise ValueError("--from diz onde o lembrete foi pedido, e é lá que ele toca: o id do satélite que está no "
                     "prefixo do pedido ([pedido vindo do satélite de voz sat-xxxxxx]), ou telegram quando o pedido "
                     "não veio de um satélite. Nada foi criado")


def build_job(name: str, message: str, *, at: str | None, cron: str | None, telegram_chat: str, origin: str | None,
              tools_extra: list[str] | None = None, thinking: str | None = None,
              now: datetime | None = None) -> dict:
    if not message.strip():
        raise ValueError("a mensagem está vazia")
    if (at is None) == (cron is None):
        raise ValueError("informe exatamente um: --at ou --cron")
    extras = list(tools_extra or [])
    forbidden = sorted(set(extras) & FORBIDDEN_TOOLS)
    if forbidden:
        raise ValueError(f"ferramenta proibida num lembrete: {', '.join(forbidden)}")
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo(TIMEZONE))
    schedule = _schedule(at, cron, now)
    payload = {"kind": "agentTurn", "message": PREAMBLE + "\n\n" + message.strip(),
               "toolsAllow": REMINDER_TOOLS + extras}
    if thinking is not None:
        payload["thinking"] = thinking
    job = {"name": name, "enabled": True, "agentId": "friday", "sessionTarget": "isolated", "wakeMode": "now",
           "schedule": schedule, "payload": payload,
           "delivery": {"mode": "announce", "channel": "telegram", "to": telegram_chat,
                        "completionDestination": {"mode": "webhook", "to": _webhook(origin)}}}
    if schedule["kind"] == "at":
        job["deleteAfterRun"] = True
    return job


def _is_reminder(job: dict) -> bool:
    dest = (job.get("delivery") or {}).get("completionDestination") or {}
    return str(dest.get("to") or "").partition("?")[0].endswith("/reminder")


def _next_run(job: dict) -> str:
    ms = job.get("nextRunAtMs") or (job.get("state") or {}).get("nextRunAtMs")
    if not ms:
        return "-"
    return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str], call=run_gateway, telegram_chat: str | None = None) -> int:
    parser = argparse.ArgumentParser(prog="criar.sh")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("--name", required=True)
    when = create.add_mutually_exclusive_group()
    when.add_argument("--at")
    when.add_argument("--cron")
    create.add_argument("--message", required=True)
    create.add_argument("--from", dest="origin", default=None)  # refused in _webhook, with the reason
    create.add_argument("--tools-extra", nargs="+", default=None)
    create.add_argument("--thinking", default=None)
    sub.add_parser("list")
    cancel = sub.add_parser("cancel")
    cancel.add_argument("id")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            chat = telegram_chat if telegram_chat is not None else os.environ.get("FRIDAY_TELEGRAM_CHAT", "")
            if not chat:
                raise ValueError("FRIDAY_TELEGRAM_CHAT não configurado")
            job = build_job(args.name, args.message, at=args.at, cron=args.cron, telegram_chat=chat,
                            origin=args.origin, tools_extra=args.tools_extra, thinking=args.thinking)
            result = call("cron.add", job)
            print(f"created {result['id']}")
        elif args.cmd == "list":
            result = call("cron.list", {})
            jobs = result["jobs"] if isinstance(result, dict) else result
            for job in jobs:
                if _is_reminder(job):
                    print(f"{job['id']}\t{_next_run(job)}\t{job['name']}")
        else:
            call("cron.remove", {"id": args.id})
            print(f"removed {args.id}")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as exc:
        print(f"error: openclaw falhou: {exc.stderr.strip()}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

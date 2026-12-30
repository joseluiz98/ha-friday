"""Creates, lists and cancels reminder jobs of the brain with one fixed delivery shape.

Every reminder goes to Telegram and to the satellite webhook. The webhook names the satellite where the reminder was
asked, and the bot rings that one. The text is fixed, so no model runs at the time of the reminder and none can fail
(30/12/2026). Only `--work` makes a job that the brain runs; if that run fails, the bot delivers the text of --message.
Usage: criar.sh create --name NAME --message TEXTO --from (SATELLITE_ID | telegram)
                       (--at ISO | --cron EXPR | --business-day DIA --time HH:MM [--move next] [--months 1,7])
                       [--work TAREFA [--tools-extra T ...] [--thinking N]]
       criar.sh list
       criar.sh cancel ID
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True  # no __pycache__ in the skill folder
import business_day  # noqa: E402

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
WORK_OPENING = "Before the reply, do this: "  # the voice gateway and the server agent cut the text of the reminder here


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


def business_day_job(day: int, clock: str, move: str, months: str, text: str) -> tuple[dict, dict]:
    """(schedule, payload) of a monthly reminder that moves when the day is not a business day."""
    found = re.fullmatch(r"([01]?[0-9]|2[0-3]):([0-5][0-9])", clock or "")
    if not found:
        raise ValueError("--business-day precisa de --time HH:MM")
    if not 1 <= day <= 31:
        raise ValueError("--business-day é um dia do mês, de 1 a 31")
    if months != "*" and not all(m.isdigit() and 1 <= int(m) <= 12 for m in months.split(",")):
        raise ValueError("--months são números de 1 a 12, separados por vírgula")
    days, cron_months = business_day.cron_days(day, move, months)
    return ({"kind": "cron", "expr": f"{int(found[2])} {int(found[1])} {days} {cron_months} *", "tz": TIMEZONE},
            {"kind": "command", "argv": ["python3", os.path.abspath(business_day.__file__), str(day), move, months, text]})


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
              now: datetime | None = None, work: str | None = None, day: int | None = None, clock: str | None = None,
              move: str = "previous", months: str = "*") -> dict:
    if not message.strip():
        raise ValueError("a mensagem está vazia")
    if sum(way is not None for way in (at, cron, day)) != 1:
        raise ValueError("informe exatamente um: --at, --cron ou --business-day")
    extras = list(tools_extra or [])
    work = (work or "").strip()
    if work and day is not None:
        raise ValueError("--business-day é só para texto fixo: não combina com --work")
    if not work and (extras or thinking is not None):
        raise ValueError("--tools-extra e --thinking só valem com --work: sem ele o texto toca como está")
    forbidden = sorted(set(extras) & FORBIDDEN_TOOLS)
    if forbidden:
        raise ValueError(f"ferramenta proibida num lembrete: {', '.join(forbidden)}")
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo(TIMEZONE))
    if day is not None:
        schedule, payload = business_day_job(day, clock, move, months, message.strip())
    else:
        schedule, payload = _schedule(at, cron, now), {"kind": "command", "argv": ["printf", "%s", message.strip()]}
    if work:
        payload = {"kind": "agentTurn", "message": f"{PREAMBLE}\n\n{message.strip()}\n\n{WORK_OPENING}{work}",
                   "toolsAllow": REMINDER_TOOLS + extras}
        if thinking is not None:
            payload["thinking"] = thinking
    job = {"name": name, "enabled": True, "agentId": "friday", "sessionTarget": "isolated", "wakeMode": "now",
           "schedule": schedule, "payload": payload,
           "failureAlert": False,  # the bot tells about a failure, in the language of the house and with the text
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
    when = datetime.fromtimestamp(int(ms) / 1000, timezone.utc)
    argv = (job.get("payload") or {}).get("argv") or []
    if len(argv) == 6 and argv[1].endswith("/business_day.py"):  # the next run is only a check of the day
        local = when.astimezone(ZoneInfo(TIMEZONE))
        day = business_day.next_target(local.date(), int(argv[2]), argv[3], argv[4])
        when = local.replace(year=day.year, month=day.month, day=day.day).astimezone(timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str], call=run_gateway, telegram_chat: str | None = None) -> int:
    parser = argparse.ArgumentParser(prog="criar.sh")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("--name", required=True)
    when = create.add_mutually_exclusive_group()
    when.add_argument("--at")
    when.add_argument("--cron")
    when.add_argument("--business-day", type=int, metavar="DIA", help="dia do mês; muda se não for dia útil")
    create.add_argument("--time", help="HH:MM, só com --business-day")
    create.add_argument("--move", choices=("previous", "next"), default="previous", help="só com --business-day")
    create.add_argument("--months", default="*", help="só com --business-day, como 1,7")
    create.add_argument("--message", required=True, help="o texto que toca, palavra por palavra")
    create.add_argument("--work", default=None, help="o que pesquisar ou calcular na hora, antes de avisar")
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
                            origin=args.origin, tools_extra=args.tools_extra, thinking=args.thinking,
                            work=args.work, day=args.business_day, clock=args.time, move=args.move, months=args.months)
            result = call("cron.add", job)
            print(f"created {result['id']}")
            if not args.work:
                print("toca com este texto exato, sem pesquisar nada na hora (para isso existe --work): " + args.message.strip())
            if args.business_day is not None:
                now = datetime.now(ZoneInfo(TIMEZONE))
                first = now.date() + timedelta(days=f"{now:%H:%M}" >= args.time.zfill(5))
                print(f"próximo dia: {business_day.next_target(first, args.business_day, args.move, args.months)}")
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

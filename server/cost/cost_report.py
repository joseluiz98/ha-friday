"""Model cost report (pt-BR, Gemini and Claude) for F.R.I.D.A.Y.: day, month, range, projection. Spec 2026-10-23."""
import argparse
import calendar
import json
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import ledger
import official as off
import official_anthropic
import pricing

HISTORY_DAYS = 200
RATIO_DAYS = 5  # closed days with the model that set the estimate of an open day


def brl(x):
    s = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < 0 else "") + "R$ " + s


def num(n):
    return f"{int(n):,}".replace(",", ".")


def dm(d):
    return d.strftime("%d/%m")


def rec_day(r):
    return datetime.fromisoformat(r["ts"]).astimezone(ledger.BRT).date()


def model_of(r):
    return r["model"].removeprefix("models/")


def total_tokens(r):
    return sum(r["tokens"].values())


class Ctx:
    def __init__(self, state_dir, today, sku_map):
        self.state, self.today = Path(state_dir), today
        self.prices = pricing.load_prices()
        first = today - timedelta(days=HISTORY_DAYS)
        self.records, self.skipped = ledger.read(first, today, self.state)
        self.official = off.official_by_day(first, today, self.state, sku_map=sku_map, today=today)
        self._sku_map, self._f = sku_map, {}
        self._usd = defaultdict(float)  # (day, model) -> list price of the usage records
        for r in self.records:
            self._usd[rec_day(r), model_of(r)] += pricing.list_cost_usd(r, self.prices) or 0.0
        official_anthropic.add_to(self.official, self._usd, self.state)
        self._ratio = {}
        self.unpriced = defaultdict(lambda: [0, 0])  # model -> [calls, tokens]
        self._unpriced_seen = set()

    def factor(self, month):
        key = (month.year, month.month)
        if key not in self._f:
            self._f[key] = off.month_factor(month, self.prices, self.official, self._sku_map)
        return self._f[key]

    def _billed(self, day, model):
        """Invoice of a closed day for a model with usage records, or None."""
        o = self.official.get(day)
        if not o or not o["closed"] or self._usd.get((day, model), 0) <= 0:
            return None
        return o["by_model"].get(model)

    def ratio(self, day, model):
        """BRL billed per USD of our usage records. A closed day: its own invoice, so the parts add up to it
        (a model that the invoice does not name got nothing: its cost, if any, is in `others`).
        An open day: the last closed days with that model (Google reports more voice tokens than it bills)."""
        key = (day, model)
        if key not in self._ratio:
            o = self.official.get(day)
            if o and o["closed"] and self._billed(day, model) is None:
                self._ratio[key] = 0.0
                return 0.0
            days = [day] if o and o["closed"] else sorted(
                (d for d in self.official if d < day and self._billed(d, model) is not None), reverse=True)[:RATIO_DAYS]
            self._ratio[key] = (sum(self._billed(d, model) for d in days) / sum(self._usd[d, model] for d in days)
                                if days else official_anthropic.BRL_PER_USD if model.startswith("claude-")
                                else self.factor(day)[0])
        return self._ratio[key]

    def others(self, day):
        """Invoice of a closed day with no usage record behind it: embeddings, TTS, other models."""
        o = self.official.get(day)
        if not o or not o["closed"]:
            return 0.0
        return sum(v for m, v in o["by_model"].items() if self._billed(day, m) is None)

    def est(self, r):
        """BRL of a record, or None (unpriced)."""
        usd = pricing.list_cost_usd(r, self.prices)
        if usd is None:
            return None
        return usd * self.ratio(rec_day(r), model_of(r))

    def total(self, recs, track_unpriced=True):
        t = 0.0
        for r in recs:
            v = self.est(r)
            if v is None:
                if track_unpriced and r["id"] not in self._unpriced_seen:
                    self._unpriced_seen.add(r["id"])
                    u = self.unpriced[r["model"]]
                    u[0] += 1
                    u[1] += total_tokens(r)
            else:
                t += v
        return t


def breakdown(ctx, recs, field):
    g = defaultdict(lambda: [0.0, 0])
    for r in recs:
        v = ctx.est(r)
        a = g[r[field]]
        a[0] += v or 0.0
        a[1] += 1
    return sorted(((k, a[0], a[1]) for k, a in g.items()), key=lambda x: (-x[1], x[0]))


def section(ctx, title, recs, field, others=0.0):
    lines = [f"{title} (fatura nos dias fechados, estimado nos outros):"]
    for k, v, n in breakdown(ctx, recs, field):
        lines.append(f"  {str(k):<18} {brl(v):>14}   {n} chamada{'s' if n != 1 else ''}")
    if abs(others) >= 0.005:
        lines.append(f"  {'outros':<18} {brl(others):>14}   só na fatura, sem registro nosso")
    if len(lines) == 1:
        lines.append("  (nada medido)")
    return lines


def tally(ctx, recs):
    # also registers unpriced models
    ctx.total(recs)


def sections(ctx, recs, others=0.0):
    tally(ctx, recs)
    out = []
    out += section(ctx, "Por fonte", recs, "source", others) + [""]
    out += section(ctx, "Por origem", recs, "origin", others) + [""]
    out += section(ctx, "Por modelo", recs, "model", others)
    return out


def footer(ctx):
    lines = ["", "-- Fontes dos dados --"]
    last = {}
    for r in ctx.records:
        if r["source"] not in last or r["ts"] > last[r["source"]]:
            last[r["source"]] = r["ts"]
    for s in ("voice", "brain", "lucid"):
        if s in last:
            t = datetime.fromisoformat(last[s]).astimezone(ledger.BRT)
            lines.append(f"Última linha de {s}: {t:%d/%m %H:%M}")
        else:
            lines.append(f"Última linha de {s}: nenhuma")
    cur = ctx.state / "brain_cursor.json"
    if cur.exists():
        t = datetime.fromtimestamp(cur.stat().st_mtime, ledger.BRT)
        lines.append(f"Última coleta do cérebro: {t:%d/%m %H:%M}")
    pulled = None
    odir = ctx.state / "official"
    if odir.exists():
        for f in odir.glob("[0-9]*.json"):
            try:
                p = json.loads(f.read_text()).get("pulled_at")
            except (OSError, ValueError):
                continue
            if p and (pulled is None or p > pulled):
                pulled = p
    if pulled:
        t = datetime.fromisoformat(pulled).astimezone(ledger.BRT)
        lines.append(f"Último custo oficial: {t:%d/%m %H:%M}")
    else:
        lines.append("Custo oficial: ainda não disponível (só estimado)")
    claude = official_anthropic.by_day(ctx.state)
    if claude:
        lines.append(f"Custo oficial da Anthropic até: {dm(max(claude))}")
    elif any(model_of(r).startswith("claude-") for r in ctx.records):
        lines.append("Custo oficial da Anthropic: ainda não disponível (Claude pelo preço de tabela)")
    if ctx.skipped:
        lines.append(f"Atenção: {ctx.skipped} linha(s) inválida(s) puladas no registro de uso")
    for m, (n, t) in sorted(ctx.unpriced.items()):
        lines.append(f"Atenção: modelo {m} sem preço na tabela: {n} chamada(s), {num(t)} tokens (não somados)")
    return lines


def factor_line(ctx, month):
    f, label = ctx.factor(month)
    return f"Fator R$/US$ de {month:%m/%Y}: {f:.2f}".replace(".", ",") + f" ({label})"


def parse_day(s, today):
    if s == "hoje":
        return today
    if s == "ontem":
        return today - timedelta(days=1)
    return date.fromisoformat(s)


def parse_month(s, today):
    if s == "este":
        return today.replace(day=1)
    if s == "passado":
        return (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    y, m = s.split("-")
    return date(int(y), int(m), 1)


def cmd_day(ctx, args):
    d = parse_day(args.when, ctx.today)
    recs = [r for r in ctx.records if rec_day(r) == d]
    est = ctx.total(recs)
    o = ctx.official.get(d)
    how = "pela fatura" if o and o["closed"] else "estimado"
    lines = [f"Dia {d:%d/%m/%Y}", f"Total medido, {how}: {brl(est)} em {len(recs)} chamadas"]
    if o:
        lines.append(f"Total oficial: {brl(o['total_brl'])}" + ("" if o["closed"] else " (parcial, o Google ainda corrige)"))
        if o.get("claude_estimated"):
            lines.append("  Claude: preço de tabela, sem custo oficial da Anthropic neste dia" + ("" if o["closed"] else " (fora do total oficial)"))
    else:
        lines.append("Total oficial: ainda não disponível para este dia")
    lines.append(factor_line(ctx, d))
    lines.append("")
    lines += sections(ctx, recs, ctx.others(d))
    return lines


def cmd_month(ctx, args):
    m = parse_month(args.when, ctx.today)
    last = min(m.replace(day=calendar.monthrange(m.year, m.month)[1]), ctx.today)
    by_day = defaultdict(list)
    for r in ctx.records:
        d = rec_day(r)
        if m <= d <= last:
            by_day[d].append(r)
    total, others, n_off, n_est, n_none = 0.0, 0.0, 0, 0, 0
    d = m
    while d <= last:
        o = ctx.official.get(d)
        if o and o["closed"]:
            total += o["total_brl"]
            others += ctx.others(d)
            n_off += 1
        elif by_day.get(d):
            total += ctx.total(by_day[d])
            n_est += 1
        else:
            n_none += 1
        d += timedelta(days=1)
    recs = [r for rs in by_day.values() for r in rs]
    lines = [f"Mês {m:%m/%Y}", f"Total do mês: {brl(total)}",
             f"  {n_off} dia(s) pelo oficial, {n_est} dia(s) pelo estimado, {n_none} dia(s) sem dado",
             factor_line(ctx, m), ""]
    lines += sections(ctx, recs, others)
    return lines


def cmd_range(ctx, args):
    first, last = date.fromisoformat(args.first), date.fromisoformat(args.last)
    recs = [r for r in ctx.records if first <= rec_day(r) <= last
            and (not args.source or r["source"] == args.source) and (not args.origin or r["origin"] == args.origin)]
    filt = "".join([f" fonte={args.source}" if args.source else "", f" origem={args.origin}" if args.origin else ""])
    n = len(recs)
    lines = [f"Período {dm(first)} a {dm(last)}{filt}",
             f"Total medido: {brl(ctx.total(recs))} em {n} chamada{'s' if n != 1 else ''}", ""]
    lines += sections(ctx, recs)
    return lines


def cmd_projection(ctx, args):
    t = ctx.today
    nxt = (t.replace(day=1) + timedelta(days=32)).replace(day=1)
    days_next = calendar.monthrange(nxt.year, nxt.month)[1]
    win_first, win_last = t - timedelta(days=30), t - timedelta(days=1)
    recs = [r for r in ctx.records if win_first <= rec_day(r) <= win_last]
    covered = {}  # source -> days with records in the window; not by model: a model that replaces another is not extra use
    for r in ctx.records:
        start = max(win_first, rec_day(r))
        covered[r["source"]] = max(covered.get(r["source"], 0), (win_last - start).days + 1)
    per_model, model_days = defaultdict(float), {}  # BRL a day at next month's prices
    for r in recs:
        usd = pricing.list_cost_usd(r, ctx.prices, day=nxt)
        if usd is not None:
            per_model[model_of(r)] += usd * ctx.ratio(rec_day(r), model_of(r)) / covered[r["source"]]
            model_days[model_of(r)] = max(covered[r["source"]], model_days.get(model_of(r), 0))
    ctx.total(recs)  # registers the unpriced models
    measured, lines = 0.0, []
    for model, day_brl in sorted(per_model.items()):
        month_brl, days = day_brl * days_next, model_days[model]
        measured += month_brl
        note = f" (medido desde {dm(win_last - timedelta(days=days - 1))}: média de {days} dia(s))" if days < 30 else ""
        lines.append(f"  {model}: {brl(month_brl)} no mês{note}")
    f, label = ctx.factor(t)
    nm_days = [ctx.others(d) for d, o in ctx.official.items() if win_first <= d <= win_last and o["closed"]]
    nm = (sum(nm_days) / len(nm_days)) * days_next if nm_days else 0.0
    out = [f"Projeção para {nxt:%m/%Y} ({days_next} dias)",
           f"Base: média diária de {dm(win_first)} a {dm(win_last)} (30 dias completos), preço vigente em {nxt:%d/%m/%Y}",
           f"Medido projetado, estimado: {brl(measured)}"]
    out += lines
    if nm_days:
        out.append(f"Não medido projetado (média de {len(nm_days)} dia(s) fechados): {brl(nm)}")
    else:
        out.append("Não medido: sem dados oficiais ainda (não entra na projeção)")
    out.append(f"Total projetado: {brl(measured + nm)}")
    out.append(f"Fator R$/US$: {f:.2f}".replace(".", ",") + f" ({label})")
    return out


def build_parser():
    p = argparse.ArgumentParser(prog="cost_report", description="Relatório de custo do Gemini da F.R.I.D.A.Y.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("day")
    s.add_argument("when", nargs="?", default="ontem")
    s = sub.add_parser("month")
    s.add_argument("when", nargs="?", default="este")
    s = sub.add_parser("range")
    s.add_argument("first")
    s.add_argument("last")
    s.add_argument("--source")
    s.add_argument("--origin")
    sub.add_parser("projection")
    return p


def run(argv, state_dir=None, today=None, sku_map=None):
    args = build_parser().parse_args(argv)
    state_dir = state_dir or os.environ.get("FRIDAY_COST_STATE", str(ledger.STATE_DIR))
    today = today or datetime.now(ledger.BRT).date()
    ctx = Ctx(state_dir, today, sku_map)
    lines = {"day": cmd_day, "month": cmd_month, "range": cmd_range, "projection": cmd_projection}[args.cmd](ctx, args)
    return "\n".join(lines + footer(ctx))


def main(argv=None):
    print(run(sys.argv[1:] if argv is None else argv))
    return 0


if __name__ == "__main__":
    sys.exit(main())

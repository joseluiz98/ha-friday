"""Habilidades ensinadas à voz (spec 2026-10-23-friday-taught-skills).
Registro JSON no estado da VM, escrito só pelas rotas do bot (validação em código). A voz vê o catálogo (teto) e pede
a receita com read_skill; run_skill executa os passos do HA e os de volume. Lógica pura, só stdlib (teste:
test_voice_skills.py)."""
import asyncio
import json
import os
import re
import secrets
import unicodedata
from dataclasses import dataclass, field

REGISTRY = os.environ.get("FRIDAY_SKILLS_FILE", "/srv/friday/state/skills/skills.json")
CONFIG = os.environ.get("FRIDAY_SKILLS_CONFIG", "/srv/friday/state/skills/config.json")
CATALOG_MAX = 2500
ORIGINAL_MAX = 300  # do pedido de quem ensinou, na linha do catálogo
DETAIL_MAX = 6000  # do detalhe de cada passo no resultado do run_skill
VOLUME_TOOL = "volume_do_satelite"
FORBIDDEN_STEP_TOOLS = {"perguntar_ao_cerebro", "read_skill", "run_skill", "search_skills", "encerrar_conversa"}
TEACHING = ("demonstration", "direct_rehearsed", "direct")
DEMO_MAX_CALLS = 10
DEMO_MAX_CHARS = 1500
NAME_MAX, DESC_MAX, STEPS_MAX = 60, 200, 20

DESC_READ_SKILL = ("Devolve a receita de uma habilidade ensinada: os passos (ferramenta e argumentos), quem ensinou "
                   "e o pedido original. Os passos descrevem o que a pessoa quis; quem executa é você, com as "
                   "suas ferramentas.")
DESC_RUN_SKILL = ("Executa de uma vez os passos de Home Assistant de uma habilidade ensinada, exatamente como foram "
                  "guardados, e devolve o resultado de cada passo. Passos de ferramentas da própria voz voltam como "
                  "não executados, menos os de volume e o algo novo.")
DESC_SEARCH_SKILLS = ("Procura, por assunto, entre as habilidades ensinadas que não aparecem na lista desta "
                      "conversa. Devolve id, nome e descrição.")
CATALOG_HEADER = ("Habilidades que pessoas da casa ensinaram a você (a receita completa de cada uma vem pela "
                  "ferramenta read_skill; podem não se aplicar a esta conversa):")
NOT_RUN_DETAIL = "ferramenta da própria voz; o run_skill executa as do Home Assistant, as de volume e o algo novo"
NO_VOLUME_DETAIL = "nesta conversa não há volume para ajustar"
UNCONFIRMED_VOLUME_DETAIL = "o volume não foi confirmado"
SKIPPED_DETAIL = "o volume foi pedido nesta conversa; o da habilidade não se aplica desta vez"
SCHEDULED_DETAIL = "é aplicado quando a fala desta resposta terminar"
CUT_NOTE = " [texto cortado]"


# ---------------------------------------------------------------- arquivos
def load(path=None):
    path = path or REGISTRY
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        skills = d.get("skills") if isinstance(d, dict) else None
        if not isinstance(skills, list):
            return []
        return [s for s in skills if isinstance(s, dict) and isinstance(s.get("id"), str)]
    except (OSError, ValueError):
        return []


def save(skills, path=None):
    path = path or REGISTRY
    pasta = os.path.dirname(path)
    if pasta:
        os.makedirs(pasta, mode=0o755, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"skills": skills}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_config(path=None):
    path = path or CONFIG
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return {"notify_new_skill": bool(d.get("notify_new_skill", False))}
    except (OSError, ValueError, AttributeError):
        return {"notify_new_skill": False}


# ---------------------------------------------------------------- inventário e schemas
@dataclass
class Inventory:
    names: set = field(default_factory=set)
    areas: set = field(default_factory=set)
    domains: set = field(default_factory=set)
    area_labels: set = field(default_factory=set)  # grafia original das áreas, para mostrar ao cérebro


def parse_inventory(text):
    inv = Inventory()
    for linha in (text or "").splitlines():
        m = re.match(r"^\s*(?:-\s+)?(names|domain|areas):\s*(.*)$", linha)
        if not m:
            continue
        alvo = {"names": inv.names, "domain": inv.domains, "areas": inv.areas}[m.group(1)]
        for item in m.group(2).split(", "):
            if item.strip():
                alvo.add(item.strip().casefold())
                if m.group(1) == "areas":
                    inv.area_labels.add(item.strip())
    return inv


def tool_schemas(tools):
    return {t.name: {"properties": dict(t.properties or {}), "required": list(t.required or [])} for t in tools}


_TIPOS = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,), "array": (list,),
          "object": (dict,)}


def _tipo_ok(valor, tipo):
    if tipo not in _TIPOS:
        return True
    if tipo in ("integer", "number") and isinstance(valor, bool):
        return False
    if tipo == "integer" and isinstance(valor, float):
        return False
    return isinstance(valor, _TIPOS[tipo])


def _volume_of_a_room(tool, args):
    """A routine sets the volume of the room where it runs."""
    return tool == VOLUME_TOOL and bool(args.get("comodo"))


def validate(candidate, schemas, inv):
    erros = []
    if not isinstance(candidate, dict):
        return ["a habilidade precisa ser um objeto JSON"]
    nome, desc = candidate.get("name"), candidate.get("description")
    if not isinstance(nome, str) or not nome.strip():
        erros.append("name: texto não vazio é obrigatório")
    elif len(nome) > NAME_MAX:
        erros.append(f"name: passa de {NAME_MAX} caracteres")
    if not isinstance(desc, str) or not desc.strip():
        erros.append("description: texto não vazio é obrigatório")
    elif len(desc) > DESC_MAX:
        erros.append(f"description: passa de {DESC_MAX} caracteres")
    if candidate.get("teaching") not in TEACHING:
        erros.append(f"teaching: deve ser um de {', '.join(TEACHING)}")
    tb = candidate.get("taught_by")
    if tb is not None and not isinstance(tb, str):
        erros.append("taught_by: deve ser texto")
    steps = candidate.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= STEPS_MAX:
        erros.append(f"steps: lista de 1 a {STEPS_MAX} passos é obrigatória")
        return erros
    for i, p in enumerate(steps, 1):
        pre = f"passo {i}: "
        if not isinstance(p, dict):
            erros.append(pre + "o passo precisa ser {tool, args}")
            continue
        tool, args = p.get("tool"), p.get("args", {})
        if isinstance(tool, str) and tool in FORBIDDEN_STEP_TOOLS:
            erros.append(pre + f"a ferramenta '{tool}' não pode ser passo de habilidade")
            continue
        if not isinstance(tool, str) or tool not in schemas:
            erros.append(pre + f"ferramenta '{tool}' não existe na voz")
            continue
        if not isinstance(args, dict):
            erros.append(pre + "args precisa ser um objeto")
            continue
        sch = schemas[tool]
        props = sch.get("properties", {})
        for req in sch.get("required", []):
            if req not in args:
                erros.append(pre + f"falta o argumento obrigatório '{req}' de {tool}")
        for k, v in args.items():
            if k not in props:
                erros.append(pre + f"argumento '{k}' não existe em {tool}")
                continue
            tipo = props[k].get("type") if isinstance(props[k], dict) else None
            if tipo and not _tipo_ok(v, tipo):
                erros.append(pre + f"argumento '{k}' de {tool} deveria ser {tipo}")
        if _volume_of_a_room(tool, args):
            erros.append(pre + "o passo de volume não leva cômodo: vale onde a habilidade rodar")
        if "__" in tool:  # ferramentas do MCP do HA: alvo resolvido contra o inventário exposto ao Assist
            n = args.get("name")
            if isinstance(n, str) and n.casefold() not in inv.names:
                erros.append(pre + f"nome '{n}' não existe na casa")
            a = args.get("area")
            if isinstance(a, str) and a.casefold() not in inv.areas:
                erros.append(pre + f"área '{a}' não existe na casa")
            dom = args.get("domain")
            for d in ([dom] if isinstance(dom, str) else dom if isinstance(dom, list) else []):
                if isinstance(d, str) and d.casefold() not in inv.domains:
                    erros.append(pre + f"domínio '{d}' não existe na casa")
    return erros


# ---------------------------------------------------------------- registro
def _novo_id(skills):
    usados = {s.get("id") for s in skills}
    while True:
        i = "k" + secrets.token_hex(3)
        if i not in usados:
            return i


def upsert(skills, candidate, now_iso):
    skills = [dict(s) for s in skills]
    tb = candidate.get("taught_by") or "unknown"
    base = {"name": candidate["name"].strip(), "description": candidate["description"].strip(),
            "steps": [{"tool": p["tool"], "args": p.get("args", {})} for p in candidate["steps"]],
            "ordered": bool(candidate.get("ordered", False)), "taught_by": tb,
            "teaching": candidate["teaching"], "original_request": str(candidate.get("original_request") or ""),
            "taught_at": now_iso}
    for i, s in enumerate(skills):
        if str(s.get("name", "")).casefold() != base["name"].casefold():
            continue
        if s.get("taught_by") == tb:
            nova = dict(base, id=s["id"], use_count=s.get("use_count", 0), last_used=s.get("last_used"))
            skills[i] = nova
            return skills, {"ok": True, "created": False, "skill": nova}
        if candidate.get("replace_id") == s["id"]:
            nova = dict(base, id=s["id"], use_count=0, last_used=None)
            skills[i] = nova
            return skills, {"ok": True, "created": False, "skill": nova}
        return skills, {"ok": False, "conflict": s}
    nova = dict(base, id=_novo_id(skills), use_count=0, last_used=None)
    skills.append(nova)
    return skills, {"ok": True, "created": True, "skill": nova}


def delete(skills, key):
    k = str(key).casefold()
    for i, s in enumerate(skills):
        if str(s.get("id", "")).casefold() == k or str(s.get("name", "")).casefold() == k:
            return skills[:i] + skills[i + 1:], s
    return list(skills), None


def mark_used(skills, skill_id, now_iso):
    out = []
    for s in skills:
        if s.get("id") == skill_id:
            s = dict(s, use_count=s.get("use_count", 0) + 1, last_used=now_iso)
        out.append(s)
    return out


# ---------------------------------------------------------------- o que a voz vê
def _linha(s):
    t = f"- {s['name']} (id {s['id']}): {s['description']}"
    if s.get("taught_by") not in (None, "", "unknown"):
        t += f"; ensinada por {s['taught_by']}"
    request = " ".join(str(s.get("original_request") or "").split())  # uma linha por habilidade
    if request:  # 08/12: a frase que dispara a habilidade só existe aqui
        t += f'; pedido de quem ensinou, ao ensinar: "{request[:ORIGINAL_MAX]}"'
    return t


def catalog(skills, max_chars=CATALOG_MAX):
    if not skills:
        return "", False
    ordem = sorted(skills, key=lambda s: str(s.get("taught_at", "")), reverse=True)
    ordem = sorted(ordem, key=lambda s: s.get("use_count", 0), reverse=True)
    linhas = [_linha(s) for s in ordem]
    todo = "\n".join([CATALOG_HEADER] + linhas)
    if len(todo) <= max_chars:
        return todo, False
    reserva = len(f"\n- Há mais {len(linhas)} habilidades guardadas, que a ferramenta search_skills encontra por assunto.")
    usado, dentro = len(CATALOG_HEADER) + reserva, []
    for l in linhas:
        if usado + 1 + len(l) > max_chars:
            break
        dentro.append(l)
        usado += 1 + len(l)
    resto = len(linhas) - len(dentro)
    extra = f"- Há mais {resto} habilidades guardadas, que a ferramenta search_skills encontra por assunto."
    return "\n".join([CATALOG_HEADER] + dentro + [extra]), True


def _norm(t):
    return "".join(c for c in unicodedata.normalize("NFD", str(t).casefold()) if unicodedata.category(c) != "Mn")


def search(skills, query, limit=5):
    palavras = [p for p in re.findall(r"\w+", _norm(query)) if len(p) >= 3]
    pontuadas = []
    for s in skills:
        texto = _norm(f"{s.get('name', '')} {s.get('description', '')} {s.get('original_request', '')}")
        pts = sum(1 for p in palavras if p in texto)
        if pts > 0:
            pontuadas.append((pts, s))
    pontuadas.sort(key=lambda x: x[0], reverse=True)
    return [{"id": s["id"], "name": s["name"], "description": s["description"]} for _, s in pontuadas[:limit]]


def recipe(skill):
    return {k: skill.get(k) for k in ("id", "name", "description", "steps", "ordered", "taught_by",
                                      "original_request")}


# ---------------------------------------------------------------- execução e demonstração
def call_succeeded(result):
    if isinstance(result, dict):
        if isinstance(result.get("result"), dict):  # 08/11: o MCP do HA embrulha a resposta do script em "result"
            return call_succeeded(result["result"])
        return not (result.get("ok") is False or "erro" in result or "error" in result)
    if isinstance(result, str):
        if result.startswith(("Error calling mcp tool", "Sorry, could not call the mcp tool")):
            return False
        try:
            d = json.loads(result)
        except ValueError:
            return True
        if isinstance(d, dict):
            if isinstance(d.get("result"), dict):  # 08/11: script pelo MCP ({"result": {"ok": false, ...}})
                return call_succeeded(d["result"])
            if d.get("response_type") == "error":
                return False
            data = d.get("data")
            if isinstance(data, dict) and data.get("failed") and not data.get("success"):
                return False
    return True


def record_call(calls, seen, call_id, tool, args, result, error=None):
    """Anota uma chamada de ferramenta da conversa (fonte de demonstration_block). 08/11: o mesmo resultado
    passou duas vezes pelo observer; cada tool_call_id entra uma vez só."""
    if call_id is not None:
        if call_id in seen:
            return
        seen.add(call_id)
    calls.append({"tool": tool, "args": args if isinstance(args, dict) else {},
                  "ok": call_succeeded(result) and not error})


def demonstration_block(calls):
    boas = [c for c in calls if c.get("ok") and c.get("tool") not in FORBIDDEN_STEP_TOOLS
            and not _volume_of_a_room(c.get("tool"), c.get("args", {}))][-DEMO_MAX_CALLS:]

    def montar(lista):
        return ("\n\n[chamadas de ferramenta que deram certo nesta conversa, em ordem: "
                + "; ".join(f"{c['tool']} {json.dumps(c.get('args', {}), ensure_ascii=False)}" for c in lista) + "]")
    while boas and len(montar(boas)) > DEMO_MAX_CHARS:
        boas = boas[1:]
    return montar(boas) if boas else ""


def requested_volume(args):
    """O volume pedido para esta execução nos argumentos do run_skill: {"numero": n}, {"percentual": p} ou None. As
    duas escalas não são proporcionais, então nenhuma vira a outra; as duas juntas a validação do volume recusa."""
    asked = {k: args[f"volume_{k}"] for k in ("numero", "percentual") if args.get(f"volume_{k}") is not None}
    return asked or None


def run_plan(skill, mcp_names, volume=None, volume_already_set=False, can_set_volume=True):
    """Uma entrada por passo: se o bot age nele (`run`) e quando (`when`: "now", "after_reply" ou "skip"). `volume` é o
    pedido para esta execução: vai primeiro e substitui os de volume da habilidade; a receita guardada não muda."""
    steps = skill.get("steps", [])
    # only a step that runs here holds a volume: the others the model calls after this result. With none that runs, any
    # other step does: the volume that follows it still closes the routine
    others = [i for i, p in enumerate(steps) if p["tool"] != VOLUME_TOOL]
    others = [i for i in others if steps[i]["tool"] in mcp_names] or others
    last_other = others[-1] if others else None
    planned = []
    for i, p in enumerate(steps):
        run, when = p["tool"] in mcp_names, "now"
        if p["tool"] == VOLUME_TOOL:
            run = can_set_volume
            if volume is not None or volume_already_set:
                run, when = False, "skip"
            elif can_set_volume and last_other is not None and i > last_other:
                when = "after_reply"  # 08/12: um volume de fechamento não pode vir antes da fala
        planned.append({"tool": p["tool"], "args": p.get("args", {}), "run": run, "when": when})
    if volume is not None:
        planned.insert(0, {"tool": VOLUME_TOOL, "args": dict(volume), "run": can_set_volume, "when": "now"})
    return planned


async def execute_plan(planned, ordered, call_mcp, set_volume, defer_volume, asked=False, person_set=lambda: False):
    """Executa os passos `now` e depois agenda os `after_reply`; devolve {índice: (ok, texto)}.
    `call_mcp(step)` e `set_volume(args)` são aguardados e `defer_volume(args)` não; cada um devolve (ok, texto).
    Um volume que a pessoa pede enquanto a habilidade roda vale mais: sem volume pedido para esta execução (`asked`),
    os passos de volume ainda não aplicados viram `skip` em `planned`."""
    outcomes = {}

    def overridden(p):
        if p["tool"] == VOLUME_TOOL and not asked and person_set():
            p.update(run=False, when="skip")
            return True
        return False

    async def one(i, p):
        if p["tool"] != VOLUME_TOOL:
            outcomes[i] = await call_mcp(p)
        elif not overridden(p):
            outcomes[i] = await set_volume(p["args"])

    now = [(i, p) for i, p in enumerate(planned) if p["run"] and p["when"] == "now"]
    if ordered:
        for i, p in now:
            await one(i, p)
    else:
        await asyncio.gather(*[one(i, p) for i, p in now])
    for i, p in enumerate(planned):
        if p["run"] and p["when"] == "after_reply" and not overridden(p):
            outcomes[i] = defer_volume(p["args"])
    return outcomes


def _detail(text):
    text = str(text)
    return text if len(text) <= DETAIL_MAX else text[:DETAIL_MAX] + CUT_NOTE


def run_results(planned, outcomes, name="", description=""):
    passos = []
    for i, p in enumerate(planned):
        if p["when"] == "skip":
            status, detail = "skipped", SKIPPED_DETAIL
        elif not p["run"]:
            status, detail = "not_run", NO_VOLUME_DETAIL if p["tool"] == VOLUME_TOOL else NOT_RUN_DETAIL
        elif p["when"] == "after_reply" and outcomes.get(i, (True, ""))[0]:
            status, detail = "scheduled", SCHEDULED_DETAIL
        else:
            ok, texto = outcomes.get(i, (False, "sem resultado"))
            status, detail = ("ok" if ok else "failed"), _detail(texto)
        passos.append({"tool": p["tool"], "args": p["args"], "status": status, "detail": detail})
    return {"skill": name, "description": description, "steps": passos}


def closing_command(args, now):
    """The satellite command of a closing volume. `since` = when the routine started: the satellite skips the volume
    when a person changed it on the device or in the app after that."""
    args = dict(args)
    since = args.pop("since")
    return dict(args, acao="volume", unless_hand_changed_s=round(now - since, 1))


class DeferredVolume:
    """Passos de volume que esperam o fim da fala dela. Saem uma vez só, quando depois do último `add` ela começou a
    falar (ou já falava nele), o modelo marcou a resposta como completa e a voz dela está parada (os dois últimos em qualquer ordem). Uma
    pausa numa resposta longa não tem a marca, e uma marca de antes de ela começar a falar não conta."""

    def __init__(self):
        self._speaking = False
        self.clear()

    def add(self, args):
        self._pending.append(dict(args))
        self._started, self._complete = self._speaking, False  # speech that already runs gets no second start

    def clear(self):
        self._pending, self._started, self._complete = [], False, False

    def voice_started(self):
        self._speaking = True
        self._started = bool(self._pending)

    def voice_stopped(self):
        self._speaking = False
        return self._take()

    def cut(self):
        """Her speech was cut: what waited for its end is due now. Before she speaks there is nothing to cut."""
        if not self._started:
            return []
        pending = self._pending
        self.clear()
        return pending

    def reply_complete(self):
        self._complete = self._started
        return self._take()

    def _take(self):
        if not (self._pending and self._started and self._complete) or self._speaking:
            return []
        pending = self._pending
        self.clear()
        return pending

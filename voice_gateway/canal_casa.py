"""Canal da casa (spec 2026-10-12 §3): o cérebro entrega mensagens pelo satélite (POST /deliver) e o satélite
avisa o dono de timer não atendido (POST /satellite_alert → Telegram). Lógica pura com IO injetado: roda sem o
Pipecat e sem rede (test_canal_casa.py). Quem liga isto ao servidor do bot é o bot.py."""
import asyncio, concurrent.futures, hmac, json, logging, math, os, re, secrets, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import reminders
import satelite_modo as sm
from arbitration import load_offsets

MAX_TEXTO = 1000
ESPERA_CONEXAO_S = 90.0  # campainha → a Pi abrir a conversa (inclui a fila da Pi)
ESPERA_FIM_S = 300.0  # conversa de entrega aberta → fechada
_SID = re.compile(r"^sat-[0-9a-f]{6}$")
_BRT = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019; não depende do tzdata da imagem


class Entrega:
    def __init__(self, eid, destino, texto, tipo):
        self.id, self.destino, self.texto, self.tipo = eid, destino, texto, tipo
        self.conexao = asyncio.Event()
        self.atendida_ = False
        self.falada_ = False
        self.fim = asyncio.get_running_loop().create_future()


def resultado_da_entrega(e: Entrega) -> str:
    """`entregue`: alguém respondeu depois da fala. 18/12: um lembrete falado fecha a conversa logo depois da fala (como
    o toque de um timer) e ninguém tem como responder; o resultado é `falado`, que o cérebro também copia no Telegram
    (dono, 18/12: recebe fora de casa ou de fones). Aviso e aprendizagem seguem `entregue`/`nao_entregue`."""
    if e.atendida_:
        return "entregue"
    return "falado" if e.tipo == "lembrete" and e.falada_ else "nao_entregue"


class Entregas:
    """Entregas em andamento, no processo do bot: /deliver cria; a conversa aberta pela Pi as encontra pelo id."""

    def __init__(self):
        self._d = {}

    def criar(self, destino, texto, tipo) -> Entrega:
        e = Entrega(secrets.token_hex(6), destino, texto, tipo)
        self._d[e.id] = e
        return e

    def ativas(self) -> list:
        return list(self._d)

    def conectou(self, eid):
        e = self._d.get(eid)
        if e:
            e.conexao.set()
        return e

    def atendida(self, eid):
        e = self._d.get(eid)
        if e:
            e.atendida_ = True

    def falou(self, eid):
        e = self._d.get(eid)
        if e:
            e.falada_ = True

    def terminou(self, eid):
        e = self._d.get(eid)
        if e and not e.fim.done():
            e.fim.set_result(resultado_da_entrega(e))

    def remover(self, eid):
        self._d.pop(eid, None)


def validar_pedido(corpo):
    if not isinstance(corpo, dict):
        raise ValueError("corpo precisa ser um objeto")
    destino, texto, tipo = corpo.get("destino"), corpo.get("texto"), corpo.get("tipo", "aviso")
    if destino != "jose" and not (isinstance(destino, str) and destino.startswith("satelite:")
                                  and _SID.match(destino.split(":", 1)[1])):
        raise ValueError("destino é 'jose' ou 'satelite:<id>'")
    texto = texto.strip() if isinstance(texto, str) else ""
    if not 1 <= len(texto) <= MAX_TEXTO:
        raise ValueError(f"texto de 1 a {MAX_TEXTO} caracteres")
    if tipo not in sm.MOTIVO_DA_ENTREGA:  # D25: cada tipo tem a sua abertura, com a fonte verdadeira
        raise ValueError("tipo é " + ", ".join(repr(t) for t in sm.MOTIVO_DA_ENTREGA))
    return destino, texto, tipo


def pedido_do_lembrete(evento):
    """Aviso de conclusão do agendador do OpenClaw (POST /reminder, `delivery.completionDestination`) → pedido de
    entrega no satélite. O resultado final do agendamento vem em `summary`; o Telegram já recebeu o mesmo texto pelo
    `announce` do OpenClaw. None = nada a tocar (run com erro, sem texto ou silenciosa)."""
    if not isinstance(evento, dict) or evento.get("action") != "finished" or evento.get("status") != "ok":
        return None
    texto = evento.get("summary")
    texto = texto.strip() if isinstance(texto, str) else ""
    if not texto or texto == "NO_REPLY":
        return None
    return {"destino": "jose", "tipo": "lembrete", "texto": texto[:MAX_TEXTO]}


def failed_reminder(event) -> dict | None:
    """30/12: a run of a reminder that failed, was skipped, or ended with no text. The scheduler does not run it again
    (a yearly one waits a year), so the house says what the person asked and the owner gets the same on Telegram.
    None = the run is not a failure (`pedido_do_lembrete` has the good ones, and NO_REPLY is silence on purpose)."""
    if not isinstance(event, dict) or event.get("action") != "finished" or not isinstance(event.get("job"), dict):
        return None
    if event.get("status") == "ok" and (str(event.get("summary") or "").strip()
                                        or event.get("deliverySuppressionReason") == "silent"):
        return None
    job = event["job"]
    text = reminders.text_of(job).strip()
    if not text:
        return None
    if reminders.business_day(job):
        note = "Não foi possível conferir se hoje é o dia útil certo deste lembrete."
    elif reminders.has_work(job):
        note = "A parte que dependia de pesquisa não foi feita."
    else:
        note = "Este lembrete teve uma falha."
    return {"destino": "jose", "tipo": "lembrete", "texto": f"{text[:MAX_TEXTO - len(note) - 2]}\n{note}"}


class RecentFailures:
    """The scheduler tries a one-time job again for more than an hour, and each try calls the webhook: tell one time."""

    def __init__(self, window_s: float = 3 * 3600, now=time.time):
        self._window_s, self._now, self._seen = window_s, now, {}

    def first(self, event: dict) -> bool:
        """A repeating job is not tried again: each of its failures is another reminder."""
        if (event["job"].get("schedule") or {}).get("kind") != "at":
            return True
        now, job_id = self._now(), event.get("jobId")
        self._seen = {k: t for k, t in self._seen.items() if now - t < self._window_s}
        if job_id in self._seen:
            return False
        self._seen[job_id] = now
        return True


def ler_satelites(caminho) -> dict:
    """/share/friday/satellites.json (600): {id: {"comodo", "senha", "ip"}} — a senha é a da porta 8700."""
    try:
        with open(caminho) as f:
            dados = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(dados, dict):
        return {}
    return {k: v for k, v in dados.items() if _SID.match(str(k)) and isinstance(v, dict)
            and isinstance(v.get("senha"), str) and len(v["senha"]) >= 32 and isinstance(v.get("ip"), str)}


def ler_satelites_com_cache(principal: str, cache: str) -> dict:
    """Cadastro no compartilhamento do HAOS, com cópia local: se o HAOS estiver fora, o aviso de timer da Pi
    continua aceito (spec 2026-10-18 §4.9). Um cadastro vazio nunca apaga o cache."""
    dados = ler_satelites(principal)
    if dados:
        try:
            tmp = f"{cache}.tmp.{os.getpid()}"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(dados, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, cache)
        except OSError:
            pass
        return dados
    return ler_satelites(cache)


async def read_satellites_without_blocking(primary: str, cache: str, timeout_s: float = 2.0,
                                           read=ler_satelites_com_cache) -> dict:
    """ler_satelites_com_cache numa thread, com prazo. Com o Samba fora, o open() do cadastro em /share ficava preso
    até o timeout do CIFS (~25 s) DENTRO do laço de eventos, congelando todas as sessões de voz a cada aviso
    (revisão final de 19/10). Estourou o prazo: vale o cache local; a thread presa termina sozinha depois."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(read, primary, cache), timeout_s)
    except asyncio.TimeoutError:
        return ler_satelites(cache)


REGISTRY_REFRESH_S = 45.0


class SatelliteRegistryCache:
    """In-memory copy of the satellite registry for the hot routes (/satellite_presence every 4 s per satellite,
    /wake_claim inside a 0.3 s budget). `current()` never awaits: it returns the copy and, when the copy is older
    than `refresh_s`, starts ONE background refresh (ler_satelites_com_cache on a dedicated thread). With Samba down
    the refresh parks that one thread ~25 s instead of one default-executor thread per request (final review
    16/11). A failed or empty refresh keeps the old copy. The first call seeds from the local cache file."""

    def __init__(self, primary: str, cache: str, read=ler_satelites_com_cache, seed=ler_satelites,
                 clock=time.monotonic, refresh_s: float = REGISTRY_REFRESH_S):
        self._primary, self._cache, self._read, self._seed = primary, cache, read, seed
        self._clock, self._refresh_s = clock, refresh_s
        self._sats: dict | None = None
        self._last: float | None = None
        self._task: asyncio.Task | None = None
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="sat-registry")

    def current(self) -> dict:
        if self._sats is None:
            try:
                self._sats = self._seed(self._cache) or {}
            except Exception:
                self._sats = {}
        now = self._clock()
        if (self._last is None or now - self._last >= self._refresh_s) and (self._task is None or self._task.done()):
            self._last = now
            self._task = asyncio.get_running_loop().create_task(self._refresh())
        return self._sats

    async def _refresh(self) -> None:
        try:
            dados = await asyncio.get_running_loop().run_in_executor(self._executor, self._read, self._primary,
                                                                     self._cache)
        except Exception as e:
            logging.warning(f"satellite registry: refresh failed, keeping the old copy: {e!r}")
            return
        if dados:
            self._sats = dados

    async def wait_idle(self) -> None:
        """Tests: wait for the refresh in flight, if any."""
        if self._task is not None:
            await self._task


def _bearer(cabecalho):
    return cabecalho[len("Bearer "):] if isinstance(cabecalho, str) and cabecalho.startswith("Bearer ") else None


def token_confere(esperado: str, cabecalho) -> bool:
    dado = _bearer(cabecalho)
    return bool(esperado) and dado is not None and hmac.compare_digest(dado, esperado)


def autenticar_satelite(satelites: dict, cabecalho):
    dado = _bearer(cabecalho)
    if dado is None:
        return None
    for sid, s in satelites.items():
        if hmac.compare_digest(dado, s["senha"]):
            return sid
    return None


# --- Arbitragem entre satélites (spec 2026-11-16-satellite-arbitration §5.2) ---
ARBITRATION_DIR_DEFAULT = "/srv/friday/state/arbitration"
ARBITRATION_OFFSETS_DEFAULT = "/srv/friday/state/arbitration/offsets.json"
OFFSETS_REFRESH_S = 60.0
_SAO_PAULO = ZoneInfo("America/Sao_Paulo")


def arbitration_dir() -> str:
    return os.environ.get("FRIDAY_ARBITRATION_DIR", ARBITRATION_DIR_DEFAULT)


def arbitration_offsets_path() -> str:
    return os.environ.get("FRIDAY_ARBITRATION_OFFSETS", ARBITRATION_OFFSETS_DEFAULT)


def write_arbitration_record(record: dict, directory: str | None = None, now: float | None = None) -> None:
    """Append one NDJSON line to `<dir>/YYYY-MM-DD.ndjson` (day in America/Sao_Paulo). Never raises: the log must
    not break a request."""
    try:
        directory = directory or arbitration_dir()
        os.makedirs(directory, mode=0o700, exist_ok=True)
        day = datetime.fromtimestamp(time.time() if now is None else now, _SAO_PAULO).strftime("%Y-%m-%d")
        fd = os.open(os.path.join(directory, f"{day}.ndjson"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as e:
        logging.warning(f"arbitration: could not write the log: {e!r}")


class OffsetsReloader:
    """Keeps `arbiter.offsets` in sync with the offsets file, re-reading it at most every `OFFSETS_REFRESH_S`."""

    def __init__(self, path: str | None = None, clock=time.monotonic, interval_s: float = OFFSETS_REFRESH_S):
        self._path, self._clock, self._interval = path, clock, interval_s
        self._last: float | None = None

    def apply(self, arbiter) -> None:
        now = self._clock()
        if self._last is not None and now - self._last < self._interval:
            return
        self._last = now
        arbiter.offsets = load_offsets(self._path or arbitration_offsets_path())


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


async def handle_presence(arbiter, sats: dict, authorization) -> tuple[int, dict]:
    sid = autenticar_satelite(sats, authorization)
    if not sid:
        return 401, {"error": "unauthorized"}
    return 200, {"others_online": arbiter.presence(sid)}


async def handle_wake_claim(arbiter, sats: dict, authorization, body) -> tuple[int, dict]:
    sid = autenticar_satelite(sats, authorization)
    if not sid:
        return 401, {"error": "unauthorized"}
    if not isinstance(body, dict):
        return 400, {"error": "body must be a JSON object"}
    if not (isinstance(body.get("claim_id"), str) and body["claim_id"]):
        return 400, {"error": "claim_id must be a non-empty string"}
    for key in ("score", "voice_dbfs"):
        if not _is_number(body.get(key)):
            return 400, {"error": f"{key} must be a number"}
    return 200, await arbiter.claim(sid, body)  # the authenticated sid wins; a satellite_id in the body is ignored


async def _tocar(deps, sid, eid, tipo):
    """Campainha no IP do cabo; se ele não responder, no IP do Wi-Fi informado no status (spec D9). O tipo da entrega
    vai junto (2026-12-18): o satélite fecha o microfone ao fim de um lembrete."""
    sat = deps.satelites[sid]
    for ip in (sat["ip"], await deps.ip_wifi(sid)):
        if not ip:
            continue
        try:
            return await deps.campainha(ip, sat["senha"], eid, tipo)
        except Exception:
            continue
    return None


async def entregar(corpo, deps, asked_on: str | None = None) -> dict:
    """`asked_on` (22/12): satélite onde o lembrete foi pedido; é ele que toca. Sem ele, ou com um id fora do cadastro,
    o destino "jose" vai para o primeiro satélite do cadastro, como antes."""
    t0 = time.time()
    linha = {"pedido_em": round(t0, 1)}
    try:
        destino, texto, tipo = validar_pedido(corpo)
    except ValueError as e:
        return {"resultado": "erro", "erro": str(e)}
    linha.update(destino=destino, tipo=tipo)
    if asked_on:
        linha["pedido_no"] = asked_on
    if destino == "jose":
        try:
            presenca = await deps.presenca()
        except Exception:
            presenca = None  # HA fora do ar: tenta o satélite; o Telegram cobre a falha (spec §3)
        if presenca not in (None, "home", "unknown", "unavailable"):  # desconhecida: tenta o satélite
            return _fim(deps, linha, {"resultado": "fora_de_casa"})
        sid = asked_on if asked_on in deps.satelites else min(deps.satelites, default=None)
    else:
        sid = destino.split(":", 1)[1]
    if sid not in deps.satelites:
        return _fim(deps, linha, {"resultado": "sem_satelite"})
    e = deps.entregas.criar(destino, texto, tipo)
    linha["id"] = e.id
    try:
        resposta = await _tocar(deps, sid, e.id, tipo)
        linha["campainha_em"], linha["campainha"] = round(time.time(), 1), resposta
        if resposta is None:
            return _fim(deps, linha, {"resultado": "sem_satelite"})
        if resposta == "calado":
            return _fim(deps, linha, {"resultado": "calado", "satelite": sid})
        if resposta not in ("vou_abrir", "na_fila"):
            return _fim(deps, linha, {"resultado": "erro", "erro": f"resposta da Pi: {resposta}"})
        try:
            await asyncio.wait_for(e.conexao.wait(), deps.espera_conexao_s)
        except asyncio.TimeoutError:
            return _fim(deps, linha, {"resultado": "nao_entregue", "satelite": sid})
        linha["conectou_em"] = round(time.time(), 1)
        try:
            resultado = await asyncio.wait_for(asyncio.shield(e.fim), deps.espera_fim_s)
        except asyncio.TimeoutError:
            resultado = resultado_da_entrega(e)
        return _fim(deps, linha, {"resultado": resultado, "satelite": sid})
    finally:
        deps.entregas.remover(e.id)


def _fim(deps, linha, resultado):
    linha.update(resultado, fim_em=round(time.time(), 1))
    deps.registrar(linha)
    return resultado


def e_aviso_de_cadastro(corpo) -> bool:
    return isinstance(corpo, dict) and corpo.get("tipo") == "cadastro_voz"


def _texto_cadastro_voz(corpo, sat: dict) -> str:
    """Spec 2026-10-15 D18 (Telegram e entrega falada). 23/11: um resultado por palavra, e sem dizer "satélite": a voz
    lê este texto em voz alta e a pessoa percebe uma só assistente."""
    nome = corpo.get("nome")
    if not isinstance(nome, str) or not 1 <= len(nome.strip()) <= 20:
        raise ValueError("nome inválido")
    nome = nome.strip()
    if not isinstance(corpo.get("aprovado"), bool):
        raise ValueError("aprovado inválido")
    # sem preposição: o artigo do cômodo não se sabe ("no sala")
    onde = f"({sat.get('comodo')})" if sat.get("comodo") else "em casa"
    num = lambda n, k: n.get(k) if isinstance(n.get(k), str) and len(n.get(k)) <= 12 else None

    def detalhe(n):
        n = n if isinstance(n, dict) else {}
        partes = [f"tentativas reconhecidas: {num(n, 'nova')}" if num(n, "nova") else None,
                  f"disparos falsos barrados: {num(n, 'falsas_barradas')}" if num(n, "falsas_barradas") else None]
        extra = "; ".join(p for p in partes if p)
        return f" ({extra})" if extra else ""

    def motivo_de(m):
        return m[:200] if isinstance(m, str) and m else "motivo não informado"

    itens = corpo.get("palavras")
    if itens is None:  # corpo de antes de 23/11: uma palavra só
        if corpo["aprovado"]:
            return f"Aprendizagem de voz {onde}: a voz de {nome} foi aprendida" + detalhe(corpo.get("numeros")) + "."
        return (f"Aprendizagem de voz {onde}: a voz de {nome} não foi aprendida ({motivo_de(corpo.get('motivo'))}). "
                "Tudo continua como antes.")
    if not isinstance(itens, list) or not 1 <= len(itens) <= 6 or not all(
            isinstance(i, dict) and isinstance(i.get("palavra"), str) and 1 <= len(i["palavra"]) <= 20
            and isinstance(i.get("aprovado"), bool) for i in itens):
        raise ValueError("palavras inválidas")
    ok = [i for i in itens if i["aprovado"]]
    no = [i for i in itens if not i["aprovado"]]
    if not no:
        return (f"Aprendizagem de voz {onde}: a voz de {nome} foi aprendida para "
                + " e ".join(f"{i['palavra']}{detalhe(i.get('numeros'))}" for i in ok) + "." + _quem_falta(ok))
    falhas = "; ".join(f"{i['palavra']} ({motivo_de(i.get('motivo'))})" for i in no)
    if not ok:
        return f"Aprendizagem de voz {onde}: a voz de {nome} não foi aprendida: {falhas}. Tudo continua como antes."
    return (f"Aprendizagem de voz {onde}: a voz de {nome} foi aprendida para "
            + " e ".join(f"{i['palavra']}{detalhe(i.get('numeros'))}" for i in ok)
            + f"; não para {falhas}. O que já funcionava continua como antes." + _quem_falta(ok))


def _e(nomes) -> str:
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]


def _quem_falta(aprovadas) -> str:
    """Quem usa uma palavra aprovada sem ter ensinado a voz nela pode deixar de ser ouvido: o resultado diz quem. Na
    primeira vez da palavra, sem nomes a citar, avisa de quem nunca ensinou voz nenhuma."""
    por_nomes, sem_nomes = {}, []
    for i in aprovadas:
        sem = i.get("sem") if isinstance(i.get("sem"), list) else []
        nomes = tuple(n for n in sem[:6] if isinstance(n, str) and 1 <= len(n) <= 20)
        if nomes:
            por_nomes.setdefault(nomes, []).append(i["palavra"])
        elif i.get("primeira") is True:
            sem_nomes.append(i["palavra"])
    frases = [f" Atenção: com {_e(p)} posso deixar de ouvir {_e(n)}; falta eu aprender a voz com "
              + ("essa palavra." if len(p) == 1 else "essas palavras.")
              for n, p in por_nomes.items()]
    if sem_nomes:
        frases.append(f" Quem mais usa {_e(sem_nomes)} precisa me pedir para aprender a voz também.")
    return "".join(frases)


def texto_aviso(corpo, sat: dict) -> str:
    if e_aviso_de_cadastro(corpo):
        return _texto_cadastro_voz(corpo, sat)
    if not isinstance(corpo, dict) or corpo.get("tipo") != "timer_nao_atendido":
        raise ValueError("tipo de aviso desconhecido")
    d = corpo.get("duracao_s")
    if isinstance(d, bool) or not isinstance(d, int) or d < 1:
        raise ValueError("duracao_s inválida")
    t = sm.timer_vencido({"timer": {"nome": corpo.get("nome"), "duracao_s": d}})
    qual = f"O timer «{t['nome']}»" if t["nome"] else "Um timer sem nome"
    venceu = corpo.get("venceu_em")
    quando = ""
    if isinstance(venceu, (int, float)) and not isinstance(venceu, bool):
        quando = f" (venceu às {datetime.fromtimestamp(venceu, _BRT):%H:%M})"
    onde = f"no satélite do {sat.get('comodo')}" if sat.get("comodo") else "no satélite"
    return f"{qual} de {sm.duracao_falada(d)} {onde} tocou por 5 minutos e ninguém parou{quando}."


async def play_for_satellite(sid: str, query, deps) -> dict:
    """R11 (spec 2026-10-21): a Pi pede a música do alarme. Toca no player do cadastro do satélite (`player`), pelo
    script music_play do HA. Nunca levanta: qualquer falha = ok False (o alarme da Pi segue como um timer normal)."""
    if not isinstance(query, str) or "\n" in query or "\r" in query or not 1 <= len(query.strip()) <= 80:
        return {"ok": False, "erro": "query inválida"}
    player = ((deps.satelites or {}).get(sid) or {}).get("player")
    if not player:
        return {"ok": False, "erro": "satélite sem player no cadastro"}
    try:
        r = await deps.play_music(player, query.strip())
    except Exception as e:
        return {"ok": False, "erro": type(e).__name__}
    if not isinstance(r, dict) or not r.get("ok"):
        return {"ok": False}
    return {"ok": True, "title": r.get("title")}


async def handle_owner_alert(expected_token, header, body, send):
    """POST /owner_alert {text}: the VM's server agent tells the owner something on Telegram (voice notices). Same
    sender as /satellite_alert (`send` = mandar_telegram). The caller is the server agent, not a satellite, so the
    check is the agent's own token (the one of /announce), not a satellite password. Returns (status, body)."""
    if not token_confere(expected_token, header):
        return 401, {"erro": "não autorizado"}
    texto = body.get("text") if isinstance(body, dict) else None
    texto = texto.strip() if isinstance(texto, str) else ""
    if not 1 <= len(texto) <= MAX_TEXTO:
        return 400, {"erro": f"text de 1 a {MAX_TEXTO} caracteres"}
    via = await send(texto)
    return (502 if via == "falhou" else 200), {"enviado": via}


async def mandar_telegram(texto, direto, via_cerebro) -> str:
    """D14: envio direto pelo OpenClaw (sem turno do cérebro); se falhar, um turno do cérebro manda."""
    try:
        await direto(texto)
        return "telegram"
    except Exception:
        pass
    try:
        await via_cerebro(texto)
        return "cerebro"
    except Exception:
        return "falhou"

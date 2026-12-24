"""Comandos que a Friday manda ao satélite dentro da conversa (spec 2026-10-12 §4). Lógica pura: devolve a
resposta (que volta ao bot com o mesmo id) e os efeitos que o programa executa (ex.: tocar o bip de volume)."""
import os, re, time
import escala
import volume as v
import cadastro
import palavras as pw
import ring

_CHAVE_FRASE = re.compile(r"^[a-z0-9_]{1,40}$")
_ID_AREA = re.compile(r"^[a-z0-9_]{1,64}$")


def _timer_publico(x, agora):
    return {"id": x["id"], "nome": x["nome"], "duracao_s": x["duracao_s"], "falta_s": max(0, round(x["termino"] - agora))}


def _volume(cmd, ctl):
    dados = {k: cmd[k] for k in ("numero", "percentual", "ajuste") if cmd.get(k) is not None}
    if len(dados) != 1:
        raise ValueError("informe só um: numero, percentual ou ajuste")
    recente = cmd.get("unless_hand_changed_s")  # the closing volume of a routine
    if recente is not None and ctl.mudado_a_mao_em is not None and time.monotonic() - ctl.mudado_a_mao_em <= recente:
        return dict(v.descrever(ctl.normal), skipped=True)
    if "numero" in dados:
        k = ctl.definir(escala.grade(v.posicao_de_numero(dados["numero"])))
    elif "percentual" in dados:
        p = dados["percentual"]
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 100:
            raise ValueError("percentual de 0 a 100")
        k = ctl.definir(int(round(p)))
    elif dados["ajuste"] in ("mais", "menos"):
        k = ctl.passo(+1 if dados["ajuste"] == "mais" else -1)
    else:
        raise ValueError("ajuste é 'mais' ou 'menos'")
    return v.descrever(k)


def _frases(cmd, sons_dir):
    chaves = cmd.get("keys")
    if not isinstance(chaves, list) or not chaves or len(chaves) > 40 \
            or not all(isinstance(k, str) and _CHAVE_FRASE.match(k) for k in chaves):
        raise ValueError("keys é uma lista de chaves de frase")
    caminhos = []
    for k in chaves:
        c = os.path.join(sons_dir or "", "onboarding", k + ".wav")
        if sons_dir and os.path.isfile(c):
            caminhos.append(c)
        else:
            print(f'{{"frase_ausente": "{k}"}}', flush=True)  # pula e registra
    return caminhos


def executar(cmd: dict, ctl, timers, agora: float, vozes=None, sons_dir=None, estado_maestro=None):
    acao, efeitos = cmd.get("acao"), []
    try:
        if acao == "volume":
            r = _volume(cmd, ctl)
            if not r.get("skipped"):
                efeitos.append("bip_volume")
        elif acao == "timer_criar":
            x = timers.criar(cmd.get("duracao_s"), cmd.get("nome"), agora, music=cmd.get("music"))
            r = {"timer": _timer_publico(x, agora), "ativos": len(timers.consultar(agora))}
        elif acao == "timer_consultar":
            r = {"timers": [_timer_publico(x, agora) for x in timers.consultar(agora, cmd.get("nome"), cmd.get("timer_id"))]}
        elif acao == "timer_cancelar":
            try:
                feitos = timers.cancelar(nome=cmd.get("nome"), todos=bool(cmd.get("todos")), id=cmd.get("timer_id"))
            except ValueError as e:
                if not (cmd.get("todos") or cmd.get("timer_id")):
                    # ambíguo (sem alvo, ou nome repetido): devolve os candidatos, para ela decidir pelo id ou perguntar
                    # com opções reais
                    return {"id": cmd.get("id"), "ok": False, "erro": str(e),
                            "timers": [_timer_publico(x, agora) for x in timers.consultar(agora, cmd.get("nome") or None)]}, []
                raise
            if cmd.get("timer_id") and not feitos and not cmd.get("todos"):
                raise ValueError("nenhum timer ativo com esse id")
            if cmd.get("nome") and not feitos and not (cmd.get("todos") or cmd.get("timer_id")):
                # revisão final 15/10: nome sem par voltava ok com a lista vazia e ela dizia que cancelou; os ativos vão
                # junto para ela ver o nome real ("o arroz") ou o id
                return {"id": cmd.get("id"), "ok": False, "erro": "nenhum timer ativo com esse nome",
                        "timers": [_timer_publico(x, agora) for x in timers.consultar(agora)]}, []
            r = {"cancelados": [_timer_publico(x, agora) for x in feitos]}
        elif acao == "vozes_consultar":  # spec 2026-10-15 §4.4
            r = {"vozes": [{"nome": x["nome"], "desde": x["desde"],
                            "palavras": [pw.nome_falado(w) for w in vozes.palavras_de(x["id"])]}
                           for x in (vozes.listar() if vozes else [])]}
        elif acao == "cadastro_voz":
            if vozes is None:
                raise ValueError("o programa de aprendizagem de voz não está disponível")
            if vozes.ocupado:
                raise ValueError("já há uma gravação ou um treino de voz em andamento")
            nome, ident = cadastro.nome_valido(cmd.get("nome"))
            r = {"nome": nome, "id_pessoa": ident, "gravacao_s": cadastro.GRAVACAO_PREVISTA_S}
            efeitos.append("cadastro")
        elif acao == "play_phrases":  # spec 2026-11-05: frases pré-gravadas do primeiro boot
            caminhos = _frases(cmd, sons_dir)
            r = {"played": len(caminhos)}
            efeitos.append(("tocar_frases", caminhos))
        elif acao == "ring":
            previa = bool(cmd.get("preview"))  # v0.3.7: a prévia mostra um estado por vez; state None encerra
            if cmd.get("state") not in ring.ESTADOS and not (previa and cmd.get("state") is None):
                raise ValueError(f"state é um de {list(ring.ESTADOS)}")
            r = {}
            if cmd.get("state") == "error" and not previa:  # agente antigo: o erro momentâneo, não uma prévia
                efeitos.append(("anel_flash", None))
            else:
                # M7: de fora só vêm setup/updating/off; outro estado sem `preview` é a prévia de um agente antigo,
                # e como prévia a próxima luz da conversa a desfaz (na camada externa ficaria presa)
                previa = previa or cmd.get("state") not in ring.ESTADOS_DE_FORA
                efeitos.append(("anel_previa" if previa else "anel", cmd.get("state")))
        elif acao == "ring_countdown":  # 06/11: confirmação do reset de fábrica; seconds 0 cancela
            seg, atraso = cmd.get("seconds", 0), cmd.get("delay_s", 0)
            for v in (seg, atraso):
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 60:
                    raise ValueError("seconds e delay_s entre 0 e 60")
            r = {}
            efeitos.append(("contagem", (atraso, seg)))
        elif acao == "update_pending":  # spec OTA §6 passo 12: fundo do anel enquanto há update não instalado
            ligado = cmd.get("ligado")
            if not isinstance(ligado, bool):
                raise ValueError("parametro_invalido")
            r = {"ligado": ligado}
            efeitos.append(("update_pendente", ligado))
        elif acao == "server_down":  # o ServerWatch do agente: a Friday não responde; a luz persiste até on=False
            ligado = cmd.get("on")
            if not isinstance(ligado, bool):
                raise ValueError("parametro_invalido")
            r = {"on": ligado}
            efeitos.append(("server_down", ligado))
        elif acao == "ring_redraw":  # friday-error-light, after it wrote to the board itself
            r = {}
            efeitos.append(("ring_redraw", None))
        elif acao == "system_error":  # the agent: the last System OTA failed; the red light stays until on=False
            ligado = cmd.get("on")
            if not isinstance(ligado, bool):
                raise ValueError("parametro_invalido")
            r = {"on": ligado}
            efeitos.append(("system_error", ligado))
        elif acao == "timers_parar":  # 24/11: a ferramenta `parar_timers` do bot; quem para é o maestro (efeito)
            nome = cmd.get("nome")
            if nome is not None and not isinstance(nome, str):
                raise ValueError("nome é texto")
            r = {}
            efeitos.append(("timers_parar", nome))
        elif acao == "wake_word_test":
            t = cmd.get("timeout_s", 30)
            if isinstance(t, bool) or not isinstance(t, (int, float)) or not 5 <= t <= 120:
                raise ValueError("timeout_s entre 5 e 120")
            if estado_maestro is not None and estado_maestro != "parada":
                raise ValueError("o teste da palavra só começa com o satélite parado")
            r = {}
            efeitos.append(("teste_palavra", t))
        elif acao == "learn_tv_direction":  # two-beam: the board listens to the TV for ~40 s (program effect)
            if estado_maestro != "parada":
                raise ValueError("a calibração da TV só começa com o satélite parado")
            r = {}
            efeitos.append(("aprender_tv", None))
        elif acao == "calibrate_voice_check":  # Tarefa 13: 60 s do canal 0 para a calibração (só com o programa parado)
            if estado_maestro != "parada":
                raise ValueError("busy")
            r = {}
            efeitos.append(("calibracao_voz", None))
        elif acao == "open_presentation":
            fatos = cmd.get("facts")
            if not isinstance(fatos, dict):
                raise ValueError("facts é um objeto")
            if estado_maestro is not None and estado_maestro != "parada":
                raise ValueError("a apresentação só abre com o satélite parado")
            r = {}
            efeitos.append(("apresentacao", fatos))
        elif acao == "set_area":  # chega do bot, na conversa de apresentação
            area = cmd.get("area_id")
            if not isinstance(area, str) or not _ID_AREA.match(area):
                raise ValueError("area_id inválido")
            r = {}
            efeitos.append(("onboarding", {"resultado": "area_selected", "area_id": area}))
        else:
            raise ValueError(f"ação desconhecida: {acao}")
    except ValueError as e:
        return {"id": cmd.get("id"), "ok": False, "erro": str(e)}, []
    return dict({"id": cmd.get("id"), "ok": True}, **r), efeitos

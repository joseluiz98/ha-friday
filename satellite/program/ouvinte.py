"""Segundo processo de detecção da palavra: o modelo do openWakeWord roda fora do programa principal (spec
2026-12-04-tv-proof-listening, Tarefa 11).

O processo recebe quadros de 80 ms (`("quadro", seq, pcm)`) e devolve `(seq, {palavra: nota}, voz)`. Nunca bloqueia quem
chama: `enviar` usa `put_nowait` e devolve False com a fila cheia (25 quadros = 2 s). Usa o contexto `spawn`, então o
corpo (`correr`) e qualquer fábrica de teste são funções de topo. O módulo importa sem numpy: `pcm_math` escolhe a versão
uma vez, no import; `_amostras` importa o numpy só na hora de ler as amostras, e o modelo/VAD padrão (openwakeword) só são
importados dentro de `correr`.
"""
import array
import multiprocessing
import os
import queue
import time

import oww_light
import oww_patch
import palavra_modelo
import pcm_math
import process_priority

FILA_MAX = 25          # 25 quadros de 80 ms = 2 s de atraso no máximo
QUADRO_S = 0.08
PRAZO_FIM_S = 2.0      # parar(): espera o processo sair antes de derrubá-lo
ARRANQUE_S = 60.0      # I4: prazo para o worker ficar pronto (modelo carregado); além disso conta como morto
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def aplicar_ganho(pcm: bytes, ganho_db: float) -> bytes:
    """Ganho em dB sobre amostras int16, com corte nos limites. Sem ganho (0 dB) devolve o mesmo áudio."""
    if ganho_db == 0:
        return bytes(pcm)
    return pcm_math.gain(pcm, ganho_db)


def _amostras(pcm: bytes):
    """numpy quando existe (Pi e VM); senão array, para a lógica do processo rodar sem numpy nos testes."""
    try:
        import numpy as np
    except ImportError:
        return array.array("h", pcm)
    return np.frombuffer(pcm, dtype=np.int16)


def _avisar(texto):
    print(texto, flush=True)


def _tirar_quadros(fila) -> None:
    """Tira da fila todos os quadros; as mensagens de controle (cfg, reiniciar, fim) voltam na mesma ordem."""
    controle = []
    while True:
        try:
            # timeout curto: o get_nowait não vê o que a thread de envio do multiprocessing ainda não escreveu no pipe
            m = fila.get(timeout=0.005)
        except queue.Empty:
            break
        if m[0] != "quadro":
            controle.append(m)
    for m in controle:
        try:
            fila.put_nowait(m)
        except queue.Full:
            break


def _colocar_na_fila(fila, msg) -> bool:
    """Põe `msg` sem bloquear. Com a fila cheia, descarta só os quadros (`_tirar_quadros`) e tenta de novo uma vez."""
    try:
        fila.put_nowait(msg)
        return True
    except queue.Full:
        pass
    _tirar_quadros(fila)
    try:
        fila.put_nowait(msg)
        return True
    except queue.Full:
        return False


def correr(entrada, saida, cfg, ganho_db, fabrica=None, vad=None):
    """Corpo do processo. `fabrica` é o Model do openWakeWord e `vad` o VAD (padrão: os da biblioteca). Um erro de
    construção (ou de inferência) sai uma vez como ("erro", texto) e encerra o processo."""
    try:
        # o substituto do verificador vai antes de qualquer import do openwakeword (oww_patch também o importa)
        if fabrica is None:
            oww_light.install()
            oww_patch.aplicar(avisar=_avisar)
            from openwakeword.model import Model as fabrica
        if vad is None:
            oww_light.install()
            from openwakeword.vad import VAD
            vad = VAD()
        chave_modelo = palavra_modelo.chave(cfg)  # antes do criar: uma troca durante a carga aparece na próxima cfg
        modelo, _ = palavra_modelo.criar(fabrica, cfg, _avisar)
        saida.put(("pronto",))  # I4: o pai só manda quadros depois deste aviso
        while True:
            msg = entrada.get()
            tipo = msg[0]
            if tipo == "fim":
                return
            if tipo == "quadro":
                _, seq, pcm = msg
                x = _amostras(aplicar_ganho(pcm, ganho_db))
                pred = modelo.predict(x)
                voz = float(vad.predict(x, frame_size=640))
                saida.put((seq, {k: float(v) for k, v in pred.items()}, voz))
            elif tipo == "reiniciar":
                # só zera o estado: os quadros antigos já foram tirados da fila por quem pediu o reinício
                modelo.reset()
                if hasattr(vad, "reset"):
                    vad.reset()
            elif tipo == "cfg":
                cfg = msg[1]
                nova = palavra_modelo.chave(cfg)
                if nova != chave_modelo:
                    chave_modelo = nova
                    modelo, _ = palavra_modelo.criar(fabrica, cfg, _avisar)
                palavra_modelo.ajustar(modelo, cfg)
    except Exception as e:  # noqa: BLE001 - um erro do modelo vira uma linha na saída, não um processo morto em silêncio
        saida.put(("erro", f"{type(e).__name__}: {e}"))


def _processo(*args) -> None:
    """Alvo do processo do worker: atrás da voz na CPU (nice +5) e na memória (oom_score_adj 300); depois o corpo.
    Top level: o contexto spawn pickla a função. `correr` não mexe na prioridade (os testes o chamam no próprio processo)."""
    os.nice(5)
    process_priority.yield_memory(300)
    correr(*args)


def _ler_ticks(pid):
    """utime + stime do processo (em ticks), de /proc/<pid>/stat; None se ilegível."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            s = f.read()
        campos = s[s.rindex(")") + 2:].split()
        return int(campos[11]) + int(campos[12])
    except (OSError, ValueError, IndexError):
        return None


class Ouvinte:
    def __init__(self, cfg, ganho_db, ctx=multiprocessing.get_context("spawn"), fabrica=None, vad=None):
        self._entrada = ctx.Queue(maxsize=FILA_MAX)
        self._saida = ctx.Queue()
        self._p = ctx.Process(target=_processo, args=(self._entrada, self._saida, cfg, ganho_db, fabrica, vad), daemon=True)
        self._p.start()
        self._cpu_anterior = None  # (ticks, instante) da última leitura de cpu_pct
        self._fechado = False
        self._nascido = time.monotonic()  # I4: o prazo de partida conta a partir daqui
        self._pronto = False

    def pronto(self) -> bool:
        """I4: o worker carregou o modelo e avisou ("pronto",), lido por `resultados`."""
        return self._pronto

    def enviar(self, seq: int, pcm: bytes) -> bool:
        if not self._pronto:  # I4: o modelo ainda carrega: o quadro não entra na fila
            return False
        try:
            self._entrada.put_nowait(("quadro", seq, pcm))
            return True
        except queue.Full:
            if not self.vivo():
                self._fechar()
            return False
        except (ValueError, OSError):  # fila já fechada (depois de parar)
            return False

    def resultados(self) -> list:
        out = []
        while True:
            try:
                m = self._saida.get_nowait()
            except queue.Empty:
                return out
            except (ValueError, OSError):  # fila já fechada
                return out
            if m == ("pronto",):  # I4: não é uma nota
                self._pronto = True
                continue
            out.append(m)

    def atraso_s(self) -> float:
        if not self._pronto:  # I4: enquanto carrega, a fila não conta como atrasada
            return 0.0
        try:
            return self._entrada.qsize() * QUADRO_S
        except (NotImplementedError, ValueError, OSError):  # macOS, ou fila fechada
            return 0.0

    def vivo(self) -> bool:
        if not self._p.is_alive():
            return False
        # I4: um worker que não fica pronto dentro do prazo de partida conta como morto (worker_dead)
        return self._pronto or time.monotonic() - self._nascido <= ARRANQUE_S

    def cpu_pct(self) -> float:
        """% de um núcleo desde a chamada anterior (a primeira chamada só marca o início); 0.0 se ilegível."""
        agora = time.monotonic()
        ticks = _ler_ticks(self._p.pid) if self._p.pid else None
        anterior, self._cpu_anterior = self._cpu_anterior, (ticks, agora)
        if ticks is None or anterior is None or anterior[0] is None:
            return 0.0
        dt = agora - anterior[1]
        if dt <= 0:
            return 0.0
        return max(0.0, (ticks - anterior[0]) / _CLK_TCK / dt * 100.0)

    def rss_mb(self) -> float:
        try:
            with open(f"/proc/{self._p.pid}/status") as f:
                for linha in f:
                    if linha.startswith("VmRSS:"):
                        return int(linha.split()[1]) / 1024.0
        except (OSError, ValueError, IndexError, TypeError):
            pass
        return 0.0

    def _enviar_controle(self, msg) -> bool:
        if self._fechado or not self.vivo():
            return False
        try:
            return _colocar_na_fila(self._entrada, msg)
        except (ValueError, OSError):  # fila fechada
            return False

    def reiniciar(self) -> bool:
        """Descarta os quadros já na fila (são anteriores ao reinício) e manda o reinício; o que vier depois é lido."""
        if self._fechado or not self.vivo():
            return False
        try:
            _tirar_quadros(self._entrada)
        except (ValueError, OSError):
            return False
        return self._enviar_controle(("reiniciar",))

    def atualizar_cfg(self, cfg) -> bool:
        return self._enviar_controle(("cfg", cfg))

    def _fechar(self) -> None:
        """Solta as filas sem esperar o que ficou nelas: o processo de saída não pode travar num pipe cheio."""
        if self._fechado:
            return
        self._fechado = True
        for fila in (self._entrada, self._saida):
            try:
                if fila is self._entrada:
                    fila.cancel_join_thread()
                fila.close()
            except (ValueError, OSError):
                pass

    def parar(self) -> None:
        self._enviar_controle(("fim",))
        self._p.join(timeout=PRAZO_FIM_S)
        if self._p.is_alive():
            self._p.terminate()
            self._p.join(timeout=1.0)
        self._fechar()

"""Segundo processo de detecção da palavra: o modelo do openWakeWord roda fora do programa principal (spec
2026-12-04-tv-proof-listening, Tarefa 11).

O processo recebe quadros de 80 ms (`("quadro", seq, pcm)`) e devolve `(seq, {palavra: nota}, voz)`. Nunca bloqueia quem
chama: `enviar` usa `put_nowait` e devolve False com a fila cheia (25 quadros = 2 s). Usa o contexto `spawn`, então o
corpo (`correr`) e qualquer fábrica de teste são funções de topo. Sem numpy na importação: o numpy só entra na hora de
ler as amostras, e o modelo/VAD padrão (openwakeword) só são importados dentro de `correr`.
"""
import array
import collections
import multiprocessing
import os
import queue
import sys
import time

import oww_patch
import palavra_modelo

FILA_MAX = 25          # 25 quadros de 80 ms = 2 s de atraso no máximo
QUADRO_S = 0.08
PRAZO_FIM_S = 2.0      # parar(): espera o processo sair antes de derrubá-lo
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def aplicar_ganho(pcm: bytes, ganho_db: float) -> bytes:
    """Ganho em dB sobre amostras int16, com corte nos limites. Sem ganho (0 dB) devolve o mesmo áudio."""
    if ganho_db == 0:
        return bytes(pcm)
    fator = 10.0 ** (ganho_db / 20.0)
    return array.array("h", (max(-32768, min(32767, int(v * fator))) for v in array.array("h", pcm))).tobytes()


def _amostras(pcm: bytes):
    """numpy quando existe (Pi e VM); senão array, para a lógica do processo rodar sem numpy nos testes."""
    try:
        import numpy as np
    except ImportError:
        return array.array("h", pcm)
    return np.frombuffer(pcm, dtype=np.int16)


def _avisar(texto):
    print(texto, flush=True)


def _descartar_quadros(entrada, pendentes):
    """Tira da fila os quadros ainda não lidos; as outras mensagens (fim, cfg) ficam para depois, na mesma ordem."""
    while True:
        try:
            m = entrada.get_nowait()
        except queue.Empty:
            return
        if m[0] != "quadro":
            pendentes.append(m)


def correr(entrada, saida, cfg, ganho_db, fabrica=None, vad=None):
    """Corpo do processo. `fabrica` é o Model do openWakeWord e `vad` o VAD (padrão: os da biblioteca). Um erro de
    construção (ou de inferência) sai uma vez como ("erro", texto) e encerra o processo."""
    try:
        if fabrica is None:
            oww_patch.aplicar(avisar=_avisar)
            from openwakeword.model import Model as fabrica
        if vad is None:
            from openwakeword.vad import VAD
            vad = VAD()
        modelo, _ = palavra_modelo.criar(fabrica, cfg, _avisar)
        chave_modelo = palavra_modelo.chave(cfg)
        pendentes = collections.deque()
        while True:
            msg = pendentes.popleft() if pendentes else entrada.get()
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
                modelo.reset()
                _descartar_quadros(entrada, pendentes)
            elif tipo == "cfg":
                cfg = msg[1]
                if palavra_modelo.chave(cfg) != chave_modelo:
                    modelo, _ = palavra_modelo.criar(fabrica, cfg, _avisar)
                    chave_modelo = palavra_modelo.chave(cfg)
    except Exception as e:  # noqa: BLE001 - um erro do modelo vira uma linha na saída, não um processo morto em silêncio
        saida.put(("erro", f"{type(e).__name__}: {e}"))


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
        self._p = ctx.Process(target=correr, args=(self._entrada, self._saida, cfg, ganho_db, fabrica, vad), daemon=True)
        self._p.start()
        self._cpu_anterior = None  # (ticks, instante) da última leitura de cpu_pct

    def enviar(self, seq: int, pcm: bytes) -> bool:
        try:
            self._entrada.put_nowait(("quadro", seq, pcm))
            return True
        except queue.Full:
            return False

    def resultados(self) -> list:
        out = []
        while True:
            try:
                out.append(self._saida.get_nowait())
            except queue.Empty:
                return out

    def atraso_s(self) -> float:
        try:
            return self._entrada.qsize() * QUADRO_S
        except NotImplementedError:  # macOS
            return 0.0

    def vivo(self) -> bool:
        return self._p.is_alive()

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

    def _colocar(self, msg) -> bool:
        """Não bloqueia: com a fila cheia, esvazia os quadros (o modelo os descartaria) e tenta de novo uma vez."""
        try:
            self._entrada.put_nowait(msg)
            return True
        except queue.Full:
            pass
        while True:
            try:
                self._entrada.get_nowait()
            except queue.Empty:
                break
        try:
            self._entrada.put_nowait(msg)
            return True
        except queue.Full:
            return False

    def reiniciar(self) -> bool:
        return self._colocar(("reiniciar",))

    def atualizar_cfg(self, cfg) -> bool:
        return self._colocar(("cfg", cfg))

    def parar(self) -> None:
        self._colocar(("fim",))
        self._p.join(timeout=PRAZO_FIM_S)
        if self._p.is_alive():
            self._p.terminate()
            self._p.join(timeout=1.0)

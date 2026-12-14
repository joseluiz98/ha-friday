"""Leitura do microfone numa thread própria, com fila limitada (spec 2026-12-01-satellite-capture-realtime, Task 2).
A thread de leitura nunca espera a inferência: o arecord não estoura (overrun) e o arquivo do ambiente fica inteiro.
A inferência consome `get()`. Fila cheia (inferência mais de ~5 s atrás): descarta o quadro MAIS ANTIGO, conta, e
o próximo `get()` avisa para o chamador zerar o modelo (no máximo uma vez a cada 5 s: `LimitaReset`). Os áudios de ambiente e de taxa veem todo quadro, em `ao_ler`.
`ler()` devolve (pcm, extra): o `extra` (ex.: o canal 0 do XVF3800) viaja pareado com o seu pcm até a inferência.
Um erro de `ler` chega à inferência só depois da fila esvaziar, e se repete nas chamadas seguintes."""
import collections
import json
import threading
import time


class LeitorFila:
    def __init__(self, ler, ao_ler, maxlen=62, avisar=print):
        self._ler, self._ao_ler, self._avisar = ler, ao_ler, avisar
        self.maxlen = maxlen  # 62 quadros de 80 ms (1280 amostras) = 5 s
        self._fila = collections.deque()
        self._cond = threading.Condition()
        self._erro = None
        self._descartou = False  # há um descarte que o próximo get() ainda não avisou
        self.descartes = 0
        self._thread = None

    def iniciar(self):
        self._thread = threading.Thread(target=self._laco, name="leitor-microfone", daemon=True)
        self._thread.start()

    def _laco(self):
        while True:
            try:
                pcm, extra = self._ler()
            except Exception as e:  # EOFError etc.: a inferência recebe depois de esvaziar a fila
                with self._cond:
                    self._erro = e
                    self._cond.notify_all()
                return
            try:
                self._ao_ler(pcm)
            except Exception as e:  # o quadro segue para a fila mesmo assim
                self._avisar(json.dumps({"leitor_ao_ler_erro": f"{type(e).__name__}: {e}"}))
            with self._cond:
                if len(self._fila) >= self.maxlen:
                    self._fila.popleft()
                    self.descartes += 1
                    self._descartou = True
                self._fila.append((pcm, extra))
                self._cond.notify()

    def get(self, timeout=None):
        """Devolve (pcm, extra, descartou). Espera até `timeout` s; levanta TimeoutError se nada chegar nesse tempo."""
        fim = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while not self._fila and self._erro is None:
                restante = None if fim is None else fim - time.monotonic()
                if restante is not None and restante <= 0:
                    raise TimeoutError("nenhum quadro do microfone")
                self._cond.wait(restante)
            if self._fila:
                pcm, extra = self._fila.popleft()
                descartou, self._descartou = self._descartou, False
                return pcm, extra, descartou
            raise self._erro


class LimitaReset:
    """Resets the wake word model at most once every `intervalo` s. With the queue full every `get()` reports a drop,
    and each reset throws away what the model had heard: resetting at every frame would leave it nothing to detect on.
    Upstream openWakeWord also recomputes the embeddings of 4 s of noise at each reset, which on its own would keep the
    queue from draining; with `oww_patch` applied the reset only copies them. The first drop always resets."""

    def __init__(self, intervalo=5.0):
        self.intervalo = intervalo
        self._ultimo = None

    def deve_zerar(self, agora):
        if self._ultimo is not None and agora - self._ultimo < self.intervalo:
            return False
        self._ultimo = agora
        return True

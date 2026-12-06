"""Resumo de uma hora do feixe de escuta (spec tv-proof, Tarefa 13): contadores, sem I/O.

Os contadores são por feixe ("auto" ou "listen") e por palavra, com a mesma regra para toda palavra. O programa chama
`fechar` uma vez por hora (no tique da virada), e o resultado sai numa linha do journal. Nada aqui olha o nome de uma
palavra. Escritas (thread de captura) e `fechar` (laço) são protegidas por um lock curto.
"""
import re
import subprocess
import threading

_THROTTLED = re.compile(r"throttled=(0x[0-9a-fA-F]+)")


def _vcgencmd():
    return subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=5).stdout


def ler_throttled(executar=None):
    """Valor de `vcgencmd get_throttled` (ex.: "0x50005"), ou None se falhar ou não vier no formato esperado."""
    try:
        saida = (executar or _vcgencmd)()
    except Exception:  # noqa: BLE001 - o resumo sai mesmo sem o vcgencmd
        return None
    m = _THROTTLED.search(saida or "")
    return m.group(1) if m else None


class ResumoHora:
    def __init__(self):
        self._trava = threading.Lock()
        self._zerar()

    def _zerar(self):
        self.wakes, self.near, self.max_score = {}, {}, {}
        self.taxa_min, self.atraso_max = None, 0.0
        self.cpu_max, self.rss_max = None, None
        self.seg_ligado = 0.0

    @staticmethod
    def _soma(bloco, beam, w):
        por_beam = bloco.setdefault(beam, {})
        por_beam[w] = por_beam.get(w, 0) + 1

    def disparo(self, beam, w):
        with self._trava:
            self._soma(self.wakes, beam, w)

    def quase(self, beam, w):
        with self._trava:
            self._soma(self.near, beam, w)

    def nota(self, beam, w, s):
        with self._trava:
            m = self.max_score.setdefault(beam, {})
            if s > m.get(w, float("-inf")):
                m[w] = s

    def amostra(self, taxa, atraso_s, cpu_pct, rss_mb):
        """Uma amostra por segundo. Taxa None (conversa ou carência) não entra no mínimo."""
        with self._trava:
            if taxa is not None:
                self.taxa_min = taxa if self.taxa_min is None else min(self.taxa_min, taxa)
            self.atraso_max = max(self.atraso_max, atraso_s or 0.0)
            if cpu_pct is not None:
                self.cpu_max = cpu_pct if self.cpu_max is None else max(self.cpu_max, cpu_pct)
            if rss_mb is not None:
                self.rss_max = rss_mb if self.rss_max is None else max(self.rss_max, rss_mb)

    def ligado(self, seg):
        """Segundos em que o feixe de escuta esteve de fato ligado (o programa mede a cada tique)."""
        with self._trava:
            self.seg_ligado += max(0.0, seg)

    def fechar(self, throttled):
        """Devolve o resumo da hora {"listen_hour": {...}} e zera os contadores para a hora seguinte."""
        with self._trava:
            out = {"listen_hour": {
                "wakes": self.wakes,
                "near": self.near,
                "max_score": {b: {w: round(float(v), 2) for w, v in d.items()} for b, d in self.max_score.items()},
                "min_rate": None if self.taxa_min is None else round(float(self.taxa_min), 3),
                "max_queue_s": round(float(self.atraso_max), 2),
                "worker_cpu_pct": None if self.cpu_max is None else round(float(self.cpu_max), 1),
                "worker_rss_mb": None if self.rss_max is None else round(float(self.rss_max), 1),
                "throttled": throttled,
                "listen_on_min": round(self.seg_ligado / 60.0, 1),
            }}
            self._zerar()
            return out

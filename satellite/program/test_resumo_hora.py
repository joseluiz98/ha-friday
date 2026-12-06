"""ResumoHora (spec tv-proof, Tarefa 13): contadores de uma hora do feixe de escuta. Pura, sem I/O.
cd /homeassistant/dev/ha-friday-wt-tvproof/satellite/program && python3 -m unittest -q test_resumo_hora
"""
import json
import unittest

import resumo_hora


class TestFechar(unittest.TestCase):
    def test_fechamento_traz_os_valores_da_hora(self):
        r = resumo_hora.ResumoHora()
        r.disparo("listen", "ana")
        r.disparo("listen", "ana")
        r.disparo("auto", "bia")
        r.quase("listen", "ana")
        r.nota("listen", "ana", 0.61)
        r.nota("listen", "ana", 0.55)
        r.nota("auto", "bia", 0.7)
        r.amostra(0.99, 0.2, 12.0, 80.0)
        r.amostra(0.97, 0.5, 30.0, 90.0)
        r.amostra(None, 0.0, None, None)  # conversa: sem taxa e sem amostra de worker
        r.ligado(60.0)
        r.ligado(30.0)
        out = r.fechar("0x50005")["listen_hour"]
        self.assertEqual(out["wakes"], {"listen": {"ana": 2}, "auto": {"bia": 1}})
        self.assertEqual(out["near"], {"listen": {"ana": 1}})
        self.assertEqual(out["max_score"], {"listen": {"ana": 0.61}, "auto": {"bia": 0.7}})
        self.assertEqual(out["min_rate"], 0.97)
        self.assertEqual(out["max_queue_s"], 0.5)
        self.assertEqual(out["worker_cpu_pct"], 30.0)
        self.assertEqual(out["worker_rss_mb"], 90.0)
        self.assertEqual(out["throttled"], "0x50005")
        self.assertEqual(out["listen_on_min"], 1.5)

    def test_fechar_zera_a_hora_seguinte(self):
        r = resumo_hora.ResumoHora()
        r.disparo("auto", "ana")
        r.ligado(120.0)
        r.fechar(None)
        out = r.fechar(None)["listen_hour"]
        self.assertEqual(out["wakes"], {})
        self.assertIsNone(out["min_rate"])
        self.assertIsNone(out["worker_cpu_pct"])
        self.assertIsNone(out["worker_rss_mb"])
        self.assertIsNone(out["throttled"])
        self.assertEqual(out["listen_on_min"], 0.0)
        self.assertEqual(out["max_queue_s"], 0.0)

    def test_mesma_regra_para_toda_palavra(self):
        r = resumo_hora.ResumoHora()
        for w in ("friday", "sexta_feira", "outra_palavra"):
            r.disparo("listen", w)
            r.quase("listen", w)
            r.nota("listen", w, 0.5)
        out = r.fechar(None)["listen_hour"]
        for bloco in ("wakes", "near", "max_score"):
            self.assertEqual(set(out[bloco]["listen"]), {"friday", "sexta_feira", "outra_palavra"})
        self.assertEqual(out["wakes"]["listen"], {"friday": 1, "sexta_feira": 1, "outra_palavra": 1})

    def test_max_score_fica_com_o_maior(self):
        r = resumo_hora.ResumoHora()
        for s in (0.2, 0.9, 0.4):
            r.nota("auto", "friday", s)
        self.assertEqual(r.fechar(None)["listen_hour"]["max_score"]["auto"]["friday"], 0.9)

    def test_listen_on_min_em_minutos(self):
        r = resumo_hora.ResumoHora()
        r.ligado(90.0)
        self.assertEqual(r.fechar(None)["listen_hour"]["listen_on_min"], 1.5)


class TestThrottled(unittest.TestCase):
    def test_le_o_valor_do_vcgencmd(self):
        self.assertEqual(resumo_hora.ler_throttled(lambda: "throttled=0x50005\n"), "0x50005")

    def test_falha_vira_none(self):
        def quebra():
            raise OSError("sem vcgencmd")
        self.assertIsNone(resumo_hora.ler_throttled(quebra))

    def test_saida_sem_o_campo_vira_none(self):
        self.assertIsNone(resumo_hora.ler_throttled(lambda: ""))
        self.assertIsNone(resumo_hora.ler_throttled(lambda: "lixo"))


if __name__ == "__main__":
    unittest.main()


class TestEscritaConcorrente(unittest.TestCase):
    """Rev. 1: escritas da thread de captura e o `fechar` do laço não se atropelam."""

    def test_fechar_com_escrita_em_outra_thread_nao_quebra(self):
        import threading
        r = resumo_hora.ResumoHora()
        erros = []

        def escreve():
            try:
                for i in range(3000):
                    r.nota("auto", f"w{i}", 0.5)
                    r.disparo("listen", f"w{i}")
            except Exception as e:  # noqa: BLE001
                erros.append(e)

        th = threading.Thread(target=escreve)
        th.start()
        for _ in range(60):
            r.fechar(None)
        th.join()
        self.assertEqual(erros, [])


class _F32:
    """Como numpy.float32: não é subclasse de float, `round` devolve o mesmo tipo e o json recusa."""

    def __init__(self, v):
        self.v = v

    def __float__(self):
        return float(self.v)

    def __gt__(self, o):
        return self.v > float(o)

    def __round__(self, n=None):
        return _F32(round(self.v, n))


class TestJsonComNumpy(unittest.TestCase):
    """O detector entrega notas em numpy.float32; o resumo da hora tem de sair como JSON (21:00 de 05/12 no MK2)."""

    def test_fechar_serializa_valores_do_tipo_numpy(self):
        r = resumo_hora.ResumoHora()
        r.nota("auto", "ana", _F32(0.61))
        r.nota("listen", "ana", _F32(0.7))
        r.amostra(_F32(0.99), _F32(0.2), _F32(12.0), _F32(80.0))
        out = r.fechar(None)
        self.assertEqual(json.loads(json.dumps(out))["listen_hour"]["max_score"]["auto"]["ana"], 0.61)

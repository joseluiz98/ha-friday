"""Leitura do microfone em thread própria, com fila limitada (spec 2026-12-01-satellite-capture-realtime, Task 2).
cd satellite/program && python3 -m unittest -q test_leitor_fila"""
import unittest

from leitor_fila import LeitorFila, LimitaReset


def fonte(quadros, erro=None):
    """`ler` falso: devolve (quadro, extra) em ordem; depois levanta `erro` (ou EOFError).
    Sem `extra` explícito, o par é (quadro, None)."""
    it = iter(quadros)

    def ler():
        try:
            item = next(it)
        except StopIteration:
            if erro is not None:
                raise erro
            raise EOFError("fim")
        return item if isinstance(item, tuple) else (item, None)
    return ler


def rodar(leitor):
    """Espera a thread do leitor acabar (a fonte termina sozinha nos testes)."""
    leitor.iniciar()
    leitor._thread.join(timeout=5)
    assert not leitor._thread.is_alive()


def par(i):
    """Quadro i e o seu extra (o 'canal 0' do mesmo quadro)."""
    return bytes([i]) * 4, b"conv" + bytes([i])


class TestLeitorFila(unittest.TestCase):
    def test_ordem_preservada(self):
        pares = [par(i) for i in range(6)]
        leitor = LeitorFila(fonte(pares), lambda p: None, maxlen=100)
        rodar(leitor)
        for pcm, extra in pares:
            self.assertEqual(leitor.get(), (pcm, extra, False))
        with self.assertRaises(EOFError):
            leitor.get()

    def test_ao_ler_ve_todo_quadro_mesmo_com_consumidor_lento(self):
        pares = [par(i) for i in range(10)]
        visto = []
        leitor = LeitorFila(fonte(pares), visto.append, maxlen=100)
        rodar(leitor)  # ninguém chamou get(): o consumidor está "atrasado" o tempo todo
        self.assertEqual(visto, [pcm for pcm, _ in pares])  # ao_ler recebe só o pcm, nunca o par

    def test_estouro_descarta_o_mais_antigo_e_conta(self):
        pares = [par(i) for i in range(5)]
        leitor = LeitorFila(fonte(pares), lambda p: None, maxlen=3)
        rodar(leitor)
        self.assertEqual(leitor.descartes, 2)
        self.assertEqual(leitor.get(), (*pares[2], True))   # o primeiro get após o descarte traz a flag
        self.assertEqual(leitor.get(), (*pares[3], False))  # e só esse
        self.assertEqual(leitor.get(), (*pares[4], False))

    def test_extra_fica_pareado_com_o_pcm_apos_estouro_e_consumo_lento(self):
        # cada extra tem de sair com o pcm do MESMO quadro, mesmo quando a fila descartou e o consumidor atrasou
        pares = [par(i) for i in range(8)]
        leitor = LeitorFila(fonte(pares), lambda p: None, maxlen=4)
        rodar(leitor)
        saida = [leitor.get() for _ in range(4)]
        for pcm, extra, _ in saida:
            i = pcm[0]
            self.assertEqual(extra, b"conv" + bytes([i]))
        self.assertEqual([p for p, _, _ in saida], [pares[i][0] for i in range(4, 8)])
        self.assertTrue(saida[0][2])  # o descarte foi avisado uma vez

    def test_erro_da_leitura_sai_so_depois_da_fila_e_repete(self):
        leitor = LeitorFila(fonte([par(0), par(1)], erro=ValueError("boom")), lambda p: None, maxlen=100)
        rodar(leitor)
        self.assertEqual(leitor.get(), (*par(0), False))
        self.assertEqual(leitor.get(), (*par(1), False))
        with self.assertRaises(ValueError):
            leitor.get()
        with self.assertRaises(ValueError):
            leitor.get()

    def test_get_com_timeout_sem_quadro_levanta_timeout(self):
        leitor = LeitorFila(fonte([]), lambda p: None)  # sem iniciar: nada chega
        with self.assertRaises(TimeoutError):
            leitor.get(timeout=0.05)

    def test_erro_em_ao_ler_nao_mata_o_leitor(self):
        pares = [(b"a", 1), (b"b", 2), (b"c", 3)]
        avisos = []

        def ao_ler(pcm):
            if pcm == b"a":
                raise RuntimeError("taxa quebrou")

        leitor = LeitorFila(fonte(pares), ao_ler, maxlen=100, avisar=avisos.append)
        rodar(leitor)
        self.assertEqual([leitor.get()[:2] for _ in pares], [(b"a", 1), (b"b", 2), (b"c", 3)])  # o quadro segue pareado
        self.assertEqual(len(avisos), 1)
        self.assertIn("taxa quebrou", avisos[0])


class TestLimitaReset(unittest.TestCase):
    def test_primeiro_descarte_sempre_zera(self):
        self.assertTrue(LimitaReset(5.0).deve_zerar(100.0))

    def test_dentro_do_intervalo_nao_zera_e_depois_zera(self):
        lim = LimitaReset(5.0)
        self.assertTrue(lim.deve_zerar(0.0))
        self.assertFalse(lim.deve_zerar(4.9))
        self.assertTrue(lim.deve_zerar(5.0))

    def test_estouro_longo_zera_no_maximo_um_por_intervalo(self):
        # 60 s de descarte a cada quadro de 80 ms (fila cheia o tempo todo): ~12 zeros, não 750
        lim, zeros, t = LimitaReset(5.0), 0, 0.0
        while t < 60.0:
            zeros += lim.deve_zerar(t)
            t += 0.08
        self.assertLessEqual(zeros, 13)
        self.assertGreaterEqual(zeros, 12)

    def test_fila_padrao_tem_62_quadros_de_80_ms(self):
        self.assertEqual(LeitorFila(lambda: None, lambda p: None).maxlen, 62)  # 62 x 80 ms = 5 s


if __name__ == "__main__":
    unittest.main()

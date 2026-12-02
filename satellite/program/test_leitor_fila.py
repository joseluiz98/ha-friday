"""Leitura do microfone em thread própria, com fila limitada (spec 2026-12-01-satellite-capture-realtime, Task 2).
cd satellite/program && python3 -m unittest -q test_leitor_fila"""
import unittest

from leitor_fila import LeitorFila


def fonte(quadros, erro=None):
    """`ler` falso: devolve os quadros em ordem; depois levanta `erro` (ou EOFError)."""
    it = iter(quadros)

    def ler():
        try:
            return next(it)
        except StopIteration:
            if erro is not None:
                raise erro
            raise EOFError("fim")
    return ler


def rodar(leitor):
    """Espera a thread do leitor acabar (a fonte termina sozinha nos testes)."""
    leitor.iniciar()
    leitor._thread.join(timeout=5)
    assert not leitor._thread.is_alive()


class TestLeitorFila(unittest.TestCase):
    def test_ordem_preservada(self):
        quadros = [bytes([i]) * 4 for i in range(6)]
        leitor = LeitorFila(fonte(quadros), lambda p: None, maxlen=100)
        rodar(leitor)
        for q in quadros:
            self.assertEqual(leitor.get(), (q, False))
        with self.assertRaises(EOFError):
            leitor.get()

    def test_ao_ler_ve_todo_quadro_mesmo_com_consumidor_lento(self):
        quadros = [bytes([i]) for i in range(10)]
        visto = []
        leitor = LeitorFila(fonte(quadros), visto.append, maxlen=100)
        rodar(leitor)  # ninguém chamou get(): o consumidor está "atrasado" o tempo todo
        self.assertEqual(visto, quadros)

    def test_estouro_descarta_o_mais_antigo_e_conta(self):
        quadros = [bytes([i]) for i in range(5)]
        leitor = LeitorFila(fonte(quadros), lambda p: None, maxlen=3)
        rodar(leitor)
        self.assertEqual(leitor.descartes, 2)
        self.assertEqual(leitor.get(), (quadros[2], True))   # o primeiro get após o descarte traz a flag
        self.assertEqual(leitor.get(), (quadros[3], False))  # e só esse
        self.assertEqual(leitor.get(), (quadros[4], False))

    def test_erro_da_leitura_sai_so_depois_da_fila_e_repete(self):
        leitor = LeitorFila(fonte([b"a", b"b"], erro=ValueError("boom")), lambda p: None, maxlen=100)
        rodar(leitor)
        self.assertEqual(leitor.get(), (b"a", False))
        self.assertEqual(leitor.get(), (b"b", False))
        with self.assertRaises(ValueError):
            leitor.get()
        with self.assertRaises(ValueError):
            leitor.get()

    def test_get_com_timeout_sem_quadro_levanta_timeout(self):
        leitor = LeitorFila(fonte([]), lambda p: None)  # sem iniciar: nada chega
        with self.assertRaises(TimeoutError):
            leitor.get(timeout=0.05)

    def test_erro_em_ao_ler_nao_mata_o_leitor(self):
        quadros = [b"a", b"b", b"c"]
        avisos = []

        def ao_ler(pcm):
            if pcm == b"a":
                raise RuntimeError("taxa quebrou")

        leitor = LeitorFila(fonte(quadros), ao_ler, maxlen=100, avisar=avisos.append)
        rodar(leitor)
        self.assertEqual([leitor.get()[0] for _ in quadros], quadros)  # o quadro com erro segue na fila
        self.assertEqual(len(avisos), 1)
        self.assertIn("taxa quebrou", avisos[0])


if __name__ == "__main__":
    unittest.main()

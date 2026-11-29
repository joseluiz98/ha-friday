"""cd satellite/program && python3 -m unittest test_contexto -v"""
import os, shutil, tempfile, unittest
import contexto as c

GRANDE = 10 ** 12  # free space that never blocks


class TestContexto(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def p(self, n, size=0):
        path = os.path.join(self.d, n)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        return path

    def ok(self, n, **kw):
        kw.setdefault("livre", lambda pasta: GRANDE)
        return c.pode_gravar(os.path.join(self.d, n), **kw)

    def test_nome(self):
        self.assertEqual(c.nome_contexto("/a/b/sem_voz_20261121_101010.wav"), "/a/b/contexto_sem_voz_20261121_101010.wav")

    def test_cada_tipo_rejeitado_ou_sombra_de_qualquer_palavra_ganha_contexto(self):
        for n in ("sem_voz_20261121_101010.wav", "barrada_20261121_101010.wav",
                  "sombra_friday_20261121_101010.wav", "sombra_sexta_feira_20261121_101010.wav",
                  "sombra_qualquer_20261121_101010.wav", "sexta_feira_paciencia_20261121_101010.wav",
                  "qualquer_paciencia_20261121_101010.wav", "sexta_feira_sem_voz_20261121_101010.wav",
                  "qualquer_sem_voz_20261121_101010.wav"):
            self.assertTrue(self.ok(n), n)

    def test_ativacao_de_qualquer_palavra_nao_passa_por_aqui(self):
        """Activations (any word) get their context at detection; this rule never handles or evicts them."""
        for n in ("20261121_101010.wav", "sexta_feira_20261121_101010.wav", "qualquer_20261121_101010.wav"):
            self.assertFalse(self.ok(n), n)

    def test_mesma_regra_para_duas_palavras(self):
        z = c.TAMANHO_ESTIMADO
        for palavra in ("friday", "sexta_feira"):
            d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
            for n in (f"contexto_{palavra}_20261120_000000.wav", f"contexto_sombra_{palavra}_20261120_000001.wav"):
                open(os.path.join(d, n), "wb").write(b"x" * z)
            novo = os.path.join(d, f"sombra_{palavra}_20261125_000000.wav")
            self.assertTrue(c.pode_gravar(novo, cap_bytes=z, livre=lambda p: GRANDE))
            # the activated word context is kept, the old shadow one goes
            self.assertEqual(sorted(os.listdir(d)), [f"contexto_{palavra}_20261120_000000.wav"])

    def test_quase_nunca(self):
        self.assertFalse(self.ok("quase_20261121_101010.wav"))
        self.assertFalse(self.ok("sexta_feira_quase_20261121_101010.wav"))

    def test_nao_duplica(self):
        self.p("contexto_sem_voz_20261121_101010.wav")
        self.assertFalse(self.ok("sem_voz_20261121_101010.wav"))
        self.assertFalse(self.ok("contexto_x_20261121_101010.wav"))

    def test_teto_rolante_apaga_os_mais_antigos_das_nao_ativadas(self):
        z = c.TAMANHO_ESTIMADO
        for i in (3, 1, 2):
            self.p(f"contexto_sem_voz_2026112{i}_000000.wav", z)
        # cap fits 3 files: the new one needs room for itself, so the oldest goes
        self.assertTrue(self.ok("sombra_sexta_feira_20261124_000000.wav", cap_bytes=3 * z))
        self.assertEqual(sorted(os.listdir(self.d)),
                         ["contexto_sem_voz_20261122_000000.wav", "contexto_sem_voz_20261123_000000.wav"])

    def test_teto_rolante_nunca_toca_ativadas_nem_clipes(self):
        z = c.TAMANHO_ESTIMADO
        keep = ["contexto_20261120_000000.wav", "20261120_000000.wav", "sem_voz_20261120_000000.wav",
                "contexto_sexta_feira_20261120_000000.wav", "sexta_feira_20261120_000000.wav",
                "contexto_qualquer_20261120_000000.wav"]
        for n in keep:
            self.p(n, z)
        self.p("contexto_sem_voz_20261121_000000.wav", z)
        self.assertTrue(self.ok("sem_voz_20261125_000000.wav", cap_bytes=z))
        self.assertEqual(sorted(os.listdir(self.d)), sorted(keep))  # only the old non-activated context went

    def test_piso_de_espaco_livre(self):
        self.assertFalse(self.ok("sem_voz_20261121_101010.wav", livre=lambda p: c.MIN_LIVRE - 1))
        self.assertTrue(self.ok("sem_voz_20261121_101010.wav", livre=lambda p: c.MIN_LIVRE))

    def test_piso_nao_apaga_nada(self):
        self.p("contexto_sem_voz_20261121_000000.wav", 10)
        self.assertFalse(self.ok("sem_voz_20261122_101010.wav", livre=lambda p: 0))
        self.assertEqual(len(os.listdir(self.d)), 1)

    def test_pasta_inexistente(self):
        self.assertFalse(c.pode_gravar("/nonexistent-dir/sem_voz_20261121_101010.wav", livre=lambda p: GRANDE))

    def test_constantes(self):
        self.assertEqual(c.CAP_BYTES, 2 * 1024 ** 3)
        self.assertEqual(c.MIN_LIVRE, 3 * 1024 ** 3)


if __name__ == "__main__":
    unittest.main()

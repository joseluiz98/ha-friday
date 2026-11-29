"""cd satellite/program && python3 -m unittest test_contexto -v"""
import os, shutil, tempfile, unittest
import contexto as c


class TestContexto(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def p(self, n, size=0):
        path = os.path.join(self.d, n)
        with open(path, "wb") as f:
            f.write(b"x" * size)
        return path

    def test_nome(self):
        self.assertEqual(c.nome_contexto("/a/b/sem_voz_20261121_101010.wav"), "/a/b/contexto_sem_voz_20261121_101010.wav")

    def test_cada_tipo_com_clipe_ganha_contexto(self):
        for n in ("20261121_101010.wav", "sem_voz_20261121_101010.wav", "barrada_20261121_101010.wav",
                  "sombra_sexta_feira_20261121_101010.wav", "sexta_feira_paciencia_20261121_101010.wav",
                  "sexta_feira_sem_voz_20261121_101010.wav", "sexta_feira_20261121_101010.wav"):
            self.assertTrue(c.pode_gravar(os.path.join(self.d, n)), n)

    def test_quase_nunca(self):
        self.assertFalse(c.pode_gravar(os.path.join(self.d, "quase_20261121_101010.wav")))
        self.assertFalse(c.pode_gravar(os.path.join(self.d, "sexta_feira_quase_20261121_101010.wav")))

    def test_nao_duplica(self):
        self.p("contexto_sem_voz_20261121_101010.wav")
        self.assertFalse(c.pode_gravar(os.path.join(self.d, "sem_voz_20261121_101010.wav")))
        self.assertFalse(c.pode_gravar(os.path.join(self.d, "contexto_x_20261121_101010.wav")))

    def test_teto_vale_so_para_as_nao_ativadas(self):
        self.p("contexto_sem_voz_20261121_000001.wav", 100)
        self.assertFalse(c.pode_gravar(os.path.join(self.d, "sem_voz_20261121_101010.wav"), cap_bytes=100))
        self.assertTrue(c.pode_gravar(os.path.join(self.d, "sem_voz_20261121_101010.wav"), cap_bytes=101))
        self.assertTrue(c.pode_gravar(os.path.join(self.d, "20261121_101010.wav"), cap_bytes=1))  # ativada: sem teto

    def test_contexto_de_ativada_nao_conta_no_teto(self):
        self.p("contexto_20261121_000001.wav", 1000)
        self.assertTrue(c.pode_gravar(os.path.join(self.d, "sem_voz_20261121_101010.wav"), cap_bytes=10))

    def test_varredura_em_cache_e_estimativa_por_clipe(self):
        """The folder is scanned once per interval; each approval adds an estimate so the cap still binds."""
        n = os.path.join(self.d, "sem_voz_20261121_101010.wav")
        self.assertTrue(c.pode_gravar(n, cap_bytes=int(c.TAMANHO_ESTIMADO * 1.5), agora=0))
        self.p("contexto_sem_voz_20261121_000001.wav", 5 * c.TAMANHO_ESTIMADO)  # appears later: not seen yet
        self.assertTrue(c.pode_gravar(n, cap_bytes=int(c.TAMANHO_ESTIMADO * 1.5), agora=10))
        self.assertFalse(c.pode_gravar(n, cap_bytes=int(c.TAMANHO_ESTIMADO * 1.5), agora=11))  # 2 approvals counted
        self.assertFalse(c.pode_gravar(n, cap_bytes=int(c.TAMANHO_ESTIMADO * 1.5), agora=c.RESCAN_S + 20))  # rescanned

    def test_pasta_inexistente(self):
        self.assertFalse(c.pode_gravar("/nonexistent-dir/sem_voz_20261121_101010.wav"))


if __name__ == "__main__":
    unittest.main()

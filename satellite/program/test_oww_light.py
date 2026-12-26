"""oww_light: o módulo do verificador do openWakeWord some do processo que escuta (Tarefa 3 do plano 2026-12-26).
cd satellite/program && python3 -m unittest -q test_oww_light"""
import sys
import unittest

import oww_light

MODULO = oww_light.MODULO
PACOTE = oww_light.PACOTE


class TestOwwLight(unittest.TestCase):
    def setUp(self):
        # o estado do processo de teste volta como estava (o openwakeword real pode estar carregado)
        self.antes = {k: sys.modules.pop(k) for k in (MODULO,) if k in sys.modules}
        self.addCleanup(self._voltar)

    def _voltar(self):
        sys.modules.pop(MODULO, None)
        sys.modules.update(self.antes)

    def test_install_hides_the_module(self):
        oww_light.install()
        m = sys.modules[MODULO]
        self.assertTrue(oww_light._e_substituto(m))
        with self.assertRaises(RuntimeError):
            m.train_custom_verifier()

    def test_install_twice_keeps_one_substitute(self):
        oww_light.install()
        primeiro = sys.modules[MODULO]
        oww_light.install()
        self.assertIs(sys.modules[MODULO], primeiro)

    def test_restore_removes_it(self):
        oww_light.install()
        oww_light.restore()
        self.assertNotIn(MODULO, sys.modules)
        oww_light.restore()  # de novo: nada a fazer, nenhum erro

    def test_install_never_replaces_a_real_module(self):
        real = type(sys)(MODULO)  # um módulo de verdade, sem a marca do substituto
        sys.modules[MODULO] = real
        oww_light.install()
        self.assertIs(sys.modules[MODULO], real)
        oww_light.restore()  # restore também não tira o módulo de verdade
        self.assertIs(sys.modules[MODULO], real)

    def test_restore_removes_the_substitute_from_the_package(self):
        pacote = type(sys)(PACOTE)
        antes = sys.modules.get(PACOTE)
        sys.modules[PACOTE] = pacote
        self.addCleanup(lambda: sys.modules.__setitem__(PACOTE, antes) if antes else sys.modules.pop(PACOTE, None))
        oww_light.install()
        pacote.custom_verifier_model = sys.modules[MODULO]  # o que um import deixaria no pacote
        oww_light.restore()
        self.assertFalse(hasattr(pacote, "custom_verifier_model"))


if __name__ == "__main__":
    unittest.main()

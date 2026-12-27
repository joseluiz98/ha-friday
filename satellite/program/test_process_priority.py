"""process_priority.yield_memory: o processo sobe o próprio oom_score_adj (subir não exige privilégio). Só sobe: um
valor já mais alto (um runner de CI começa os passos em 500) fica como está."""
import os
import subprocess
import sys
import unittest
from unittest import mock

import process_priority

DIR = os.path.dirname(os.path.abspath(__file__))


def _filho(codigo):
    """Roda `codigo` num processo filho (o teste não muda o próprio valor) e devolve (antes, depois) do oom."""
    codigo = ("import process_priority as p\n"
              "a = open('/proc/self/oom_score_adj').read().strip()\n" + codigo +
              "print(a, open('/proc/self/oom_score_adj').read().strip())\n")
    r = subprocess.run([sys.executable, "-c", codigo], cwd=DIR, capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    antes, depois = r.stdout.split()
    return int(antes), int(depois)


class TestYieldMemory(unittest.TestCase):
    def test_raises_to_300_when_lower(self):
        with mock.patch("builtins.open", mock.mock_open(read_data="0\n")) as aberto:
            process_priority.yield_memory()
        aberto.assert_any_call("/proc/self/oom_score_adj", "w")
        aberto().write.assert_called_once_with("300")

    def test_never_lowers_a_higher_value(self):
        # um runner de CI começa os passos em 500: a voz não baixa esse valor
        with mock.patch("builtins.open", mock.mock_open(read_data="500\n")) as aberto:
            process_priority.yield_memory(300)
        self.assertFalse(aberto().write.called)

    def test_unreadable_value_changes_nothing(self):
        with mock.patch("builtins.open", mock.mock_open(read_data="")) as aberto:
            process_priority.yield_memory(300)  # o valor não lê: não escreve
        self.assertFalse(aberto().write.called)

    def test_oserror_changes_nothing_and_does_not_raise(self):
        with mock.patch("builtins.open", side_effect=OSError("sem /proc")):
            process_priority.yield_memory(300)  # não levanta

    @unittest.skipUnless(sys.platform.startswith("linux"), "precisa de /proc/self/oom_score_adj")
    def test_raises_the_value_in_a_child_process(self):
        antes, depois = _filho("p.yield_memory(300)\n")
        self.assertEqual(depois, max(antes, 300))

    @unittest.skipUnless(sys.platform.startswith("linux"), "precisa de /proc/self/oom_score_adj")
    def test_from_a_parent_at_500_the_value_stays_500(self):
        _, depois = _filho("open('/proc/self/oom_score_adj', 'w').write('500')\np.yield_memory(300)\n")
        self.assertEqual(depois, 500)


if __name__ == "__main__":
    unittest.main()

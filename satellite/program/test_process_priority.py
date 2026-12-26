"""process_priority.yield_memory: o processo sobe o próprio oom_score_adj (subir não exige privilégio)."""
import os
import subprocess
import sys
import unittest
from unittest import mock

import process_priority

DIR = os.path.dirname(os.path.abspath(__file__))


class TestYieldMemory(unittest.TestCase):
    def test_default_writes_300(self):
        with mock.patch("builtins.open", mock.mock_open()) as aberto:
            process_priority.yield_memory()
        aberto.assert_called_once_with("/proc/self/oom_score_adj", "w")
        aberto().write.assert_called_once_with("300")

    def test_oserror_changes_nothing_and_does_not_raise(self):
        with mock.patch("builtins.open", side_effect=OSError("sem /proc")):
            process_priority.yield_memory(300)  # não levanta

    @unittest.skipUnless(sys.platform.startswith("linux"), "precisa de /proc/self/oom_score_adj")
    def test_raises_the_value_in_a_child_process(self):
        # num filho: o valor do processo de teste fica como está
        codigo = ("import process_priority as p\n"
                  "a = open('/proc/self/oom_score_adj').read().strip()\n"
                  "p.yield_memory(300)\n"
                  "print(a, open('/proc/self/oom_score_adj').read().strip())\n")
        r = subprocess.run([sys.executable, "-c", codigo], cwd=DIR, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        antes, depois = r.stdout.split()
        self.assertEqual(depois, "300")
        self.assertLessEqual(int(antes), 300)


if __name__ == "__main__":
    unittest.main()

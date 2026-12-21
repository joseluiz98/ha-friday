import json, os, tempfile, unittest
from contextlib import redirect_stdout
from io import StringIO

import asr_cache as c


class AsrCacheTest(unittest.TestCase):
    def coleta(self, nomes):
        w = tempfile.mkdtemp(dir=self.root)
        os.makedirs(f"{w}/wav")
        with open(f"{w}/sources.ndjson", "w") as f:
            for nome, path, tam in nomes:
                with open(f"{w}/wav/{nome}", "wb") as a:
                    a.write(b"x" * tam)
                f.write(json.dumps({"name": nome, "path": path, "sat": "sat-0a1b2c"}) + "\n")
        return w

    def rodar(self, w, transcrever):
        with redirect_stdout(StringIO()):
            c.separar(w, self.cache, "medium")
        novos = sorted(os.listdir(f"{w}/novos"))
        with open(f"{w}/transcricoes_novas.ndjson", "w") as f:
            for n in novos[:transcrever]:
                f.write(json.dumps({"arq": n, "palavras": [n]}) + "\n")
        c.juntar(w, self.cache, "medium")
        with open(f"{w}/transcricoes.ndjson") as f:
            return novos, {x["arq"]: x["palavras"] for x in map(json.loads, f)}

    def test_so_o_novo_e_transcrito_mesmo_com_outro_nome_e_depois_de_queda(self):
        self.root = tempfile.mkdtemp()
        self.cache = f"{self.root}/cache"
        w1 = self.coleta([("a.wav", "/p/1.wav", 10), ("b.wav", "/p/2.wav", 20)])
        self.assertEqual(self.rodar(w1, 1)[0], ["a.wav", "b.wav"])  # caiu depois do 1º
        w2 = self.coleta([("outra__a.wav", "/p/1.wav", 10), ("b.wav", "/p/2.wav", 20), ("c.wav", "/p/1.wav", 11)])
        novos, todas = self.rodar(w2, 9)
        self.assertEqual(novos, ["b.wav", "c.wav"])
        self.assertEqual(todas["outra__a.wav"], ["a.wav"])
        self.assertEqual(len(todas), 3)


if __name__ == "__main__":
    unittest.main()

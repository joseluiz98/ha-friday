"""O verificador da palavra sem scikit-learn (plano 2026-12-26, Tarefa 3).

O `.pkl` do verificador é um pipeline do scikit-learn: flatten, StandardScaler e LogisticRegression. Esta cópia guarda
só os quatro arrays (mean, scale, coef, intercept) em `.npz`, e a conta sai em numpy:
    p = sigmoid(((x.reshape(n, -1) - mean) / scale) @ coef + intercept)
`convert` roda em outro processo, com o scikit-learn do programa (nice, 120 s): é ele que lê o pipeline. Quem escuta
só lê o `.npz`, e o treino grava a cópia logo depois de aprender, para o processo que escuta não converter.

Linha de comando: `python3 verifier_math.py convert IN.pkl OUT.npz`. Numpy entra só dentro das funções: o módulo
importa sem ele."""
import glob
import hashlib
import os
import subprocess
import sys

PREFIXO = ".verifier-"       # cópia convertida: .verifier-<16 hex>.npz, uma por conteúdo de .pkl
TEMPO_CONVERSAO_S = 120
_LIMITE_EXPOENTE = 700.0     # exp() de valor grande dá aviso de overflow; a probabilidade já é 0 ou 1 aqui


class LinearVerifier:
    """Mesma interface que o trecho do openWakeWord usa: predict_proba(x)[0][-1] é a nota."""
    classes_ = [0, 1]

    def __init__(self, mean, scale, coef, intercept):
        self.mean, self.scale, self.coef = mean, scale, coef
        self.intercept = float(intercept)

    def predict_proba(self, x):
        import numpy as np
        a = np.asarray(x, dtype=np.float64)
        a = a.reshape(len(a), -1)
        z = ((a - np.asarray(self.mean, dtype=np.float64)) / np.asarray(self.scale, dtype=np.float64)) \
            @ np.asarray(self.coef, dtype=np.float64) + self.intercept
        p = 1.0 / (1.0 + np.exp(np.clip(-z, -_LIMITE_EXPOENTE, _LIMITE_EXPOENTE)))
        return np.stack([1.0 - p, p], axis=1)


def converted_path(pkl_path: str) -> str:
    """A cópia de um .pkl: o nome vem do conteúdo, então um .pkl novo nunca usa uma cópia velha."""
    with open(pkl_path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    return os.path.join(os.path.dirname(os.path.abspath(pkl_path)), f"{PREFIXO}{digest[:16]}.npz")


def _ler(caminho: str) -> LinearVerifier:
    """Lê uma cópia; levanta erro se faltar array, a forma não bater ou houver número que não é finito."""
    import numpy as np
    with np.load(caminho, allow_pickle=False) as z:
        mean, scale, coef, intercept = (z[k] for k in ("mean", "scale", "coef", "intercept"))
    if not (mean.ndim == scale.ndim == coef.ndim == 1 and mean.shape == scale.shape == coef.shape
            and intercept.size == 1):
        raise ValueError("cópia com formas que não batem")
    if not all(np.isfinite(a).all() for a in (mean, scale, coef, intercept)):
        raise ValueError("cópia com número que não é finito")
    return LinearVerifier(mean, scale, coef, float(intercept.reshape(-1)[0]))


def convert(pkl_path: str, npz_path: str) -> None:
    """Converte em outro processo, com o scikit-learn do programa (ver o topo). Levanta erro se falhar."""
    cmd = ["nice", "-n", "10", sys.executable, os.path.abspath(__file__), "convert", pkl_path, npz_path]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=TEMPO_CONVERSAO_S)
    if r.returncode != 0:
        ultima = (r.stderr.strip().splitlines() or ["sem mensagem de erro"])[-1]
        raise RuntimeError(f"conversão do verificador falhou: {ultima}")


def _limpar(pasta: str) -> None:
    """Apaga cópias que não têm mais .pkl na pasta. Nunca levanta: uma falha aqui não derruba o load."""
    try:
        # as cópias são listadas ANTES dos .pkl: uma cópia nova só some se o seu .pkl também não foi visto
        copias = [n for n in os.listdir(pasta) if n.startswith(PREFIXO) and n.endswith(".npz")]
        if not copias:
            return
        # .pkl ocultos também contam: `.verificador-<palavra>-*.pkl` é um aprendizado em andamento
        validas = {converted_path(os.path.join(pasta, n)) for n in os.listdir(pasta) if n.endswith(".pkl")}
        for n in copias:
            caminho = os.path.join(pasta, n)
            if caminho not in validas:
                os.remove(caminho)
    except Exception:  # noqa: BLE001 - limpeza é conforto; o verificador já foi lido
        pass


def load(pkl_path: str, convert=convert) -> LinearVerifier:
    """O verificador do `.pkl`: a cópia se existir e ler bem; senão converte (uma vez) e lê. Levanta erro se nem a
    cópia nova ler (quem chama cai no pickle de hoje)."""
    npz = converted_path(pkl_path)
    try:
        v = _ler(npz)
    except Exception:  # noqa: BLE001 - sem cópia, ou cópia estragada: converte de novo
        convert(pkl_path, npz)
        v = _ler(npz)
    _limpar(os.path.dirname(npz))
    return v


def save(pipeline, npz_path: str) -> None:
    """Grava a cópia de um pipeline do treino. Recusa outro pipeline: o cálculo acima só serve para este formato."""
    import numpy as np
    passos = [est for _, est in pipeline.steps] if hasattr(pipeline, "steps") else []
    if [type(e).__name__ for e in passos] != ["FunctionTransformer", "StandardScaler", "LogisticRegression"]:
        raise ValueError("pipeline com outros passos: o verificador sem scikit-learn não sabe calcular")
    flatten, scaler, lr = passos
    if getattr(flatten.func, "__name__", "") != "flatten_features":
        raise ValueError("primeiro passo não é o flatten do openWakeWord")
    if [int(c) for c in lr.classes_] != [0, 1]:
        raise ValueError("a regressão não tem as classes [0, 1]")
    n = np.asarray(lr.coef_).size
    mean = getattr(scaler, "mean_", None)
    scale = getattr(scaler, "scale_", None)
    mean = np.zeros(n) if mean is None else np.asarray(mean, dtype=np.float64).ravel()
    scale = np.ones(n) if scale is None else np.asarray(scale, dtype=np.float64).ravel()
    pasta = os.path.dirname(os.path.abspath(npz_path))
    fd, tmp = _temporario(pasta)
    try:
        with os.fdopen(fd, "wb") as f:  # arquivo de nome sem o prefixo: não é lido como cópia por outro processo
            np.savez(f, mean=mean, scale=scale, coef=np.asarray(lr.coef_, dtype=np.float64).ravel(),
                     intercept=np.asarray(lr.intercept_, dtype=np.float64).ravel())
        os.replace(tmp, npz_path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _temporario(pasta):
    import tempfile
    return tempfile.mkstemp(dir=pasta, prefix=".tmp-verifier-", suffix=".part")  # modo 0600


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "convert":
        sys.exit("uso: verifier_math.py convert IN.pkl OUT.npz")
    import pickle
    with open(sys.argv[2], "rb") as f:
        save(pickle.load(f), sys.argv[3])

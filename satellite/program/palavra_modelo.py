"""Cria o detector da palavra com ou sem o verificador pessoal (spec 2026-10-15 D12, D13). `fabrica` é o Model do
openWakeWord (injetado: os testes rodam sem ele). Verificador ausente ou quebrado: detector de hoje + um aviso."""
import json, os, pickle

import feature_engine as fe
import oww_light
import verifier_math

MODELO_BASE = "/home/jose/modelos/friday.onnx"


def _extras(cfg):
    return cfg.get("palavras_extras") or []


def _mtime(caminho):
    try:
        return os.stat(caminho).st_mtime_ns
    except OSError:
        return None


ENTRADA_FIXA = 0.2  # Task 11b (dono, 15/12): igual a verificador.ENTRADA_VERIFICADOR (o aprendizado avalia nela)


def entrada_do_verificador(cfg):
    """Nota base a partir da qual o verificador decide: fixa em 0,2 (Task 11b; o `limiar_verificador` gravado é
    ignorado), nunca acima do menor limiar de uma palavra que tem verificador (08/12: palavra em 0,42 e verificador em
    0,5 abriam conversa sem consultá-lo). A entrada é uma só no openWakeWord, por isso vale o menor entre as palavras."""
    limiares = [ENTRADA_FIXA, cfg.get("limiar_palavra") if cfg.get("verificador") else None]
    limiares += [e.get("limiar") for e in _extras(cfg) if e.get("verificador")]
    validos = [x for x in limiares if isinstance(x, (int, float))]
    return min(validos) if validos else None


def ajustar(modelo, cfg):
    """Aplica a entrada no modelo vivo: calibrar o limiar da palavra vale no quadro seguinte, sem recarregar."""
    v = entrada_do_verificador(cfg)
    if v is not None:
        modelo.custom_verifier_threshold = v


def chave(cfg):
    """Muda quando o .pkl é trocado no mesmo caminho (revisão final I2: o 2º cadastro aprovado) ou quando uma
    palavra extra entra, sai ou tem o .onnx trocado (spec 2026-10-24). NÃO inclui `modo` nem `limiar`: trocar o
    modo vale no quadro seguinte, sem recarregar o modelo (sem engasgo de áudio)."""
    v = cfg.get("verificador")
    versao = _mtime(v) if v else None
    extras = tuple(sorted((e["nome"], e["arquivo"], _mtime(e["arquivo"]), e.get("verificador"),
                           _mtime(e["verificador"]) if e.get("verificador") else None) for e in _extras(cfg)))
    return (v, cfg.get("limiar_verificador"), versao, extras)


def carregadas(modelo):
    """Os nomes que o modelo realmente carregou (chave = nome do arquivo sem .onnx)."""
    return set(modelo.models.keys())


def _modelos(cfg, avisar):
    """Friday + extras com arquivo. As `desligada` também carregam: ligar na hora não recarrega nada."""
    caminhos = [MODELO_BASE]
    for e in _extras(cfg):
        if os.path.exists(e["arquivo"]):
            caminhos.append(e["arquivo"])
        else:
            avisar(json.dumps({"palavra_extra_ignorada": e["nome"], "motivo": "arquivo ausente"}))
    return caminhos


def _fabricar(fabrica, cfg, avisar, **kw):
    caminhos = _modelos(cfg, avisar)
    try:
        return fabrica(wakeword_models=caminhos, inference_framework="onnx", **kw)
    except Exception as e:
        if len(caminhos) == 1:
            raise
        avisar(json.dumps({"palavra_extra_ignorada": "todas", "motivo": f"{type(e).__name__}: {e}"}))
        return fabrica(wakeword_models=[MODELO_BASE], inference_framework="onnx", **kw)


def _verificadores_extras(cfg, avisar):
    """02/11: {nome: .pkl} das extras com verificador próprio que existe (o ausente é avisado e fica de fora)."""
    out = {}
    for e in _extras(cfg):
        v = e.get("verificador")
        if not v:
            continue
        if os.path.exists(v) and os.path.exists(e["arquivo"]):
            out[e["nome"]] = v
        else:
            avisar(json.dumps({"verificador_falhou": f"{e['nome']}: arquivo ausente"}))
    return out


def _carregar_pkl(caminho, avisar):
    """O verificador de um .pkl: a cópia sem scikit-learn (verifier_math); se ela falhar, o pickle de hoje, com um
    aviso. O pickle precisa do módulo de verdade, por isso o substituto sai antes (oww_light.restore)."""
    try:
        return verifier_math.load(caminho)
    except Exception as e:
        oww_light.restore()
        avisar(json.dumps({"verificador_sem_copia": f"{os.path.basename(caminho)}: {type(e).__name__}: {e}"}))
        with open(caminho, "rb") as f:
            return pickle.load(f)


def criar(fabrica, cfg, avisar, carregar=None):
    """Devolve (modelo, a Friday tem verificador). O modelo nasce sem verificador; cada um (o da Friday e o de cada
    extra) é carregado por `carregar` e entra num dicionário próprio, que o modelo recebe depois de construído. O
    openWakeWord 0.6 já dá a cada modelo o seu dicionário; atribuir o nosso só é mais simples e não muda nada. Um
    verificador que não carrega é avisado e fica de fora; os outros seguem. O limiar é um só
    (custom_verifier_threshold)."""
    v, lv = cfg.get("verificador"), entrada_do_verificador(cfg)
    carregar = carregar or (lambda caminho: _carregar_pkl(caminho, avisar))
    extras = _verificadores_extras(cfg, avisar)
    kw = {"custom_verifier_threshold": lv} if (v or extras) else {}
    modelo = _fabricar(fabrica, cfg, avisar, **kw)
    verificadores, com = {}, False
    if v:
        try:
            if not os.path.exists(v):
                raise FileNotFoundError(v)
            verificadores["friday"], com = carregar(v), True
        except Exception as e:
            avisar(json.dumps({"verificador_falhou": f"{type(e).__name__}: {e}"}))
    carregadas_ = carregadas(modelo) if extras else set()
    for nome, caminho in extras.items():
        if nome not in carregadas_:
            continue
        try:
            verificadores[nome] = carregar(caminho)
        except Exception as e:
            avisar(json.dumps({"verificador_falhou": f"{nome}: {type(e).__name__}: {e}"}))
    modelo.custom_verifier_models = verificadores  # sempre um dicionário próprio, também quando vazio
    if hasattr(modelo, "preprocessor"):
        avisar(json.dumps({"wake_engine": fe.attach(modelo, avisar)}))
    return modelo, com


class _Espiao:
    """Envolve o verificador: anota cada consulta e a nota dada, e repassa todo o resto ao objeto original."""
    def __init__(self, interno):
        self._interno, self._consultado, self._nota = interno, False, 0.0

    def predict_proba(self, x):
        p = self._interno.predict_proba(x)
        self._consultado, self._nota = True, max(self._nota, float(p[0][-1]))
        return p

    def ler(self):
        r = (self._consultado, self._nota)
        self._consultado, self._nota = False, 0.0
        return r

    def __getattr__(self, nome):
        return getattr(self._interno, nome)


def espiar(modelo):
    """20/10: troca o verificador do modelo por um espião e o devolve (None se o modelo não tem verificador)."""
    v = getattr(modelo, "custom_verifier_models", {}).get("friday")
    if v is None:
        return None
    esp = _Espiao(v)
    modelo.custom_verifier_models["friday"] = esp
    return esp

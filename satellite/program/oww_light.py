"""Tira o scikit-learn do processo que escuta (plano 2026-12-26, Tarefa 3).

openWakeWord 0.6.0 importa `openwakeword.custom_verifier_model` junto com o pacote, e esse módulo importa scikit-learn
e scipy: ~66 MB de memória privada por processo que escuta, só para o verificador, que é uma regressão logística
(verifier_math.py). `install()` põe um substituto vazio no lugar; o openwakeword só usa dele o nome
`train_custom_verifier`, que o programa nunca chama. `restore()` tira o substituto, para o pickle achar o módulo
de verdade (caminho de recuo). Só o processo que escuta chama `install()`; treino_verificador.py roda à parte e usa
o módulo de verdade. Nunca levanta exceção; chamar duas vezes não faz mal."""
import sys
import types

MODULO = "openwakeword.custom_verifier_model"
PACOTE = "openwakeword"
_MARCA = "_oww_light"  # marca do substituto: um módulo de verdade nunca a tem


def _sem_treino(*_args, **_kw):
    raise RuntimeError("treino de verificador indisponível neste processo (oww_light)")


def _e_substituto(modulo) -> bool:
    return getattr(modulo, _MARCA, False) is True


def install() -> None:
    # `not in` e não `is None`: um módulo de verdade já carregado nunca é trocado
    if MODULO not in sys.modules:
        substituto = types.ModuleType(MODULO)
        substituto.train_custom_verifier = _sem_treino
        setattr(substituto, _MARCA, True)
        sys.modules[MODULO] = substituto


def restore() -> None:
    if _e_substituto(sys.modules.get(MODULO)):
        del sys.modules[MODULO]
    pacote = sys.modules.get(PACOTE)
    # se o pacote já foi importado com o substituto, o atributo dele também sai, para o próximo import achar o real
    if _e_substituto(getattr(pacote, "custom_verifier_model", None)):
        del pacote.custom_verifier_model

"""Gravações de respostas de LLM, para testar sem modelo nem rede.

Porque existe: comparar este repositório com o crewAI mostrou uma diferença
que não é de código, é de prática — eles têm **242 cassettes** em
`lib/crewai/tests/cassettes`. Significa que os testes deles exercitam o
caminho real (prompt entra, resposta sai, ferramenta é chamada) sem
depender de haver um modelo instalado ou rede disponível.

Aqui, cada teste de IA dependia de haver GGUF. No CI não há, portanto o
teste do motor via sempre o stub — e um teste que só vê o stub não testa a
IA, testa o stub.

Formato: um JSON por cassette, com o pedido normalizado como chave. Sem
segredos: guarda o prompt e a resposta, nunca a chave.

    CASSETTES_DIR/
      <hash>.json  ->  {"pedido": {...}, "resposta": {...}}

Uso nos testes:

    with cassettes_modo("gravar"):   # grava se não existir
        ...
    with cassettes_modo("reproduzir"):  # falha se não existir
        ...

O modo por omissão é `desligado`: nada muda para quem não pediu.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

DIR_PADRAO = Path(os.environ.get("LLM_CASSETTES_DIR", "backend/tests/cassettes"))

_estado: Dict[str, str] = {"modo": "desligado"}
_estatisticas: Dict[str, int] = {"gravadas": 0, "reproduzidas": 0, "faltaram": 0}


def modo() -> str:
    return os.environ.get("LLM_CASSETTES_MODE", _estado["modo"])


@contextmanager
def cassettes_modo(novo: str) -> Iterator[None]:
    """Muda o modo temporariamente: `gravar`, `reproduzir` ou `desligado`."""
    if novo not in {"gravar", "reproduzir", "desligado"}:
        raise ValueError(f"modo inválido: {novo}")
    anterior = _estado["modo"]
    _estado["modo"] = novo
    try:
        yield
    finally:
        _estado["modo"] = anterior


def estatisticas() -> Dict[str, int]:
    return dict(_estatisticas)


def _chave(pedido: Dict[str, Any]) -> str:
    """Hash estável do que determina a resposta.

    `temperature` e `max_tokens` contam: uma resposta gravada com outra
    temperatura não é a mesma resposta, e usá-la em silêncio daria testes
    que passam por o modelo ter mudado.
    """
    relevante = {
        "prompt": pedido.get("prompt") or "",
        "system": pedido.get("system") or "",
        "temperature": pedido.get("temperature"),
        "max_tokens": pedido.get("max_tokens"),
        "json_mode": bool(pedido.get("json_mode")),
    }
    bruto = json.dumps(relevante, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()[:32]


def _caminho(pedido: Dict[str, Any]) -> Path:
    return Path(DIR_PADRAO) / f"{_chave(pedido)}.json"


def procurar(pedido: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Resposta gravada para este pedido, ou None."""
    ficha = _caminho(pedido)
    if not ficha.is_file():
        return None
    try:
        dados = json.loads(ficha.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    _estatisticas["reproduzidas"] += 1
    return dados.get("resposta")


def gravar(pedido: Dict[str, Any], resposta: Dict[str, Any]) -> Path:
    """Grava uma resposta. Nunca sobrescreve: a primeira é a verdadeira."""
    ficha = _caminho(pedido)
    ficha.parent.mkdir(parents=True, exist_ok=True)
    if not ficha.is_file():
        ficha.write_text(
            json.dumps(
                {
                    "pedido": {
                        k: pedido.get(k)
                        for k in ("prompt", "system", "temperature", "max_tokens", "json_mode")
                    },
                    "resposta": resposta,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        _estatisticas["gravadas"] += 1
    return ficha


def interceptar(pedido: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Ponto único: devolve a resposta gravada, se o modo permitir.

    Chamado pelo `llm_router` antes de tentar qualquer provider. Em
    `reproduzir`, uma cassette em falta é erro — não se cai para o stub sem
    avisar, porque isso é exactamente a mentira que estas gravações existem
    para evitar.
    """
    modo_actual = modo()
    if modo_actual == "desligado":
        return None
    resposta = procurar(pedido)
    if resposta is not None:
        return resposta
    if modo_actual == "reproduzir":
        _estatisticas["faltaram"] += 1
        raise LookupError(
            f"cassette em falta para {_chave(pedido)}; "
            f"correr com LLM_CASSETTES_MODE=gravar para a criar"
        )
    return None

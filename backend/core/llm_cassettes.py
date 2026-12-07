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

DEFEITO CORRIGIDO (auditoria de 2026-12-07): o `DIR_PADRAO` era
`backend/tests/cassettes` também em produção, e o default do `settings` era
`auto` — que lê e grava. Resultado medido no ramo `state/vault`: o ciclo
autónomo em produção criou um smoke test com a ideia
«Proposta de Smoke Test para demanda com preço de $150», que é uma resposta
gravada por um teste e guardada em `backend/tests/cassettes/`. Duas coisas
erradas ao mesmo tempo:

  · produção a ler fixtures de teste — camadas confundidas;
  · produção a GRAVAR em `backend/tests/` — num runner isso é descartado e o
    trabalho do modelo perde-se; pior, um teste posterior pode passar por
    causa de uma gravação feita em produção, não por a lógica estar certa.

Agora: ou há `LLM_CASSETTES_DIR` explícito, ou não há directório nenhum (e o
modo `auto` degrada para «não lê nem grava») — nunca se adivinha o caminho de
outra camada. E o default do modo passou a `desligado`; `auto` tem de ser
pedido.
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional

#: Directório das gravações. `None` = não configurado, e nesse caso o cache
#: fica inerte (ver `_caminho`). Nunca aponta para `backend/tests/` por
#: omissão: fixtures de teste não são dados de produção.
DIR_PADRAO = (
    Path(os.environ["LLM_CASSETTES_DIR"]) if os.environ.get("LLM_CASSETTES_DIR") else None
)

#: `None` = ninguém forçou um modo; ver `modo()`.
#: Era `"desligado"` e isso tornava «desligado» indistinguível de «não
#: definido» — o `cassettes_modo("desligado")` dos testes era ignorado e o
#: modo caía para o setting (`auto`). Apanhado por
#: `test_modo_desligado_nao_le`.
_estado: Dict[str, Optional[str]] = {"modo": None}
_estatisticas: Dict[str, int] = {"gravadas": 0, "reproduzidas": 0, "faltaram": 0}


def modo() -> str:
    """O modo em vigor.

    Prioridade: o `cassettes_modo()` explícito (usado nos testes) > a variável
    de ambiente > o valor de `settings`. A variável vem antes do setting para
    os testes poderem forçar sem tocar no objecto global de configuração.

    O `_estado` começa em `"desligado"`, e o default do settings é `"auto"` —
    portanto sem nada configurado o comportamento é o `auto`: usa a gravação
    se existir e grava se não existir. Isso é intencional e está explicado em
    `settings.llm_cassettes_mode`.
    """
    if _estado["modo"] is not None:
        return _estado["modo"]
    do_ambiente = os.environ.get("LLM_CASSETTES_MODE", "").strip()
    if do_ambiente:
        return do_ambiente
    try:
        from ..config.settings import settings

        return str(getattr(settings, "llm_cassettes_mode", "desligado") or "desligado")
    except Exception:
        return "desligado"


@contextmanager
def cassettes_modo(novo: str) -> Iterator[None]:
    """Muda o modo temporariamente.

    `gravar`      — usa o que existe, grava o que não existe
    `reproduzir`  — usa o que existe, falha alto se faltar
    `auto`        — igual a `gravar`, mas nunca falha (ver `interceptar`)
    `desligado`   — ignora as gravações
    """
    if novo not in {"gravar", "reproduzir", "auto", "desligado"}:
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


def _caminho(pedido: Dict[str, Any]) -> Optional[Path]:
    """Caminho da gravação, ou None se não há directório configurado.

    Sem directório não se lê nem se grava: é o estado honesto. Antes assumia-se
    `backend/tests/cassettes`, o que fazia a produção servir-se de fixtures.
    """
    if DIR_PADRAO is None:
        return None
    return Path(DIR_PADRAO) / f"{_chave(pedido)}.json"


def procurar(pedido: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Resposta gravada para este pedido, ou None."""
    ficha = _caminho(pedido)
    if ficha is None or not ficha.is_file():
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
    if ficha is None:
        # Sem directório configurado não se grava. Devolver um caminho que não
        # existe é mais honesto do que inventar um: quem chamar `gravar` e
        # olhar para o resultado vê que não há ficha.
        return Path(os.devnull)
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


def deve_gravar() -> bool:
    """O modo actual grava respostas novas?

    `auto` grava e nunca falha — existe por causa do limite da pollinations
    (1 resposta a cada 45 segundos por IP). Sem isto, cada pedido igual paga
    o limite outra vez; com isto, o segundo pedido igual é servido do disco
    em milissegundos e o limite fica para o que é novo.

    O preço honesto: uma resposta gravada é um instantâneo. Se o modelo
    mudasse de comportamento, o cache não saberia. Numa empresa de conteúdo
    isso é aceitável — o mesmo prompt duas vezes deve dar a mesma coisa — e
    o cache é por hash do prompt completo, nunca por semelhança.
    """
    return modo() in {"gravar", "auto"}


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

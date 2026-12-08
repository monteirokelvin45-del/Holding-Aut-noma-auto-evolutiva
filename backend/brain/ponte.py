"""Ponte entre o cérebro novo e os chamadores que falam o protocolo antigo.

## O problema real desta fase

A Fase 4 do blueprint pede «migrar os chamadores do router legado para o brain,
com o legado como rede de segurança». Há nove sítios que fazem
``llm_router.complete(...)`` / ``llm_router.complete_json(...)`` e lêem
``LLMResponse`` (``.is_llm``, ``.usage``, ``.fallback_chain``, ``.blocked``, …).

Podia reescrever os nove. Seria um diff de centenas de linhas em código com
testes a passar, para trocar uma chamada por outra, e cada um desses sítios
teria de aprender a lidar com um tipo de resposta diferente. Um erro num deles
não aparece no CI: aparece num ciclo de produção que produz uma peça vazia.

A alternativa é esta: **um adaptador que fala o protocolo antigo por fora e usa
o cérebro novo por dentro**. Os nove chamadores não mudam uma linha. A migração
passa a ser uma decisão de configuração (``LLM_COMPLETAR_PELO_BRAIN``) e não
uma reescrita — o que também torna a reversão trivial, que é o que «o legado
como rede de segurança» quer dizer na prática.

## O que a ponte preserva (e não é pouco)

* **O escudo de prompt.** ``LLMRequest.build_prompt()`` embrulha conteúdo
  externo com ``prompt_shield.wrap_untrusted``. O ``BrainRequest`` não tem
  esse conceito. A ponte chama ``build_prompt()`` — ou seja, o conteúdo que
  veio da web continua a passar pelo filtro de injecção. Se a ponte
  construísse o prompt à mão, a migração **removeria uma protecção em
  silêncio**, e é exactamente o tipo de regressão que ninguém nota até ser
  tarde.
* **A instrução de JSON.** ``json_mode`` acrescenta «Responde APENAS com um
  objecto JSON válido» ao prompt. O ``BrainRequest`` não tem ``json_mode``;
  em vez de o inventar lá, a ponte usa o mesmo ``build_prompt()`` que já o
  faz.
* **A ancoragem factual.** O legado aplica ``grounding.ancorar(system)`` a
  todas as chamadas; a ponte também. Sem isso, migrar um esquadrão removeria
  em silêncio a protecção contra factos inventados sobre Moçambique.
* **O tipo de resposta.** ``BrainResponse`` é convertido em ``LLMResponse``
  com ``usage`` estimado e a cadeia de failover traduzida. Nada no chamador
  precisa de saber que houve um cérebro pelo meio.

## O que a ponte NÃO faz (e é deliberado)

* **Não faz failover do brain para o legado.** Se o brain falhar a meio,
  ``complete()`` nunca levanta — devolve o motor local marcado
  ``is_llm=False``, que é o contrato documentado do ``BrainRouter``. Ir
  *outra vez* ao legado seria fazer duas tentativas completas de rede por
  pedido e duplicar o custo de latência num ciclo que já tem prazo. A rede de
  segurança existe **ao nível da configuração**: desligar
  ``LLM_COMPLETAR_PELO_BRAIN`` devolve o tráfego ao legado, e é isso que os
  sete dias de observação servem para decidir.
* **Não esconde que caiu no local.** ``is_llm`` é propagado tal como o brain
  o reporta. Um chamador que verifica ``response.is_llm`` continua a
  distinguir um modelo de verdade de uma resposta heurística.

## Estado: opt-in

Por omissão a flag está **desligada**. Ligar isto no mesmo PR que o escreve
seria trocar o cérebro de produção sem uma única medição. O caminho é: correr
ciclos com a flag ligada, comparar ``brain_calls.jsonl`` com o registo do
legado, e só então tornar a ponte o caminho por omissão.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace as _replace
from typing import Any, Dict, Iterable, Optional, Tuple

from ..core.logger import get_logger

log = get_logger("brain.ponte")

__all__ = [
    "completar_pelo_brain",
    "completar_json_pelo_brain",
    "brain_ativo",
    "FLAG",
]

#: Nome da variável de ambiente que liga a ponte.
FLAG = "LLM_COMPLETAR_PELO_BRAIN"

_VERDADEIROS = {"1", "true", "yes", "sim", "on"}


def brain_ativo() -> bool:
    """A ponte está ligada?

    Lida do ambiente a cada chamada, e não uma vez no import: assim um teste
    (ou um operador com ``export``) pode mudar a decisão sem recarregar o
    processo, e uma variável mal escrita nunca fica congelada para sempre.
    """
    return os.environ.get(FLAG, "").strip().lower() in _VERDADEIROS


def _traduzir_resposta(resposta: Any, pedido: Any) -> Any:
    """``BrainResponse`` -> ``LLMResponse``, preservando o que os chamadores lêem.

    Importa-se o ``LLMResponse`` aqui dentro e não no topo do módulo de
    propósito: o ``llm_router`` importa este módulo, e um import no topo
    criaria um ciclo que o Python resolve de forma imprevisível conforme a
    ordem de arranque.
    """
    from ..core.llm_router import LLMResponse, TokenUsage

    texto = getattr(resposta, "text", "") or ""
    prompt_tokens = int(getattr(resposta, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(resposta, "completion_tokens", 0) or 0)
    total = int(getattr(resposta, "total_tokens", 0) or 0)
    if total == 0:
        total = prompt_tokens + completion_tokens
    if total == 0:
        # O brain pode não devolver contagem (provedores diferentes). Estimar é
        # melhor do que zero: há painéis e limites que dividem por este número.
        usage = TokenUsage.from_texts(getattr(pedido, "prompt", ""), texto)
    else:
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total,
        )

    return LLMResponse(
        text=texto,
        provider=str(getattr(resposta, "provider", "brain")),
        model=str(getattr(resposta, "model", "")),
        usage=usage,
        # O brain é $0 por desenho (keyless/free/local); o custo é declarado e
        # não estimado por tabela de preços que ninguém mantém.
        cost_usd=0.0,
        latency_ms=int(getattr(resposta, "latency_ms", 0) or 0),
        is_llm=bool(getattr(resposta, "is_llm", True)),
        fallback_chain=list(getattr(resposta, "fallback_chain", []) or []),
        # O brain nunca devolve `blocked`: o escudo corre antes, no
        # `build_prompt()`. Se um dia o brain passar a bloquear, este campo
        # tem de ser lido dele — não se inventa aqui um False que esconda um
        # bloqueio.
        blocked=False,
    )


def _pedido_para_brain(pedido: Any, prompt: str, sistema: str = "") -> Any:
    """``LLMRequest`` -> ``BrainRequest``.

    ``task`` é traduzido para o vocabulário do brain. O legado usa nomes como
    ``general``, ``dspy`` ou ``copy``; o brain decide o tier por
    ``fast``/``reasoning``. Um ``task`` desconhecido cai em ``fast``, que é a
    escolha conservadora: prefere keyless e não gasta um free tier que pode
    ter quota mensal.
    """
    from .router import BrainRequest

    return BrainRequest(
        prompt=prompt,
        system=sistema or (getattr(pedido, "system", "") or ""),
        task=_tarefa_equivalente(str(getattr(pedido, "task", "") or "")),
        max_tokens=int(getattr(pedido, "max_tokens", 512) or 512),
        temperature=float(getattr(pedido, "temperature", 0.4) or 0.4),
        agent_id=str(getattr(pedido, "agent_id", "system") or "system"),
    )


#: Tarefas do legado que, no brain, devem preferir free tiers (raciocínio).
_TAREFAS_DE_RAZAO = {
    "reasoning",
    "analysis",
    "code",
    "strategy",
    "accounting",
    "legal",
    "eval",
    "dspy",
    "validation",
    "critique",
}


def _tarefa_equivalente(tarefa: str) -> str:
    return "reasoning" if tarefa.strip().lower() in _TAREFAS_DE_RAZAO else "fast"


def completar_pelo_brain(pedido: Any) -> Any:
    """Executa ``LLMRequest`` pelo cérebro e devolve ``LLMResponse``."""
    from ..core import grounding
    from .router import get_brain_router

    # `build_prompt()` e não `pedido.prompt`: é o que mantém o escudo de
    # conteúdo externo e a instrução de JSON. Ver o docstring do módulo.
    prompt, sistema = pedido.build_prompt()

    # A ancoragem factual do legado passa a valer também aqui.
    #
    # O `LLMRouter.complete` aplica `grounding.ancorar(system)` porque um
    # modelo pequeno inventa factos de Moçambique quando não os tem à frente
    # (medido: «a moeda é o moeda nacional», pagamentos «Paytm»). Se a ponte
    # não a aplicasse, migrar um esquadrão para o brain **removeria** essa
    # protecção — o tipo de regressão que só aparece num post publicado com um
    # erro factual lá dentro.
    sistema = grounding.ancorar(sistema)

    resposta = get_brain_router().complete(
        _pedido_para_brain(pedido, prompt, sistema)
    )
    traduzida = _traduzir_resposta(resposta, pedido)
    log.info(
        "ponte brain: %s/%s is_llm=%s %d ms",
        traduzida.provider,
        traduzida.model or "-",
        traduzida.is_llm,
        traduzida.latency_ms,
    )
    return traduzida


def completar_json_pelo_brain(
    pedido: Any,
    *,
    required_keys: Optional[Iterable[str]] = None,
) -> Tuple[Dict[str, Any], Any]:
    """Equivalente a ``llm_router.complete_json`` mas pelo cérebro.

    Repete a lógica que o legado já tinha, e não a inventa de novo:

    1. força ``json_mode`` no pedido (o ``build_prompt`` acrescenta a
       instrução);
    2. extrai o primeiro objecto ``{...}`` do texto;
    3. se não houver JSON e a resposta for de um modelo, repete uma vez em
       modo estrito (``temperature`` baixa, instrução explícita);
    4. se continuar a não haver, preenche o esquema com o motor local — nunca
       devolve um ``{}`` que faça o chamador pensar que teve dados.

    O passo 4 é o que impede o defeito mais caro desta migração: um chamador
    que recebe ``{}`` trata-o como «o modelo não teve nada a dizer» e o ciclo
    segue com uma decisão vazia em vez de cair para o heurístico.
    """
    from ..core.llm_router import _extract_json_object, llm_router

    pedido.json_mode = True
    if required_keys and not (getattr(pedido, "json_schema", None) or {}).get("properties"):
        pedido.json_schema = {
            "type": "object",
            "properties": {chave: {"type": "string"} for chave in required_keys},
        }

    resposta = completar_pelo_brain(pedido)
    extraido = _extract_json_object(resposta.text)

    if extraido is None and resposta.is_llm:
        log.warning(
            "ponte brain: %s devolveu texto não-JSON; a repetir em modo estrito.",
            resposta.provider,
        )
        estrito = _replace(
            pedido,
            prompt=pedido.prompt + "\n\nResponde SÓ com JSON, sem markdown.",
            temperature=0.1,
            json_mode=True,
        )
        segunda = completar_pelo_brain(estrito)
        extraido = _extract_json_object(segunda.text)
        if extraido is not None:
            resposta = segunda

    if extraido is None:
        # Motor local determinístico. Não se marca `is_llm=True`: o chamador
        # tem de saber que o JSON veio de uma regra e não de um modelo.
        preenchido = llm_router.local_engine.fill_schema(
            getattr(pedido, "prompt", ""), getattr(pedido, "json_schema", None)
        )
        extraido = preenchido
        resposta = _replace(
            resposta,
            text=json.dumps(preenchido, ensure_ascii=False),
            is_llm=False,
        )

    return extraido, resposta

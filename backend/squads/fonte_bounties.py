"""Fonte `github_bounties`: trabalho por que alguém **já declarou** que paga.

## Porque esta fonte existe

O Scout lia repositórios em alta e chamava-lhes oportunidades. O portão 1
(«dor / gasto existente») chumbava-os todos, e com razão: estrelas não são
dinheiro. O resultado medido era **8 sinais encontrados, 0 viáveis, 0 propostas**
— e um ciclo que nunca produz.

Um *bounty* é o contrário: alguém abriu uma issue com uma etiqueta de
recompensa e (na maioria dos casos) um valor no corpo. O gasto não é inferido,
é declarado. É a única fonte ao alcance deste projecto em que o portão 1 pode
dar pontuação com base num facto, não numa inferência.

## O que esta fonte NÃO faz

- **Não garante que o prémio é real.** Qualquer pessoa pode escrever
  «$500» no corpo de uma issue. O valor é extraído do texto e apresentado como
  *declarado*, com `valor_declarado_usd` e `proveniencia_valor`; quem decidir
  avançar tem de confirmar junto do repositório.
- **Não promete que o trabalho encaixa.** A pontuação dos restantes portões é
  feita pelo mesmo `_score_demand`/portões que já existem.
- **Não usa LLM.** É `urllib` + a API de pesquisa do GitHub (autenticada com o
  token que já existe no workflow, se houver).

## API

`GET /search/issues?q=label:bounty+state:open+is:issue` — a mesma API que o
`_fetch_github_trending` já usa, com os mesmos limites (30 pedidos/minuto
autenticado, 10 não autenticado).

Licença: nenhuma dependência nova. Só a biblioteca padrão.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from ..config.settings import settings

#: Etiquetas que, na prática, marcam trabalho pago. `bounty` é a mais comum;
#: `💎 Bounty` é o rótulo do Gitcoin e `reward` aparece em vários repositórios.
ETIQUETAS_DE_RECOMPENSA = ("bounty", "bounties", "reward", "💎 bounty", "paid")

#: Valores abaixo disto são, quase sempre, ruído: um comentário a dizer «$5»,
#: um exemplo de código, um preço de outra coisa. Um prémio de programação por
#: menos de $20 não paga o trabalho de o reclamar.
VALOR_MINIMO_USD = 20.0

#: Tecto de sanidade. Acima disto é provavelmente um número de outro contexto
#: (um salário anual, um orçamento de projecto), não o prémio desta issue.
VALOR_MAXIMO_USD = 50_000.0

#: Um valor monetário isolado. As três negações à esquerda são o que impede
#: `[0.034568]` de ser lido como `$34.568`:
#:   `(?<![\d.])`  não pode haver dígito ou ponto antes (evita 0.034568)
#:   `(?<![A-Za-z])` não pode haver letra antes (evita v1.2, e12)
#: E o número tem de ter no máximo 3 dígitos no fim — um decimal de 6 casas é
#: um preço de cripto, não um prémio.
_PADRAO_VALOR = re.compile(
    r"(?<![\d.A-Za-z])(?:US)?\$\s?([0-9]{1,3}(?:[,.][0-9]{3})*(?:\.[0-9]{1,2})?|[0-9]{1,6})"
    r"(?![0-9])"
    r"|(?<![\d.A-Za-z])([0-9]{1,3}(?:[,.][0-9]{3})*(?:\.[0-9]{1,2})?)\s*(?:USD|usd)\b"
)


def extrair_valor_usd(texto: str) -> Tuple[Optional[float], str]:
    """Extrai o primeiro valor monetário plausível e diz de onde veio.

    Devolve `(valor, proveniencia)`. `proveniencia` é `"corpo_da_issue"` quando
    o valor foi lido do texto, e `""` quando não havia valor — nunca
    `"estimado"`, porque uma estimativa apresentada como facto é exactamente o
    que este projecto recusa fazer.

    O primeiro valor encontrado é usado de propósito: os corpos de bounty
    costumam começar por «Bounty: $X» e só depois discutem detalhes.
    """
    if not texto:
        return None, ""
    for achado in _PADRAO_VALOR.finditer(texto):
        bruto = achado.group(1) or achado.group(2) or ""
        # Remover separadores de milhares: 1,500 e 1.500 são ambos 1500.
        limpo = bruto.replace(",", "").rstrip(".")
        try:
            valor = float(limpo)
        except ValueError:
            continue
        # Um valor imediatamente antes de `]` ou entre `[...]` é metadado
        # (`[299$] [0.034568]`), não uma oferta em dólares.
        inicio, fim = achado.span()
        envolvente = texto[max(0, inicio - 1) : inicio] + texto[fim : fim + 1]
        if "[" in envolvente and "]" in envolvente:
            continue
        if VALOR_MINIMO_USD <= valor <= VALOR_MAXIMO_USD:
            return valor, "corpo_da_issue"
    return None, ""


def _recompensa_das_etiquetas(etiquetas: List[Dict[str, Any]]) -> Optional[float]:
    """Procura o valor na própria etiqueta — alguns repos usam `bounty $200`."""
    for etiqueta in etiquetas or []:
        nome = str(etiqueta.get("name") or "")
        if any(marca in nome.lower() for marca in ETIQUETAS_DE_RECOMPENSA):
            valor, origem = extrair_valor_usd(nome)
            if valor and origem:
                return valor
    return None


def pagar_por_trabalho(limite: int = 10) -> Dict[str, Any]:
    """Consulta a API de pesquisa do GitHub por issues com recompensa aberta.

    Devolve `{"ok", "itens", "consulta", "motivo"}` — nunca levanta. Uma fonte
    que derruba o ciclo por falta de rede é pior do que uma fonte que reporta
    «não consegui».
    """
    from .scout_hunter import _http_get_json  # import tardio: evita ciclo

    # `sort=comments` e não `created`: medido, `created` devolve uma amostra
    # instável (3 valores numa chamada, 0 na seguinte) porque há repositórios a
    # abrir dezenas de bounties automáticos por hora que empurram tudo o resto
    # para fora da página 1. Os bounties com comentários são os que têm
    # discussão — e discussão é sinal de que alguém está a acompanhar o prémio.
    consulta = "label:bounty state:open is:issue"
    url = (
        "https://api.github.com/search/issues?q="
        + urllib.parse.quote(consulta)
        + f"&sort=comments&order=desc&per_page={max(1, min(int(limite), 50))}"
    )
    cabecalhos = {"Accept": "application/vnd.github+json"}
    if settings.github_token:
        cabecalhos["Authorization"] = f"Bearer {settings.github_token}"

    estado, corpo = _http_get_json(url, headers=cabecalhos)
    if estado != 200 or not isinstance(corpo, dict):
        return {
            "ok": False,
            "itens": [],
            "consulta": consulta,
            "motivo": f"api do github respondeu {estado}",
        }

    itens: List[Dict[str, Any]] = []
    sem_valor = 0
    for issue in corpo.get("items", []) or []:
        etiquetas = issue.get("labels") or []
        if not any(
            any(marca in str(e.get("name", "")).lower() for marca in ETIQUETAS_DE_RECOMPENSA)
            for e in etiquetas
        ):
            continue

        valor = _recompensa_das_etiquetas(etiquetas)
        proveniencia = "nome_da_etiqueta" if valor else ""
        if valor is None:
            valor, proveniencia = extrair_valor_usd(issue.get("body") or "")
        if valor is None:
            # Sem valor declarado continua a ser sinal de procura, mas não é
            # «gasto existente» quantificado. Conta-se e diz-se.
            sem_valor += 1
            continue

        repo = str(issue.get("repository_url") or "").rsplit("/repos/", 1)[-1]
        itens.append(
            {
                "titulo": str(issue.get("title") or "")[:180],
                "url": str(issue.get("html_url") or ""),
                "repo": repo,
                "valor_declarado_usd": round(float(valor), 2),
                "proveniencia_valor": proveniencia,
                "comentarios": int(issue.get("comments") or 0),
                "criado_em": str(issue.get("created_at") or ""),
                "etiquetas": [str(e.get("name")) for e in etiquetas][:6],
            }
        )

    itens.sort(key=lambda i: i["valor_declarado_usd"], reverse=True)
    return {
        "ok": True,
        "itens": itens,
        "consulta": consulta,
        "total_com_recompensa": int(corpo.get("total_count") or 0),
        "sem_valor_declarado": sem_valor,
        "motivo": (
            f"{len(itens)} com valor declarado; {sem_valor} sem valor no corpo"
            if itens
            else "nenhuma issue com valor declarado nesta amostra"
        ),
    }

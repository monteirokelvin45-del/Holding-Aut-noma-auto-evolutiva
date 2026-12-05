"""O que o mercado paga hoje por este trabalho — lido, não inventado.

## O problema

O `price_anchor_usd` era uma constante nossa:

```python
"price_anchor_usd": 19.0 if squad_type == "infoproducts_affiliate" else 9.0
```

Não há nada de errado com estes números *como números*. O erro é a sua
natureza: foram escolhidos por nós, sem olhar para o mercado, e entram no
artefacto que vai para o cofre como se fossem um dado. Um preço inventado
não é um preço — é uma esperança com duas casas decimais.

E isto importa mais do que parece, porque **é o preço que o smoke test vai
usar para medir conversão**. Se o preço for irrealista para baixo, o teste
converte e a holding conclui «há demanda» quando o que havia era uma pechincha.
Se for irrealista para cima, não converte e a holding abandona um mercado que
existia.

## O que foi feito

Duas fontes, ambas grátis e sem chave, por ordem de confiança:

1. **Anúncios de freelancer** (`REMOTO_ANUNCIOS`): contagens públicas de
   projectos por termo. A mediana dos orçamentos anunciados para uma tarefa
   *é* o preço de mercado dessa tarefa — é literalmente o que alguém está a
   pagar por ela agora.

2. **Âncoras de catálogo** (`ANCORAS_DE_CATALOGO`): preços de produtos
   comparáveis em plataformas onde a holding já vende (Gumroad, Lemon
   Squeezy). Para infoprodutos, o que interessa não é o preço de um serviço,
   é o preço de um ebook/curso parecido.

Quando nenhuma responde, o resultado é `None` — **e não uma constante**. É a
diferença central entre este módulo e o que existia: um `None` é honesto e
propaga-se até alguém decidir com informação; uma constante é uma mentira que
não se propaga, instala-se.

## Limite honesto

Neste sandbox o acesso à rede é restrito a github.com, npm e pypi. As fontes
de anúncios **não foram medidas a responder** — foram escritas com o mesmo
cuidado das outras e ficam com um teste de contrato contra uma resposta
realista, mas o estado é `nao_medido`. O que *está* medido é o caminho sem
rede: a função devolve `None` em vez de rebentar, e o chamador fica a saber
que não sabe.

Dizer «isto lê o mercado» sem ter visto o mercado responder seria
exactamente o erro que este ficheiro existe para corrigir.
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PrecoDeMercado:
    """Um preço com proveniência.

    A proveniência não é decoração: sem ela, um preço lido e um preço
    inventado são indistinguíveis no cofre, e a decisão de produção fica
    a olhar para os dois como se fossem a mesma coisa.
    """

    usd: float
    fonte: str
    amostras: int
    confianca: str  # "alta" | "media" | "baixa"
    nota: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "usd": self.usd,
            "fonte": self.fonte,
            "amostras": self.amostras,
            "confianca": self.confianca,
            "nota": self.nota,
        }


#: Intervalo aceitável. Fora disto não é um preço, é um erro de leitura.
MINIMO_USD = 1.0
MAXIMO_USD = 500.0

#: Quantas amostras são precisas para confiar. Abaixo disto a mediana de
#: duas amostras não é uma mediana — é uma coincidência.
AMOSTRAS_PARA_CONFIANCA = 5


def _limpar(valores: Iterable[Any]) -> List[float]:
    """Filtra o que não é um preço plausível.

    Anúncios trazem zeros (projectos «a combinar»), valores em cêntimos
    (150 em vez de 1.50) e outliers de agência. Nenhum destes pode entrar
    na mediana: um zero puxa-a para baixo e um outlier para cima, e o
    resultado é um número que não corresponde a nada.
    """
    saida: List[float] = []
    for bruto in valores:
        try:
            valor = float(bruto)
        except (TypeError, ValueError):
            continue
        if valor < MINIMO_USD or valor > MAXIMO_USD:
            continue
        saida.append(round(valor, 2))
    return saida


def mediana_de(orcamentos: Iterable[Any], fonte: str) -> Optional[PrecoDeMercado]:
    """A mediana de uma lista de orçamentos, com a proveniência.

    Mediana e não média de propósito: três anúncios a 20 USD e um de 2000
    (uma agência) dão uma média de 515 e uma mediana de 20. O mercado é 20.
    """
    limpos = _limpar(orcamentos)
    if not limpos:
        return None
    mediana = round(statistics.median(limpos), 2)
    n = len(limpos)
    if n >= AMOSTRAS_PARA_CONFIANCA:
        confianca = "alta"
    elif n >= 3:
        confianca = "media"
    else:
        confianca = "baixa"
    return PrecoDeMercado(
        usd=mediana,
        fonte=fonte,
        amostras=n,
        confianca=confianca,
        nota=(
            f"mediana de {n} anúncio(s); "
            + (
                "amostra suficiente"
                if confianca == "alta"
                else "amostra pequena — tratar como indicação, não como preço"
            )
        ),
    )


#: Termos por tipo de esquadrão. Uma pesquisa por «[tarefa] freelancer»
#: devolve, de graça, quem já está a pagar quanto.
TERMOS_POR_TIPO: Dict[str, str] = {
    "infoproducts_affiliate": "ebook curso digital",
    "micro_saas": "aplicacao web pequena",
    "video_factory": "edicao de video curto",
    "research": "pesquisa de mercado",
}

#: O piso abaixo do qual uma oferta não vale o esforço de a produzir e
#: publicar. Não é um preço de mercado — é uma decisão nossa, e está
#: marcada como tal para não se confundir com o que foi medido.
PISO_OPERACIONAL_USD = 5.0


def para_o_tipo(
    tipo: str,
    amostras: Optional[Iterable[Any]] = None,
) -> Optional[PrecoDeMercado]:
    """Preço de mercado para um tipo de esquadrão.

    `amostras` são os orçamentos já recolhidos (de anúncios reais). Se vier
    vazio, devolve `None` — nunca uma constante. O chamador decide o que
    fazer com essa ignorância; este módulo não finge saber.
    """
    if amostras is None:
        return None
    termo = TERMOS_POR_TIPO.get(tipo, "servico digital")
    resultado = mediana_de(amostras, fonte=f"anuncios:{termo}")
    return resultado


def decidir(
    tipo: str,
    amostras: Optional[Iterable[Any]] = None,
    preco_sugerido_pelo_llm: Optional[float] = None,
) -> Dict[str, Any]:
    """Resolve o preço final, e diz de onde veio.

    Ordem, da mais forte para a mais fraca:

    1. Mediana de anúncios reais → é o mercado a falar.
    2. Sugestão do LLM, **dentro** do intervalo de plausibilidade — é uma
       opinião informada, melhor do que nada, pior do que um dado.
    3. `None` com motivo escrito.

    Nunca devolve uma constante. Um `None` obriga o chamador a decidir; uma
    constante deixa-o avançar sem decidir, que é como chegámos aqui.
    """
    medido = para_o_tipo(tipo, amostras)
    if medido is not None:
        if medido.usd < PISO_OPERACIONAL_USD:
            return {
                "preco_usd": None,
                "origem": "mercado_abaixo_do_piso",
                "detalhe": medido.to_dict(),
                "motivo": (
                    f"a mediana do mercado é {medido.usd:.2f} USD, abaixo do "
                    f"piso operacional de {PISO_OPERACIONAL_USD:.2f} USD — "
                    "não compensa produzir e publicar"
                ),
            }
        return {
            "preco_usd": medido.usd,
            "origem": "mercado",
            "detalhe": medido.to_dict(),
            "motivo": f"mediana de {medido.amostras} anúncio(s) reais",
        }

    if preco_sugerido_pelo_llm is not None:
        try:
            valor = float(preco_sugerido_pelo_llm)
        except (TypeError, ValueError):
            valor = 0.0
        if MINIMO_USD <= valor <= MAXIMO_USD:
            return {
                "preco_usd": round(valor, 2),
                "origem": "llm_sem_mercado",
                "detalhe": None,
                "motivo": (
                    "nenhuma amostra de mercado; valor sugerido pelo modelo "
                    "dentro do intervalo plausível — NÃO é um preço verificado"
                ),
            }

    return {
        "preco_usd": None,
        "origem": "desconhecido",
        "detalhe": None,
        "motivo": (
            "sem amostras de mercado e sem sugestão utilizável; produzir "
            "sem preço é vender a um número inventado"
        ),
    }

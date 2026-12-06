"""Detecta se um texto está em português — e se está em inglês.

Porque isto existe
------------------
O system prompt de todos os esquadrões diz «escreves em português de
Moçambique». Medido com o Qwen3-0.6B local: **não chega**. Com um sinal em
inglês na entrada («[BOUNTY $200] WORKFLOW: n8n + Claude Code — automated
weekly dev summaries»), o modelo devolveu:

    idea: Validate the effectiveness of n8n and Claude Code in weekly dev
          summaries through a $200...
    hypothesis: 3-7 days to validate the product's weekly dev summary...

Uma proposta em inglês a entrar no cofre financeiro de uma holding moçambicana
é um defeito, não um detalhe de estilo. E não se corrige pedindo com mais
insistência a um modelo de 0,6B: corrige-se **verificando**.

O que isto NÃO é
----------------
Não é detecção de língua a sério (não há `langdetect` nem `fasttext` aqui, e
não se acrescenta dependência para isto). É um teste de evidência: procura
palavras funcionais que só existem numa das línguas. Para textos de uma a três
frases — que é o formato de uma proposta — a evidência é suficiente e o erro
possível é conservador: na dúvida, devolve `desconhecido`, e o chamador decide
o que fazer com a dúvida em vez de fingir certeza.

A regra de decisão
------------------
Contam-se as ocorrências de marcadores de cada língua. Só se declara uma
língua quando ganha por margem clara; caso contrário `desconhecido`. Um texto
curto («OK», «$150») é `desconhecido`, e isso está correcto.
"""

from __future__ import annotations

import re
from typing import Iterable

# Palavras funcionais. Não são vocabulário temático: são as que aparecem em
# qualquer frase e denunciam a língua. Incluem-se formas moçambicanas e
# brasileiras para não marcar português correcto como estrangeiro.
MARCADORES_PT = frozenset(
    """
    a ao aos as com como da das de do dos e em entre era essa esse esta este
    eu foi há isso isto já mais mas me mesmo meu na nas não no nos nós num
    numa o os ou para pela pelas pelo pelos por qual quando que quem se sem
    ser seu sua são só também tem tenho ter teu tu um uma umas uns vai vamos
    você vocês é está estão será serão pode podem deve devem fazer feito
    ainda depois antes sobre muito pouco cada onde porque assim
    """.split()
)

MARCADORES_EN = frozenset(
    """
    the a an and or but with without for from to in on at by of as is are was
    were be been being this that these those it its you your we our they their
    he she his her will would can could should may might must have has had do
    does did not no yes than then there here what which who whom when where why
    how all any each more most some such only also into over under about
    """.split()
)

# Sequências que denunciam inglês mesmo quando as palavras funcionais escasseiam
# (títulos técnicos, nomes de produto, gíria de mercado).
PADROES_EN = (
    re.compile(r"\b\w+ing\b", re.IGNORECASE),
    re.compile(r"\b\w+ed\b", re.IGNORECASE),
    re.compile(r"\b\w+tion\b", re.IGNORECASE),
    re.compile(r"\b\w+ness\b", re.IGNORECASE),
)

_PALAVRA = re.compile(r"[A-Za-zÀ-ÿ]+", re.UNICODE)

#: Abaixo disto não há evidência suficiente para afirmar nada.
MINIMO_EVIDENCIA = 3
#: O vencedor tem de ter, no mínimo, esta vez mais marcadores que o outro.
MARGEM = 1.5


def _normalizar(texto: str) -> list[str]:
    return [p.lower() for p in _PALAVRA.findall(texto or "")]


def _contar(palavras: Iterable[str], marcadores: frozenset[str]) -> int:
    return sum(1 for p in palavras if p in marcadores)


def idioma_de(texto: str) -> tuple[str, dict[str, int]]:
    """Devolve ``(idioma, contagens)``.

    ``idioma`` é ``"pt"``, ``"en"`` ou ``"desconhecido"``. As contagens vão
    junto para que o chamador possa registar **porque** decidiu — uma decisão
    sem número por trás é indistinguível de um palpite.
    """
    palavras = _normalizar(texto)
    pt = _contar(palavras, MARCADORES_PT)
    en = _contar(palavras, MARCADORES_EN) + sum(
        1 for padrao in PADROES_EN for _ in padrao.finditer(texto or "")
    )
    contagens = {"pt": pt, "en": en, "palavras": len(palavras)}

    if len(palavras) < MINIMO_EVIDENCIA:
        return "desconhecido", contagens
    if pt == 0 and en == 0:
        return "desconhecido", contagens
    if pt >= en * MARGEM:
        return "pt", contagens
    if en >= pt * MARGEM:
        return "en", contagens
    return "desconhecido", contagens


def e_portugues(texto: str) -> bool:
    """Só ``True`` com evidência positiva de português.

    Um texto ``desconhecido`` devolve ``False``: quem chama quer saber se pode
    aceitar, e aceitar por falta de prova é o erro que se quer evitar.
    """
    return idioma_de(texto)[0] == "pt"


def e_ingles(texto: str) -> bool:
    """Só ``True`` com evidência positiva de inglês."""
    return idioma_de(texto)[0] == "en"

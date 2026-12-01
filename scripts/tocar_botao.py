#!/usr/bin/env python3
"""Toca num botao pelo TEXTO, dentro da area dele, e nao no centro do texto.

Porque existe: no emulador, o toque no centro do texto «PARAR TUDO» de um
AlertDialog do Material3 nao accionou o botao — o backend nunca recebeu o
POST /kill-switch/engage. O centro do texto pode cair num ponto que a
composicao nao trata como clique (padding, area morta entre a Row e o
Button). O que funciona e tocar num ponto claramente DENTRO da area pintada
e afastado do vizinho («Cancelar» esta a esquerda).

Uso:
    python3 scripts/tocar_botao.py <ui.xml> <texto> [--fracao 0.75]

Devolve "x y" no stdout, ou nada (codigo 0) se o texto nao existir.
"""

from __future__ import annotations

import re
import sys
from xml.etree import ElementTree as ET


def caixa(no: ET.Element) -> tuple[int, int, int, int] | None:
    """Área do nó. `None` para áreas nulas ou inválidas.

    A área nula importa: o Compose emite nós com `bounds="[0,0][0,0]"` para
    elementos que ainda não foram medidos. Como o escolhedor prefere o
    candidato MAIS PEQUENO, um nó de área zero ganha sempre — e o toque vai
    para (0,0), o canto do ecrã. Foi o que aconteceu no run 46659731435:
    «toque em «Tesouro» @ 0 0», e a aba nunca abriu.
    """
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    if not m:
        return None
    x1, y1, x2, y2 = map(int, m.groups())
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2)


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    caminho, alvo = sys.argv[1], sys.argv[2]
    fracao = 0.75
    if "--fracao" in sys.argv:
        fracao = float(sys.argv[sys.argv.index("--fracao") + 1])

    try:
        raiz = ET.parse(caminho).getroot()
    except Exception:
        return 0

    def texturas(no: ET.Element) -> list[str]:
        """Todo o texto deste no e dos descendentes."""
        saida = [(no.get("text") or "").strip()]
        saida += [(d.get("text") or "").strip() for d in no.iter()]
        return [t for t in saida if t]

    # 1) Correspondencia EXACTA: o no de texto certo mais pequeno.
    #
    # Continua a ser a primeira tentativa porque e a mais segura: um botao
    # chamado «Terminal» e outro chamado «Terminal limpar» sao coisas
    # diferentes e o toque tem de ir para o certo.
    candidatos = [
        b
        for n in raiz.iter()
        if (n.get("text") or "").strip() == alvo
        for b in [caixa(n)]
        if b
    ]

    # 2) Sem exacta, aceitar o no cujo texto CONTEM o alvo.
    #
    # Porque: os botoes da app tem emoji. O ecra diz «⌨ Terminal», nao
    # «Terminal». Procurar o texto exacto falhava, e o teste profundo
    # concluia «nao encontrei o botao «Terminal»» — uma falha do localizador
    # lida como falha da app. Reproduzido com um dump sintetico antes de
    # mexer: com "Terminal" nao devolvia nada, com "⌨ Terminal" devolvia
    # 850 770.
    #
    # Entre os candidatos, escolhe-se primeiro um CLICAVEL (o botao) e, se
    # nao houver, o texto. Assim o toque cai na area que aceita o toque e
    # nao no meio de uma etiqueta.
    if not candidatos:
        clicaveis = [
            caixa(n)
            for n in raiz.iter()
            if n.get("clickable") == "true"
            and caixa(n)
            and any(alvo.lower() in t.lower() for t in texturas(n))
        ]
        if clicaveis:
            candidatos = clicaveis
    if not candidatos:
        candidatos = [
            caixa(n)
            for n in raiz.iter()
            if caixa(n) and any(alvo.lower() in t.lower() for t in texturas(n))
        ]
    if not candidatos:
        return 0
    x1, y1, x2, y2 = min(
        candidatos, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])
    )
    # Ponto dentro da area, a `fracao` da largura e a meia altura.
    x = int(x1 + (x2 - x1) * fracao)
    y = (y1 + y2) // 2
    print(x, y)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

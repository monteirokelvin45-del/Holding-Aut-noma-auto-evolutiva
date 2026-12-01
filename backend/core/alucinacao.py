"""Mede se um texto inventa conteúdo que não está nas fontes.

Porque existe: o `gpt-researcher`, que já usamos, tem `evals/hallucination_eval`
— compara o que a IA escreveu com os documentos que ela própria recolheu e
não precisa de verdade de referência. Nós não tínhamos nada equivalente.

Temos 353 testes, mas todos verificam que o **código** faz o que deve.
Nenhum verifica se o **texto** que a IA escreve é verdade. «A função devolveu
uma string não vazia» passa igualmente com uma alucinação.

E neste projecto isso não é teórico: o modelo é um Qwen3-0.6B, e já se mediu
que ele inventa factos de Moçambique («a moeda é o moeda nacional»,
pagamentos via «Paytm» e «Mobis»). A ancoragem do `system` reduz; não mede.
Sem medir, não se sabe se a taxa de invenção é 5% ou 40%.

Como funciona, sem modelo nenhum:

1. Extrai as afirmações verificáveis do texto (frases com números, datas,
   nomes próprios, valores em dinheiro).
2. Para cada uma, procura apoio nas fontes: as palavras de conteúdo têm de
   aparecer nas fontes, na mesma frase.
3. Conta as que não têm apoio nenhum.

É grosseiro de propósito. Uma medida grosseira que corre sempre vale mais do
que uma medida fina que ninguém corre — e é a mesma escolha que o
`hallucination_eval` deles faz.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Set

# Palavras que não distinguem nada: aparecem em qualquer frase em português.
VAZIAS: Set[str] = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "de", "do", "da", "dos",
    "das", "em", "no", "na", "nos", "nas", "por", "para", "com", "sem", "que",
    "e", "ou", "mas", "se", "ao", "aos", "à", "às", "é", "são", "foi", "ser",
    "tem", "têm", "há", "como", "mais", "menos", "muito", "pouco", "este",
    "esta", "esse", "essa", "isso", "isto", "ele", "ela", "eles", "elas",
    "não", "sim", "já", "ainda", "também", "só", "todo", "toda", "todos",
    "todas", "cada", "entre", "sobre", "depois", "antes", "quando", "onde",
}

# Padrões que fazem uma frase ser verificável: se tem um número, um valor ou
# uma data, dá para conferir. Se não tem nada disso, é opinião e não se mede.
PADRAO_VERIFICAVEL = re.compile(
    r"\d"  # qualquer dígito: preços, percentagens, anos, quantidades
    r"|MZN|USD|MT\b"  # moedas
    r"|\b(?:janeiro|fevereiro|março|abril|maio|junho|julho|agosto|setembro"
    r"|outubro|novembro|dezembro)\b"
    # Termos de domínio: uma frase que os usa está a afirmar algo sobre o
    # negócio, não a dar uma opinião. «A moeda é o moeda nacional» não tem
    # números e mesmo assim é uma afirmação — e foi uma alucinação real.
    r"|\b(?:moeda|metical|paypal|mpesa|m-pesa|banco|banco|taxa|juros"
    r"|imposto|iva|receita|lucro|capital|património|paytm|mobis)\b",
    re.IGNORECASE,
)


def _sem_acentos(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn"
    )


def palavras(texto: str) -> Set[str]:
    """Palavras de conteúdo, normalizadas. Sem acentos, sem stopwords."""
    achadas = re.findall(r"[a-zà-ÿ0-9]{3,}", _sem_acentos(texto.lower()))
    return {p for p in achadas if p not in VAZIAS}


def frases(texto: str) -> List[str]:
    """Divide em frases. Simples: ponto, exclamação, interrogação, newline."""
    partes = re.split(r"(?<=[.!?])\s+|\n+", texto or "")
    return [p.strip() for p in partes if p.strip()]


@dataclass
class Afirmacao:
    """Uma frase verificável e o veredicto sobre ela."""

    texto: str
    apoiada: bool
    palavras_sem_apoio: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "texto": self.texto[:300],
            "apoiada": self.apoiada,
            "palavras_sem_apoio": self.palavras_sem_apoio[:10],
        }


@dataclass
class Relatorio:
    """Resultado de uma medição. `taxa` é o que interessa."""

    total: int = 0
    apoiadas: int = 0
    sem_apoio: int = 0
    afirmacoes: List[Afirmacao] = field(default_factory=list)
    # Fraquíssimo apoio: a frase foi apoiada, mas por poucas palavras.
    # Não conta como alucinação; fica à vista para não dar falsa confiança.
    frageis: int = 0

    @property
    def taxa(self) -> float:
        """Fracção de afirmações verificáveis sem apoio nas fontes. 0..1.

        Devolve 0.0 sem afirmações verificáveis — e `total` diz que não se
        mediu nada, para não se ler «0% de alucinação» onde não houve
        medição nenhuma. Essa confusão é o pior resultado possível de uma
        ferramenta destas.
        """
        return (self.sem_apoio / self.total) if self.total else 0.0

    @property
    def mediu(self) -> bool:
        return self.total > 0

    @property
    def resumo(self) -> str:
        """O veredicto em português. «0.4» não diz nada a quem lê."""
        if not self.mediu:
            return "não havia afirmações verificáveis — nada foi medido"
        return f"{self.sem_apoio} de {self.total} afirmações sem apoio nas fontes"

    def to_dict(self) -> Dict[str, object]:
        return {
            "total": self.total,
            "apoiadas": self.apoiadas,
            "sem_apoio": self.sem_apoio,
            "frageis": self.frageis,
            "taxa": round(self.taxa, 4),
            "mediu": self.mediu,
            # O veredicto em português, porque quem lê isto é o utilizador e
            # não um painel. «0.4» não diz nada; «4 em 10 frases sem apoio» diz.
            "resumo": self.resumo,
            "exemplos": [a.to_dict() for a in self.afirmacoes if not a.apoiada][:5],
        }


def _numeros(texto: str) -> set:
    """Números e valores com casa decimal, normalizados.

    `450.00`, `450`, `19.90` e `19,90` são comparáveis entre si. Um número
    inventado é o sinal mais forte de alucinação que existe em texto de
    negócio: uma frase inteira pode ser paráfrase, mas um valor não muda.
    """
    achados = re.findall(r"\d+(?:[.,]\d+)?", _sem_acentos(texto))
    saida = set()
    for a in achados:
        # 450.00 -> 450 ; 19,90 -> 19.9
        if "," in a:
            a = a.replace(",", ".")
        if "." in a:
            inteiro, _, dec = a.partition(".")
            saida.add(inteiro)
            saida.add(a)
        else:
            saida.add(a)
    return saida


def avaliar(
    texto: str,
    fontes: Iterable[str],
    minimo_palavras: int = 2,
    minimo_apoio: float = 0.5,
) -> Relatorio:
    """Compara `texto` com `fontes` e devolve o relatório.

    Uma afirmação conta como apoiada quando **as duas coisas** se verificam:

    1. pelo menos `minimo_palavras` palavras de conteúdo aparecem nas fontes;
    2. pelo menos `minimo_apoio` (metade) das suas palavras de conteúdo
       aparecem nas fontes.

    A segunda condição existe porque a primeira sozinha é permissiva de mais:
    mediu-se que «o capital é 450.00 USD» passava com «capital» e «USD»
    apoiados, embora o valor — a única parte que importa — fosse inventado.
    Uma ferramenta que não apanha um valor inventado não serve para nada.

    E os **números** da frase têm de existir nas fontes. Uma frase com um
    número que ninguém disse nunca é paráfrase.
    """
    vocabulario: Set[str] = set()
    numeros_fonte: set = set()
    for fonte in fontes:
        vocabulario |= palavras(fonte)
        numeros_fonte |= _numeros(fonte)

    relatorio = Relatorio()
    for frase in frases(texto):
        if not PADRAO_VERIFICAVEL.search(frase):
            continue  # opinião, não afirmação verificável
        relatorio.total += 1
        do_texto = palavras(frase)
        if not do_texto:
            # «100%» ou «2026» sozinhos: há número, não há nada a conferir.
            relatorio.total -= 1
            continue
        faltam = sorted(do_texto - vocabulario)
        apoio = len(do_texto) - len(faltam)
        numeros_inventados = sorted(_numeros(frase) - numeros_fonte, key=lambda n: -len(n))
        # Um número que ninguém disse derruba a frase, mesmo que todas as
        # palavras estejam nas fontes.
        if numeros_inventados:
            relatorio.sem_apoio += 1
            relatorio.afirmacoes.append(
                Afirmacao(
                    texto=frase,
                    apoiada=False,
                    palavras_sem_apoio=numeros_inventados + faltam,
                )
            )
            continue
        if apoio >= minimo_palavras and (apoio / len(do_texto)) >= minimo_apoio:
            relatorio.apoiadas += 1
            if (apoio / len(do_texto)) < minimo_apoio + 0.1:
                relatorio.frageis += 1
            continue
        relatorio.sem_apoio += 1
        relatorio.afirmacoes.append(
            Afirmacao(texto=frase, apoiada=False, palavras_sem_apoio=faltam)
        )
    return relatorio


def avaliar_artefacto(caminho: str, fontes: Iterable[str]) -> Relatorio:
    """Lê um `.txt`/`.md` e avalia-o. Outros formatos: relatório vazio.

    Não tenta extrair texto de PDF: isso exigiria uma dependência nova, e um
    relatório que diz «não mediu» é honesto, enquanto um que finge medir um
    PDF binário seria lixo.
    """
    from pathlib import Path

    ficha = Path(caminho)
    if not ficha.is_file() or ficha.suffix.lower() not in {".txt", ".md"}:
        return Relatorio()
    return avaliar(ficha.read_text(encoding="utf-8", errors="ignore"), fontes)

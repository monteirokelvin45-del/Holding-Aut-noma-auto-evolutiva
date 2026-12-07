"""Portões de eliminação de oportunidades — antes de gastar uma fase inteira.

## O problema que isto corrige

O ``scout_hunter`` pontua oportunidades com ``_score_demand(primary=stars,
secondary=forks, engagement=issues)``. Isso mede **popularidade**. Um
repositório com 300 estrelas é um programador que clicou num botão; não é
alguém a pagar por uma solução.

A consequência atravessa o ciclo inteiro: o scout escolhe, o validador cria
um smoke test, os esquadrões produzem — e as seis fases trabalham em cima de
um sinal que não diz nada sobre dinheiro. A pontuação chama-se
``demand_score``, o que torna o erro pior: é um número entre 0 e 100 com
nome de demanda e conteúdo de popularidade.

Medido a 2026-12-01 no código: ``price_anchor_usd`` era ``19.0`` ou ``9.0``
conforme o tipo de esquadrão — uma constante nossa, não um preço de mercado.

## O que estes portões fazem

Antes de uma oportunidade virar proposta, ela passa por seis portões
inspirados no ``idea-hunt`` (MIT, ANVEAI). Cada um vale 0, 1 ou 2. Um zero
elimina; menos de 8/12 elimina. A regra que dá sentido ao resto: **a
oportunidade tem de saber dizer quem paga hoje por este trabalho.**

Se não sabe, não é uma oportunidade. É uma ideia.

## O que estes portões NÃO fazem

Não vão à internet procurar anúncios no Upwork. Isso seria uma chamada de
rede por oportunidade, e o scout já gasta várias. O que fazem é ser
**honestos sobre o que não se sabe**: uma oportunidade sem sinal de gasto
recebe 0 no portão 1 e é eliminada, em vez de receber 70/100 por ter
estrelas.

Não inventam números. Onde não há dado, o portão fica a 0 e o motivo diz
porquê. Um portão que adivinha é pior do que um portão ausente: dá
confiança sem prova.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

#: Total mínimo para não ser eliminado (de 12 possíveis).
LIMIAR_APROVACAO = 8

#: Portões, na ordem em que são avaliados. O número é o que aparece no relatório.
PORTOES = {
    1: "dor / gasto existente",
    2: "encaixe nativo em IA",
    3: "dono estreito e alcançável",
    4: "urgência e recorrência",
    5: "fresta construível em 72h",
    6: "fosso durável",
}

#: Palavras que indicam trabalho de linguagem/extracção/classificação — o
#: que um modelo pequeno faz de forma fiável. Deliberadamente conservador:
#: "IA" e "inovação" não entram, porque são decoração.
SINAIS_DE_TAREFA_DE_IA = (
    "write", "writing", "draft", "copy", "summar", "extract", "classif",
    "translat", "rewrit", "tone", "edit", "proofread", "transcri",
    "respond", "reply", "answer", "review", "moderat", "label", "tag",
    "escrev", "redig", "resum", "extra", "classific", "traduz", "corrig",
)

#: Palavras que indicam trabalho físico ou regulado — onde a IA não substitui.
SINAIS_CONTRARIOS_A_IA = (
    "delivery", "install", "repair", "plumb", "electric", "clean the",
    "drive", "drive a", "warehouse", "packag", "shipping label", "surgeon",
    "nurse", "notary", "court", "clinic visit",
)

#: Mercados onde a dor é recorrente e há dono identificável. Se nenhum
#: destes aparecer, o portão 3 fica baixo — não porque falhe, mas porque
#: não sabemos a quem vender.
NOS_DE_DONO = {
    "clinic": "clínicas", "dentist": "dentistas", "salon": "salões",
    "restaurant": "restaurantes", "law firm": "escritórios de advogados",
    "accountant": "contabilistas", "agency": "agências",
    "shopify": "lojas Shopify", "ecommerce": "ecommerce",
    "real estate": "imobiliárias", "landlord": "senhorios",
    "freelancer": "freelancers", "recruiter": "recrutadores",
    "school": "escolas", "gym": "ginásios", "hotel": "hotéis",
    "small business": "pequenos negócios", "smb": "PMEs",
    "solo founder": "fundadores individuais", "creator": "criadores de conteúdo",
    "affiliate": "afiliados", "dropship": "dropshippers",
    # Português. Acrescentado porque um teste falhou: «Automatizar a resposta
    # a mensagens para clínicas» recebia 1/2 no portão 3 com o motivo «dono
    # não identificado». Os portões estavam a só reconhecer mercados em
    # inglês — e a holding escreve em português. O erro penalizava
    # exactamente as oportunidades escritas como o resto do sistema.
    "clínica": "clínicas", "clinica": "clínicas",
    "dentista": "dentistas", "salão": "salões", "salao": "salões",
    "restaurante": "restaurantes", "advogad": "escritórios de advogados",
    "contabil": "contabilistas", "agência": "agências", "agencia": "agências",
    "loja": "lojas", "imobiliária": "imobiliárias", "imobiliaria": "imobiliárias",
    "senhorio": "senhorios", "recrutador": "recrutadores", "escola": "escolas",
    "ginásio": "ginásios", "ginasio": "ginásios", "hotel": "hotéis",
    "pequeno negócio": "pequenos negócios", "pme": "PMEs",
    "freelancer": "freelancers", "afiliado": "afiliados",
    "criador de conteúdo": "criadores de conteúdo",
    "e-commerce": "ecommerce", "loja online": "lojas online",
}

#: Sinais textuais de que já existe dinheiro a fluir. Não são prova — são
#: indício, e é por isso que valem 1 e não 2.
SINAIS_DE_GASTO = (
    "paid", "subscription", "pricing", "per month", "/mo", "per seat",
    "invoice", "billing", "freelance", "agency", "hire", "hiring",
    "contractor", "consultant", "outsourc", "pago", "mensal", "assinatura",
    "preço", "contratar", "$", "€",
)

#: Palavras que sugerem um fosso durável: estar dentro de um processo, não
#: num prompt. "wrapper" e "prompt" empurram para o contrário.
SINAIS_DE_FOSSO = (
    "workflow", "pipeline", "integration", "api", "database", "crm",
    "erp", "compliance", "audit", "multi-step", "orchestrat", "plugin",
    "extension", "sync", "webhook", "self-host", "on-prem",
)

SINAIS_DE_WRAPPER = (
    "prompt", "wrapper", "gpt-4", "chatgpt", "claude api", "just a",
    "simple interface", "one-click",
)


@dataclass
class Portao:
    """Resultado de um portão: 0, 1 ou 2, com o motivo por escrito."""

    numero: int
    nome: str
    pontuacao: int
    motivo: str

    @property
    def falhou(self) -> bool:
        return self.pontuacao == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "portao": self.numero,
            "nome": self.nome,
            "pontuacao": self.pontuacao,
            "motivo": self.motivo,
        }


@dataclass
class Veredicto:
    """Decisão final sobre uma oportunidade, com a prova de como se chegou lá."""

    aprovada: bool
    total: int
    portoes: List[Portao] = field(default_factory=list)

    @property
    def reprovados(self) -> List[Portao]:
        return [p for p in self.portoes if p.falhou]

    @property
    def resumo(self) -> str:
        if self.aprovada:
            return f"aprovada ({self.total}/12)"
        if self.reprovados:
            numeros = ", ".join(str(p.numero) for p in self.reprovados)
            return f"eliminada — zero no portão {numeros} ({self.total}/12)"
        return f"eliminada — {self.total}/12, abaixo do limiar {LIMIAR_APROVACAO}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "aprovada": self.aprovada,
            "total": self.total,
            "limiar": LIMIAR_APROVACAO,
            "resumo": self.resumo,
            "portoes": [p.to_dict() for p in self.portoes],
        }


def _sem_acentos(texto: str) -> str:
    """Remove acentos para que «clínicas» case com a chave «clinica».

    Sem isto, o mesmo mercado escrito com e sem acento era dois mercados
    diferentes, e um deles não existia para os portões.
    """
    tabela = str.maketrans(
        "áàâãäéèêëíìîïóòôõöúùûüçñ",
        "aaaaaeeeeiiiiooooouuuucn",
    )
    return texto.translate(tabela)


def _como_dict(valor: Any) -> Dict[str, Any]:
    """``signal`` vem do scout como dict, mas pode chegar como qualquer coisa.

    Foi um teste que o apanhou: `test_campos_estranhos_nao_rebentam` passou
    uma string em ``signal`` e o portão rebentou com `AttributeError`. Uma
    oportunidade malformada tem de ser uma oportunidade eliminada — nunca um
    ciclo partido.
    """
    return valor if isinstance(valor, dict) else {}


def _texto_de(opportunity: Dict[str, Any]) -> str:
    """Todo o texto disponível sobre a oportunidade, em minúsculas.

    Inclui o `repo` do sinal: num bounty, o dono é **o repositório que paga**.
    Sem isto, o portão 3 dizia «dono não identificado» sobre uma oportunidade
    cujo pagador está escrito no próprio sinal — um dado que existia e era
    ignorado.
    """
    sinal = _como_dict(opportunity.get("signal"))
    partes = [
        str(opportunity.get("title") or ""),
        str(opportunity.get("rationale") or ""),
        str(opportunity.get("raw_excerpt") or ""),
        str(opportunity.get("niche") or ""),
        str(sinal.get("description") or ""),
        str(sinal.get("repo") or ""),
    ]
    return _sem_acentos(" ".join(partes).lower())


def _contem(texto: str, agulhas) -> Optional[str]:
    for agulha in agulhas:
        if agulha in texto:
            return agulha
    return None


def avaliar(opportunity: Dict[str, Any]) -> Veredicto:
    """Aplica os seis portões a uma oportunidade do scout.

    Recebe o dicionário que o scout já produz (``to_dict``) e devolve um
    :class:`Veredicto`. Nunca levanta excepção: uma oportunidade malformada
    é uma oportunidade eliminada, não um ciclo partido.
    """
    texto = _texto_de(opportunity)
    sinal = _como_dict(opportunity.get("signal"))
    portoes: List[Portao] = []

    # ---- 1. dor / gasto existente ------------------------------------
    # O portão que o scout não tinha. Sem indício de dinheiro, é zero.
    prova_gasto = _contem(texto, SINAIS_DE_GASTO)
    if prova_gasto:
        portoes.append(Portao(
            1, PORTOES[1], 2,
            f"há indício de dinheiro a fluir («{prova_gasto}» no texto)",
        ))
    else:
        portoes.append(Portao(
            1, PORTOES[1], 0,
            "nenhum indício de que alguém pague por isto hoje — "
            "estrelas e upvotes não são pagamento",
        ))

    # ---- 2. encaixe nativo em IA -------------------------------------
    tarefa = _contem(texto, SINAIS_DE_TAREFA_DE_IA)
    fisico = _contem(texto, SINAIS_CONTRARIOS_A_IA)
    if fisico:
        portoes.append(Portao(
            2, PORTOES[2], 0,
            f"o trabalho central parece físico ou regulado («{fisico}»)",
        ))
    elif tarefa:
        portoes.append(Portao(
            2, PORTOES[2], 2,
            f"tarefa de linguagem/extracção/classificação («{tarefa}»)",
        ))
    else:
        portoes.append(Portao(
            2, PORTOES[2], 1,
            "não é claro que a tarefa central seja de linguagem — "
            "sem sinal nem a favor nem contra",
        ))

    # ---- 3. dono estreito e alcançável -------------------------------
    # Duas provas possíveis, por ordem de força:
    #   a) o sinal traz `dono_declarado` (num bounty, o repo que paga) — é um
    #      pagador concreto, não um segmento de mercado;
    #   b) o texto nomeia um sector de NOS_DE_DONO.
    dono_declarado = str(sinal.get("repo") or "").strip()
    dono = _contem(texto, NOS_DE_DONO)
    if dono_declarado:
        portoes.append(Portao(
            3, PORTOES[3], 2,
            f"dono identificável: pagador declarado ({dono_declarado[:60]})",
        ))
    elif dono:
        portoes.append(Portao(
            3, PORTOES[3], 2,
            f"dono identificável: {NOS_DE_DONO[dono]}",
        ))
    else:
        portoes.append(Portao(
            3, PORTOES[3], 1,
            "dono não identificado — «toda a gente» não é um comprador",
        ))

    # ---- 4. urgência e recorrência -----------------------------------
    # Recorrência mede-se pelo tipo de tarefa; urgência pelo decaimento
    # temporal que o scout já calcula. Um sinal de 40 dias não é urgente.
    # `dono` é `dono or dono_declarado`: a versão anterior exigia
    # `NOS_DE_DONO` (sector) e ignorava um pagador declarado no sinal. O
    # portão 3 já reconhecia esse pagador; o 4 não. Resultado: um bounty de
    # clínica com pagador concreto levava 1 onde a regra escrita prevê 2 —
    # dois portões a discordar sobre o que é «ter dono».
    dono = dono or dono_declarado
    if tarefa and dono:
        base = 2
        motivo = "tarefa de linguagem num mercado com dono — costuma ser semanal"
    elif tarefa or dono:
        base = 1
        motivo = "recorrência plausível, mas sem confirmação"
    else:
        base = 0
        motivo = "nada sugere que a dor se repita"
    recente = _fresco(opportunity)
    if base and not recente:
        base = max(0, base - 1)
        motivo += "; sinal antigo, urgência em dúvida"
    portoes.append(Portao(4, PORTOES[4], base, motivo))

    # ---- 5. fresta construível em 72h --------------------------------
    # Construível se a tarefa for de IA e não houver dependência externa
    # declarada nos riscos. O scout não declara integrações, portanto o
    # máximo honesto é 1 quando a tarefa é de IA: sabemos que dá para
    # começar, não sabemos se dá para acabar.
    if fisico:
        portoes.append(Portao(
            5, PORTOES[5], 0, f"depende de trabalho não-IA («{fisico}»)"
        ))
    elif tarefa:
        portoes.append(Portao(
            5, PORTOES[5], 1,
            "dá para começar em 72h, mas o scout não declara as integrações "
            "necessárias — não se afirma mais do que se sabe",
        ))
    else:
        portoes.append(Portao(
            5, PORTOES[5], 1,
            "não identificámos bloqueio nas primeiras 72h",
        ))

    # ---- 6. fosso durável --------------------------------------------
    fosso = _contem(texto, SINAIS_DE_FOSSO)
    wrapper = _contem(texto, SINAIS_DE_WRAPPER)
    if wrapper:
        portoes.append(Portao(
            6, PORTOES[6], 0,
            f"parece um wrapper de prompt («{wrapper}») — clonável num fim de semana",
        ))
    elif fosso:
        portoes.append(Portao(
            6, PORTOES[6], 2,
            f"vive dentro de um processo, não de um prompt («{fosso}»)",
        ))
    else:
        portoes.append(Portao(
            6, PORTOES[6], 1,
            "fosso não demonstrado — para um arranque individual a "
            "velocidade e a distribuição são o fosso do dia 1",
        ))

    total = sum(p.pontuacao for p in portoes)
    aprovada = total >= LIMIAR_APROVACAO and not any(p.falhou for p in portoes)
    return Veredicto(aprovada=aprovada, total=total, portoes=portoes)


def _fresco(opportunity: Dict[str, Any], dias: int = 30) -> bool:
    """O sinal tem menos de ``dias`` dias? Sem data, assume-se antigo.

    Assumir antigo é a escolha conservadora: na dúvida, reduz a pontuação em
    vez de a inflacionar.
    """
    sinal = _como_dict(opportunity.get("signal"))
    for chave in ("created_at", "created_iso", "discovered_at"):
        valor = sinal.get(chave) or opportunity.get(chave)
        if not isinstance(valor, str) or not valor:
            continue
        try:
            from datetime import datetime, timezone

            limpo = valor.replace("Z", "+00:00")
            quando = datetime.fromisoformat(limpo)
            if quando.tzinfo is None:
                quando = quando.replace(tzinfo=timezone.utc)
            idade = (datetime.now(timezone.utc) - quando).days
            return idade <= dias
        except (ValueError, TypeError):
            continue
    return False


def pontuar_lote(opportunities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Avalia uma lista e devolve só as aprovadas, já com o veredicto.

    Anexa ``veredicto`` a cada oportunidade — aprovada ou não — porque uma
    rejeição sem motivo escrito não ensina nada a quem lê o relatório.
    """
    saida: List[Dict[str, Any]] = []
    for opportunity in opportunities:
        try:
            veredicto = avaliar(opportunity)
        except Exception:  # nunca derrubar o ciclo por uma oportunidade má
            continue
        opportunity["veredicto"] = veredicto.to_dict()
        if veredicto.aprovada:
            saida.append(opportunity)
    return saida


def resumo_do_lote(opportunities: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Contagens para o relatório: quantas passaram, quantas caíram e porquê."""
    por_portao: Dict[str, int] = {}
    aprovadas = 0
    for opportunity in opportunities:
        v = opportunity.get("veredicto") or {}
        if v.get("aprovada"):
            aprovadas += 1
            continue
        for p in v.get("portoes", []):
            if p.get("pontuacao") == 0:
                chave = f"{p.get('portao')} — {p.get('nome')}"
                por_portao[chave] = por_portao.get(chave, 0) + 1
    return {
        "avaliadas": len(opportunities),
        "aprovadas": aprovadas,
        "eliminadas": len(opportunities) - aprovadas,
        "eliminadas_por_portao": por_portao,
        "limiar": LIMIAR_APROVACAO,
    }

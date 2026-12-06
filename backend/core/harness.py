"""Verificar antes de declarar concluído — o *harness* que faltava.

## O problema

O ciclo tinha esta ordem: o esquadrão produz → declara `status="completed"`
→ o Juiz Eval avalia → se reprovar, o trabalho já foi feito e o custo já foi
gasto. E mais grave: o artefacto já está no cofre, e no ciclo seguinte a
holding acredita que tem uma unidade a funcionar.

É a diferença entre um teste e uma autópsia. A autópsia diz por que morreu;
o teste impede a morte.

## A peça

Inspirado no `gru-ai` (MIT): `brainstorm → build → review → ship`, com o
*review* como etapa obrigatória **antes** do `ship`. Aqui o `ship` é
`SquadRunResult(status="completed")`.

O `harness` recebe o resultado que o esquadrão *quer* devolver e verifica o
que é verificável sem um LLM:

1. **Há artefacto?** Um esquadrão que diz «concluído» sem artefacto é um
   relatório, não uma entrega.
2. **O artefacto tem conteúdo?** Não vazio, não só espaços, não um
   `placeholder` por preencher.
3. **Passa a ancoragem?** `grounding.problemas` — Paytm, Mobis, «Mercado
   Livre», moedas erradas. Isto já existia, mas era chamado *depois*.
4. **Os campos obrigatórios estão lá?** Uma proposta sem `hypothesis` ou sem
   `price_anchor_usd` é uma proposta incompleta a fingir de completa.
5. **O preço tem proveniência?** Se `price_origin == "desconhecido"`, o
   artefacto não pode dizer que tem preço.

## Porquê determinístico

Um *harness* que chama um LLM para decidir se o trabalho está bom tem o
mesmo problema que a autópsia: chega tarde, custa dinheiro e pode concordar
com o erro. Estas cinco verificações custam zero, correm em milissegundos e
são reprodutíveis.

O Juiz Eval continua a existir para o que só um modelo pode julgar — estilo,
adequação ao público, qualidade da ideia. O harness trata do que não precisa
de opinião.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import grounding

log = logging.getLogger(__name__)

#: Campos que uma proposta do scout tem de trazer para ser considerada
#: completa. Se faltar algum, o artefacto não sai.
CAMPOS_OBRIGATORIOS_SCOUT = ("idea", "hypothesis", "cta", "risks")

#: Que tipos de conteúdo têm de ser ancorados em factos de Moçambique: copy de
#: vendas, posts e propostas — texto que uma pessoa vai ler e no qual pode
#: acreditar. Código e documentação técnica não: um `if` não tem nacionalidade.
TIPOS_COM_ANCORAGEM = frozenset({"copy", "post", "social", "proposta", "landing", "email"})

#: Marcadores de «não preenchido». Um artefacto com `{{titulo}}` no corpo não
#: está pronto — está à espera de alguém.
PLACEHOLDERS = (
    "{{", "}}", "lorem ipsum", "tbd", "todo:", "xxx",
    "inserir aqui", "preencher", "[título]", "[titulo]",
)


@dataclass
class Achado:
    """Uma verificação falhada, com o que fazer a seguir."""

    regra: str
    detalhe: str
    bloqueia: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "regra": self.regra,
            "detalhe": self.detalhe,
            "bloqueia": self.bloqueia,
        }


@dataclass
class Veredicto:
    """O que o harness concluiu sobre um resultado de esquadrão."""

    aprovado: bool
    achados: List[Achado] = field(default_factory=list)
    verificacoes: int = 0

    @property
    def bloqueantes(self) -> List[Achado]:
        return [a for a in self.achados if a.bloqueia]

    def resumo(self) -> str:
        if self.aprovado:
            return f"harness: {self.verificacoes} verificações, tudo conforme"
        nomes = "; ".join(a.regra for a in self.bloqueantes)
        return f"harness: {len(self.bloqueantes)} bloqueio(s) — {nomes}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "aprovado": self.aprovado,
            "verificacoes": self.verificacoes,
            "bloqueantes": [a.to_dict() for a in self.bloqueantes],
            "resumo": self.resumo(),
        }


#: Tipos de artefacto que relatam o que se viu e não entregam nada avaliável.
TIPOS_DE_DIAGNOSTICO = frozenset({"scan", "scout_report", "relatorio", "diagnostico"})


def _e_diagnostico(artefacto: Dict[str, Any]) -> bool:
    """É um relatório de observação, não uma entrega de conteúdo?"""
    return str(artefacto.get("type") or "").strip().lower() in TIPOS_DE_DIAGNOSTICO


def _texto_do_artefacto(artefacto: Any) -> str:
    """Todo o texto de um artefacto, seja dict, str ou lista."""
    if isinstance(artefacto, str):
        return artefacto
    if isinstance(artefacto, dict):
        partes: List[str] = []
        for valor in artefacto.values():
            if isinstance(valor, str):
                partes.append(valor)
            elif isinstance(valor, (dict, list)):
                partes.append(_texto_do_artefacto(valor))
        return " ".join(partes)
    if isinstance(artefacto, list):
        return " ".join(_texto_do_artefacto(v) for v in artefacto)
    return str(artefacto)


def verificar(
    *,
    status: str,
    artefactos: Optional[List[Any]] = None,
    tipo_de_conteudo: str = "copy",
    campos_obrigatorios: Optional[tuple] = None,
) -> Veredicto:
    """Corre as verificações sobre o que um esquadrão quer devolver.

    `status` diferente de `"completed"` não é verificado: bloqueado,
    aguardando validação e falhado são estados honestos e não pedem
    aprovação nenhuma.
    """
    artefactos = artefactos or []
    achados: List[Achado] = []
    verificacoes = 0

    if status != "completed":
        return Veredicto(aprovado=True, achados=[], verificacoes=0)

    # ---- 1. há artefacto? ------------------------------------------------
    verificacoes += 1
    uteis = [a for a in artefactos if a]
    if not uteis:
        achados.append(Achado(
            "artefacto_ausente",
            "o esquadrão declarou conclusão sem devolver artefacto nenhum — "
            "isto é um relatório, não uma entrega",
        ))
        # Sem artefacto não há mais nada para verificar.
        return Veredicto(aprovado=False, achados=achados, verificacoes=verificacoes)

    texto = _texto_do_artefacto(uteis)

    # ---- 2. tem conteúdo? ------------------------------------------------
    verificacoes += 1
    if len(texto.strip()) < 40:
        achados.append(Achado(
            "artefacto_vazio",
            f"o artefacto tem {len(texto.strip())} caracteres — não é uma entrega",
        ))

    # ---- 3. placeholders por preencher -----------------------------------
    verificacoes += 1
    minusculo = texto.lower()
    encontrados = [p for p in PLACEHOLDERS if p in minusculo]
    if encontrados:
        achados.append(Achado(
            "placeholder_por_preencher",
            "o artefacto ainda tem marcas de modelo por preencher: "
            + ", ".join(encontrados[:4]),
        ))

    # ---- 4. ancoragem (factos de Moçambique) ------------------------------
    verificacoes += 1
    problemas = grounding.problemas(texto)
    if problemas:
        achados.append(Achado(
            "alucinacao_de_factos",
            "factos errados para Moçambique: " + "; ".join(problemas[:4]),
        ))

    # ---- 5. campos obrigatórios ------------------------------------------
    if campos_obrigatorios:
        verificacoes += 1
        faltam: List[str] = []
        for artefacto in uteis:
            if not isinstance(artefacto, dict):
                continue
            # Diagnósticos não são entregas.
            #
            # O Scout devolve sempre um artefacto `{"type": "scan", ...}` com
            # o relatório da varredura, além das propostas. Esse relatório não
            # tem — nem pode ter — `idea`/`cta`/`risks`: é o que se viu, não o
            # que se propõe. Aplicar-lhe os campos obrigatórios reprovava TODA
            # a execução do Scout, mesmo com propostas completas ao lado, e a
            # mensagem («faltam campos: cta, hypothesis, idea, risks») escondia
            # que a entrega estava bem.
            if _e_diagnostico(artefacto):
                continue
            for campo in campos_obrigatorios:
                if not artefacto.get(campo):
                    faltam.append(campo)
        if faltam:
            achados.append(Achado(
                "campos_em_falta",
                "faltam campos obrigatórios: " + ", ".join(sorted(set(faltam))[:6]),
            ))

    # ---- 6. preço sem proveniência ---------------------------------------
    verificacoes += 1
    for artefacto in uteis:
        if not isinstance(artefacto, dict):
            continue
        if "price_anchor_usd" not in artefacto:
            continue
        origem = str(artefacto.get("price_origin") or "")
        preco = artefacto.get("price_anchor_usd")
        if preco is not None and origem in ("", "desconhecido"):
            achados.append(Achado(
                "preco_sem_proveniencia",
                f"o artefacto traz o preço {preco} sem dizer de onde vem — "
                "um número sem origem é uma constante disfarçada de dado",
            ))
            break
        if preco is None and origem not in ("desconhecido", ""):
            achados.append(Achado(
                "preco_incoerente",
                f"origem «{origem}» mas sem preço — o artefacto contradiz-se",
            ))
            break

    return Veredicto(
        aprovado=not any(a.bloqueia for a in achados),
        achados=achados,
        verificacoes=verificacoes,
    )


def aplicar(resultado: Dict[str, Any], **kwargs) -> Dict[str, Any]:
    """Verifica um `SquadRunResult.to_dict()` e corrige o estado se preciso.

    Um resultado reprovado no harness **não pode sair como `completed`**.
    Passa a `awaiting_validation`, que é o estado honesto: o trabalho existe,
    não está aprovado, e um humano (ou o Juiz Eval) decide.

    Devolve um dicionário novo; não muta o original. Um harness com efeitos
    colaterais no objecto que verifica é impossível de testar.
    """
    veredicto = verificar(
        status=str(resultado.get("status") or ""),
        artefactos=list(resultado.get("artifacts") or []),
        campos_obrigatorios=kwargs.get("campos_obrigatorios"),
    )
    novo = dict(resultado)
    novo["harness"] = veredicto.to_dict()

    if not veredicto.aprovado and novo.get("status") == "completed":
        novo["status"] = "awaiting_validation"
        novo["summary"] = (
            f"{novo.get('summary') or ''} | NÃO concluído: {veredicto.resumo()}"
        ).strip(" |")
        bloqueios = list(novo.get("blockers") or [])
        bloqueios.extend(a.to_dict() for a in veredicto.bloqueantes)
        novo["blockers"] = bloqueios
        log.warning(
            "harness reprovou %s: %s",
            novo.get("squad_id"),
            veredicto.resumo(),
        )
    return novo

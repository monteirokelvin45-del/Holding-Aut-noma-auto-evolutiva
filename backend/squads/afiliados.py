"""Registo de programas de afiliados: o que cada um exige e quanto paga.

O que este módulo **não** faz: inscrever-se em nada, aceitar termos por
ninguém, nem inventar comissões. Os termos de um programa de afiliados são um
contrato entre o dono da conta e a plataforma; aceitá-los em nome de outra
pessoa não é automação, é assumir obrigações que não são minhas. Foi por isso
que a alavanca #4 ficou marcada «exige aprovação nominal» e continua assim.

O que faz, e serve para quê:

* guarda, por plataforma, **o que falta** para se poder integrar (conta,
  aprovação, id de afiliado, método de recebimento);
* calcula o valor líquido de uma comissão em USD **sem esconder as taxas**
  (um programa que paga 30% mas retém 15% de fee e paga por PayPal com 4,4% de
  taxa mais 0,30 fixos não paga 30%);
* recusa marcar como «pronto» um programa sem id de afiliado nem confirmação
  de aprovação — a confirmação é um campo que só o dono preenche.

Os números de taxa que aparecem aqui são os publicados pelos programas no
momento em que este ficheiro foi escrito, e estão como **valores por omissão
configuráveis**: se a plataforma mudar os termos (mudam), corrige-se aqui, e o
teste que compara com a realidade é o dono a olhar para o extracto. Um número
que não veio de um extracto não é um resultado — é uma expectativa.
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

DECLARACAO = (
    "Aviso de afiliação: algumas ligações nesta página são links de afiliado. "
    "Se comprares através delas, recebemos uma comissão sem custo adicional "
    "para ti. Só recomendamos produtos que usamos ou testámos."
)


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Programa:
    """Um programa de afiliados e o estado real da nossa relação com ele."""

    chave: str                     # gumroad, hotmart, amazon, ...
    nome: str
    comissao_pct: float            # o que o programa anuncia pagar
    taxa_plataforma_pct: float = 0.0
    taxa_recebimento_pct: float = 0.0
    taxa_recebimento_fixa_usd: float = 0.0
    moeda: str = "USD"
    paga_em_mocambique: bool = False
    # Só o dono preenche estes dois. Vazios = não integrado.
    id_afiliado: str = ""
    aprovado_em: str = ""
    requisitos: List[str] = field(default_factory=list)
    notas: str = ""

    # ------------------------------------------------------------- estado
    @property
    def pronto(self) -> bool:
        """Só é «pronto» com id E aprovação registada.

        Um id de afiliado sem aprovação é um id que ainda não paga nada — as
        plataformas dão o id no registo e só o activam depois de revisão. Pôr
        links de afiliado no ar antes da aprovação é trabalho que não rende e,
        em alguns programas, motivo de expulsão.
        """
        return bool(self.id_afiliado.strip()) and bool(self.aprovado_em.strip())

    def falta(self, configurado: bool) -> List[str]:
        """O que impede a integração, em português, por ordem de importância."""
        faltas: List[str] = []
        if not configurado:
            faltas.append("credenciais da plataforma não configuradas")
        if not self.aprovado_em:
            faltas.append("aprovação do programa (candidatura + revisão pela plataforma)")
        if not self.id_afiliado:
            faltas.append("id de afiliado")
        if not self.paga_em_mocambique:
            faltas.append(
                "método de recebimento para Moçambique — a maioria paga por "
                "PayPal, que não transfere para bancos moçambicanos"
            )
        return faltas

    # -------------------------------------------------------------- contas
    def liquido(self, bruto_usd: float) -> Dict[str, float]:
        """Quanto sobra de uma comissão, com as taxas todas à vista."""
        bruto = max(0.0, float(bruto_usd))
        comissao = bruto * (self.comissao_pct / 100.0)
        apos_plataforma = comissao * (1 - self.taxa_plataforma_pct / 100.0)
        apos_recebimento = apos_plataforma * (1 - self.taxa_recebimento_pct / 100.0)
        liquido = max(0.0, apos_recebimento - self.taxa_recebimento_fixa_usd)
        return {
            "venda_usd": round(bruto, 2),
            "comissao_usd": round(comissao, 2),
            "apos_taxa_plataforma_usd": round(apos_plataforma, 2),
            "apos_taxa_recebimento_usd": round(apos_recebimento, 2),
            "liquido_usd": round(liquido, 2),
            # A percentagem efectiva é o número que interessa. «30%» anunciado
            # com estas taxas fica em ~24%: é essa a diferença entre uma
            # expectativa e uma conta.
            "efectiva_pct": round((liquido / bruto) * 100.0, 1) if bruto else 0.0,
        }

    def to_dict(self, configurado: bool = False) -> Dict[str, Any]:
        return {
            "chave": self.chave,
            "nome": self.nome,
            "pronto": self.pronto,
            "falta": self.falta(configurado),
            "comissao_pct": self.comissao_pct,
            "efectiva_pct": self.liquido(100.0)["efectiva_pct"],
            "paga_em_mocambique": self.paga_em_mocambique,
            "requisitos": self.requisitos,
            "notas": self.notas,
        }


# Os programas que o `settings` já conhece. As taxas são as publicadas; as de
# recebimento são as do PayPal para Moçambique (4,4% + 0,30 USD), porque é por
# lá que quase todos pagam.
CATALOGO: Dict[str, Programa] = {
    "gumroad": Programa(
        chave="gumroad",
        nome="Gumroad",
        comissao_pct=30.0,
        taxa_plataforma_pct=10.0,
        taxa_recebimento_pct=4.4,
        taxa_recebimento_fixa_usd=0.30,
        paga_em_mocambique=False,
        requisitos=["conta Gumroad", "token de acesso (API)", "PayPal ou conta bancária aceite"],
        notas="Pagamento por PayPal; a Gumroad não paga directamente em MZN.",
    ),
    "lemonsqueezy": Programa(
        chave="lemonsqueezy",
        nome="Lemon Squeezy",
        comissao_pct=30.0,
        taxa_plataforma_pct=5.0,
        taxa_recebimento_pct=4.4,
        taxa_recebimento_fixa_usd=0.30,
        paga_em_mocambique=False,
        requisitos=["loja aprovada", "chave de API", "conta de recebimento"],
        notas="Actua como merchant of record; a aprovação da loja é o passo lento.",
    ),
    "hotmart": Programa(
        chave="hotmart",
        nome="Hotmart",
        comissao_pct=40.0,
        taxa_plataforma_pct=0.0,
        taxa_recebimento_pct=0.0,
        paga_em_mocambique=False,
        requisitos=["conta de afiliado aprovada", "id de afiliado", "dados fiscais"],
        notas="Comissões altas em infoprodutos, mas o recebimento em Moçambique "
              "não está confirmado.",
    ),
    "amazon": Programa(
        chave="amazon",
        nome="Amazon Associates",
        comissao_pct=4.0,
        taxa_plataforma_pct=0.0,
        taxa_recebimento_pct=4.4,
        taxa_recebimento_fixa_usd=0.30,
        paga_em_mocambique=False,
        requisitos=["tag de associado", "3 vendas em 180 dias para manter a conta"],
        notas="Comissão baixa e exige vendas para não ser encerrada; só faz "
              "sentido com tráfego a sério.",
    ),
    "shopee": Programa(
        chave="shopee",
        nome="Shopee Affiliate",
        comissao_pct=5.0,
        paga_em_mocambique=False,
        requisitos=["id de afiliado", "conta Shopee na região do programa"],
        notas="Programas da Shopee são por país; Moçambique não está na lista.",
    ),
}


class GestorDeAfiliados:
    """Lê o estado real de cada programa e calcula o que renderia."""

    def __init__(self, caminho: Optional[Path] = None) -> None:
        self.caminho = Path(caminho) if caminho else None
        # Cópia PROFUNDA, não `{k: v}`: o `CATALOGO` é um dicionário de
        # dataclasses mutáveis, e uma cópia rasa partilhava os mesmos objectos.
        # O sintoma, apanhado por um teste que passava sozinho e falhava na
        # suíte: `registar_aprovacao("gumroad", ...)` num teste deixava a
        # gumroad «pronta» para todos os seguintes, e o teste que exige
        # «nada integrado» via lixo do teste anterior.
        self.programas = copy.deepcopy(CATALOGO)
        if self.caminho is not None and self.caminho.is_file():
            self._carregar_estado()

    def _carregar_estado(self) -> None:
        """Sobrepõe ao catálogo o que o dono já preencheu (id, aprovação)."""
        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))  # type: ignore[union-attr]
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("estado de afiliados ilegível (%s); a usar o catálogo", exc)
            return
        for chave, valores in (dados.get("programas") or {}).items():
            programa = self.programas.get(chave)
            if programa is None or not isinstance(valores, dict):
                continue
            for campo in ("id_afiliado", "aprovado_em", "notas"):
                if valores.get(campo):
                    setattr(programa, campo, str(valores[campo]))

    def registar_aprovacao(
        self, chave: str, id_afiliado: str, quando: str = ""
    ) -> Dict[str, Any]:
        """Marca um programa como aprovado — só depois de o dono o dizer.

        Recusa id vazio e recusa uma chave que não exista: gravar uma aprovação
        para um programa inexistente daria a impressão de progresso sem nada
        por trás.
        """
        programa = self.programas.get(chave)
        if programa is None:
            raise ValueError(
                f"Programa '{chave}' desconhecido. Conhecidos: {sorted(self.programas)}"
            )
        limpo = (id_afiliado or "").strip()
        if not limpo:
            raise ValueError("id de afiliado vazio: sem id não há comissão a receber")
        programa.id_afiliado = limpo
        programa.aprovado_em = quando.strip() or _agora()
        self._gravar()
        return programa.to_dict()

    def _gravar(self) -> None:
        if self.caminho is None:
            return
        dados = {
            "actualizado_em": _agora(),
            "programas": {
                chave: {
                    "id_afiliado": p.id_afiliado,
                    "aprovado_em": p.aprovado_em,
                    "notas": p.notas,
                }
                for chave, p in self.programas.items()
            },
        }
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self.caminho.write_text(
            json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def relatorio(self, configurados: Optional[Dict[str, bool]] = None) -> Dict[str, Any]:
        """O estado de todos, e o que mudaria se todos estivessem prontos."""
        configurados = configurados or {}
        prontos = [p for p in self.programas.values() if p.pronto]
        return {
            "prontos": [p.chave for p in prontos],
            "total": len(self.programas),
            "programas": [
                p.to_dict(configurados.get(p.chave, False))
                for p in sorted(self.programas.values(), key=lambda x: -x.comissao_pct)
            ],
            "declaracao": DECLARACAO,
            "aviso": (
                "Nenhum destes programas está integrado. A integração exige "
                "candidatura e aprovação nominais; aceitar termos em nome do "
                "dono não é automação."
            ),
        }

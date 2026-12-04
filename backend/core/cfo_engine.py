"""Motor de política financeira do CFO - AI Automaton Corp.

Regras invioláveis implementadas aqui:

* **Imposto de 5%** deduzido ANTES de qualquer divisão.
* **Fases de divisão** (sobre o líquido pós-imposto):
    - Fase 1 (receita mensal < US$ 1.500):  10% Dono / 20% Cofre / 70% Reinvestimento
    - Fase 2 (US$ 1.500 - US$ 15.000):      10% Dono / 40% Cofre / 50% Reinvestimento
    - Fase 3 (receita mensal > US$ 15.000): 50% Dono / 30% Cofre / 20% Reinvestimento
* **Pagamentos suportados**: M-Pesa (MZN), e-Mola (MZN), PayPal (USD/EUR), Wise.
* **Grounding**: País Moçambique, moeda local Metical (MZN/MT), moeda global USD.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Tuple

__all__ = [
    "GROUNDING",
    "TAX_RATE",
    "PHASE_SPLIT",
    "Phase",
    "PhaseSplit",
    "PaymentProvider",
    "ProviderProfile",
    "PROVIDERS",
    "DistributionResult",
    "WithdrawalPlan",
    "resolve_phase",
    "distribute_revenue",
    "convert_usd_to_mzn",
    "convert_mzn_to_usd",
    "plan_withdrawal",
    "DEFAULT_USD_MZN_RATE",
    "DEFAULT_USD_EUR_RATE",
]

# ----------------------------------------------------------------------
# Grounding obrigatório
# ----------------------------------------------------------------------
GROUNDING: Dict[str, str] = {
    "country": "Moçambique",
    "country_code": "MZ",
    "local_currency": "MZN",
    "local_currency_name": "Metical",
    "local_currency_symbol": "MT",
    "global_currency": "USD",
    "company": "AI Automaton Corp",
}

TAX_RATE: float = 0.05

# Taxas de câmbio configuráveis (referência de grounding; sobrescrevíveis por teste/API).
DEFAULT_USD_MZN_RATE: float = 64.00
DEFAULT_USD_EUR_RATE: float = 0.92


class Phase(str, Enum):
    """Fases de distribuição de lucro conforme a receita mensal bruta em USD."""

    PHASE_1 = "PHASE_1"
    PHASE_2 = "PHASE_2"
    PHASE_3 = "PHASE_3"


@dataclass(frozen=True)
class PhaseSplit:
    """Frações do líquido pós-imposto destinadas a Dono, Cofre e Reinvestimento."""

    owner: float
    vault: float
    reinvestment: float


PHASE_SPLIT: Dict[Phase, PhaseSplit] = {
    Phase.PHASE_1: PhaseSplit(owner=0.10, vault=0.20, reinvestment=0.70),
    Phase.PHASE_2: PhaseSplit(owner=0.10, vault=0.40, reinvestment=0.50),
    Phase.PHASE_3: PhaseSplit(owner=0.50, vault=0.30, reinvestment=0.20),
}


def resolve_phase(monthly_gross_usd: float) -> Phase:
    """Determina a fase de divisão a partir da receita mensal bruta em USD.

    Fase 1: mensal < 1.500 | Fase 2: 1.500 a 15.000 (inclusive) | Fase 3: > 15.000.
    """
    if monthly_gross_usd < 0:
        raise ValueError("A receita mensal bruta não pode ser negativa.")
    if monthly_gross_usd < 1500.0:
        return Phase.PHASE_1
    if monthly_gross_usd <= 15000.0:
        return Phase.PHASE_2
    return Phase.PHASE_3


@dataclass
class DistributionResult:
    """Resultado da distribuição de uma receita segundo a política do CFO."""

    gross_usd: float
    tax_usd: float
    net_usd: float
    owner_usd: float
    vault_usd: float
    reinvestment_usd: float
    phase: Phase

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gross_usd": round(self.gross_usd, 2),
            "tax_usd": round(self.tax_usd, 2),
            "net_usd": round(self.net_usd, 2),
            "owner_usd": round(self.owner_usd, 2),
            "vault_usd": round(self.vault_usd, 2),
            "reinvestment_usd": round(self.reinvestment_usd, 2),
            "phase": self.phase.value,
            "split": {
                "owner": PHASE_SPLIT[self.phase].owner,
                "vault": PHASE_SPLIT[self.phase].vault,
                "reinvestment": PHASE_SPLIT[self.phase].reinvestment,
            },
            "grounding": dict(GROUNDING),
        }


def distribute_revenue(gross_usd: float, monthly_gross_usd: float) -> DistributionResult:
    """Aplica imposto de 5% e a divisão por fase sobre uma receita em USD.

    O centavo residual de arredondamento é sempre atribuído ao Reinvestimento,
    garantindo que owner + vault + reinvestment == net com precisão de centavo.
    """
    if gross_usd < 0:
        raise ValueError("A receita bruta não pode ser negativa.")
    monthly_phase = resolve_phase(monthly_gross_usd)
    split = PHASE_SPLIT[monthly_phase]

    tax_usd = round(gross_usd * TAX_RATE, 2)
    net_usd = round(gross_usd - tax_usd, 2)

    owner_usd = round(net_usd * split.owner, 2)
    vault_usd = round(net_usd * split.vault, 2)
    reinvestment_usd = round(net_usd - owner_usd - vault_usd, 2)

    return DistributionResult(
        gross_usd=round(gross_usd, 2),
        tax_usd=tax_usd,
        net_usd=net_usd,
        owner_usd=owner_usd,
        vault_usd=vault_usd,
        reinvestment_usd=reinvestment_usd,
        phase=monthly_phase,
    )


# ----------------------------------------------------------------------
# Provedores de pagamento (Moçambique + globais)
# ----------------------------------------------------------------------
class PaymentProvider(str, Enum):
    """Provedores de pagamento suportados pela holding."""

    MPESA = "M-Pesa"
    EMOLA = "e-Mola"
    PAYPAL = "PayPal"
    WISE = "Wise"


@dataclass(frozen=True)
class ProviderProfile:
    """Perfil operacional de um provedor de pagamento."""

    name: str
    currencies: Tuple[str, ...]
    fee_bps: int
    settlement_note: str


PROVIDERS: Dict[PaymentProvider, ProviderProfile] = {
    PaymentProvider.MPESA: ProviderProfile(
        name="M-Pesa",
        currencies=("MZN",),
        fee_bps=150,
        settlement_note="Carteira móvel Vodacom Moçambique, liquidação em Metical.",
    ),
    PaymentProvider.EMOLA: ProviderProfile(
        name="e-Mola",
        currencies=("MZN",),
        fee_bps=175,
        settlement_note="Carteira móvel Movitel Moçambique, liquidação em Metical.",
    ),
    PaymentProvider.PAYPAL: ProviderProfile(
        name="PayPal",
        currencies=("USD", "EUR"),
        fee_bps=290,
        settlement_note="Conta global PayPal, liquidação em USD ou EUR.",
    ),
    PaymentProvider.WISE: ProviderProfile(
        name="Wise",
        currencies=("USD", "EUR", "MZN", "GBP"),
        fee_bps=60,
        settlement_note="Transferência internacional multi-moeda com câmbio real.",
    ),
}


def convert_usd_to_mzn(amount_usd: float, rate: float = DEFAULT_USD_MZN_RATE) -> float:
    """Converte USD para Metical (MZN/MT) com a taxa configurável."""
    if amount_usd < 0:
        raise ValueError("O valor em USD não pode ser negativo.")
    if rate <= 0:
        raise ValueError("A taxa de câmbio USD/MZN deve ser positiva.")
    return round(amount_usd * rate, 2)


def convert_mzn_to_usd(amount_mzn: float, rate: float = DEFAULT_USD_MZN_RATE) -> float:
    """Converte Metical (MZN/MT) para USD com a taxa configurável."""
    if amount_mzn < 0:
        raise ValueError("O valor em MZN não pode ser negativo.")
    if rate <= 0:
        raise ValueError("A taxa de câmbio USD/MZN deve ser positiva.")
    return round(amount_mzn / rate, 2)


@dataclass
class WithdrawalPlan:
    """Plano de saque para um provedor, já com taxa e moeda alvo calculadas."""

    provider: PaymentProvider
    amount_usd: float
    target_currency: str
    gross_amount: float
    fee_amount: float
    net_amount: float
    rate_used: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider.value,
            "amount_usd": round(self.amount_usd, 2),
            "target_currency": self.target_currency,
            "gross_amount": round(self.gross_amount, 2),
            "fee_amount": round(self.fee_amount, 2),
            "net_amount": round(self.net_amount, 2),
            "rate_used": self.rate_used,
            "grounding": dict(GROUNDING),
        }


def plan_withdrawal(
    amount_usd: float,
    provider: PaymentProvider,
    target_currency: str | None = None,
    usd_mzn_rate: float = DEFAULT_USD_MZN_RATE,
    usd_eur_rate: float = DEFAULT_USD_EUR_RATE,
) -> WithdrawalPlan:
    """Monta um plano de saque validado para M-Pesa, e-Mola, PayPal ou Wise.

    M-Pesa e e-Mola liquidam obrigatoriamente em MZN; PayPal em USD/EUR;
    Wise em USD/EUR/MZN/GBP. A moeda alvo padrão é a primeira do provedor.
    """
    if amount_usd <= 0:
        raise ValueError("O valor do saque deve ser positivo.")
    profile = PROVIDERS[provider]
    currency = (target_currency or profile.currencies[0]).upper()
    if currency not in profile.currencies:
        raise ValueError(
            f"Moeda {currency} não suportada por {profile.name}. "
            f"Suportadas: {', '.join(profile.currencies)}."
        )

    if currency == "MZN":
        gross = convert_usd_to_mzn(amount_usd, usd_mzn_rate)
        rate_used = usd_mzn_rate
    elif currency == "EUR":
        gross = round(amount_usd * usd_eur_rate, 2)
        rate_used = usd_eur_rate
    else:
        gross = round(amount_usd, 2)
        rate_used = 1.0

    fee = round(gross * profile.fee_bps / 10000.0, 2)
    net = round(gross - fee, 2)
    return WithdrawalPlan(
        provider=provider,
        amount_usd=round(amount_usd, 2),
        target_currency=currency,
        gross_amount=gross,
        fee_amount=fee,
        net_amount=net,
        rate_used=rate_used,
    )

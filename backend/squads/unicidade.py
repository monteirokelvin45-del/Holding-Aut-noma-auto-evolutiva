"""O portfólio vivo não pode repetir-se a si mesmo.

O Presidente viu sete unidades na app e três delas eram a mesma ideia:

    «Guia prático de freelancing para jovens de»
    «Guia practico de freelancing para jovens de»
    «Guia prático de freelancing em Moçambique»

O método que devia impedir isto chama-se ``ensure_not_repeated`` — mas só
consultava o **cemitério** (negócios que já morreram). Nunca olhava para as
unidades **vivas**. Duas unidades activas podiam ter o mesmo nome e o portão
dizia que estava tudo bem.

Isto não é cosmético: sete unidades à venda que são o mesmo livro dividem o
mesmo público, e nenhuma vende. É o negócio a canibalizar-se a si próprio.

A verificação nova compara com o que está **activo** no portefólio. O
cemitério continua a ser verificado primeiro (uma ideia morta é pior), mas
agora há um segundo portão.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.core.shared_memory import similarity_score
from backend.core.vault_store import SQUAD_METRICS, vault

# Limiar para considerar que duas unidades vivas são a mesma ideia.
# Mais alto do que o do cemitério (0.35): aqui queremos travar duplicados
# óbvios, não impedir variantes legítimas («guia para iniciantes» vs
# «guia avançado»). 0.55 apanha as três do Presidente e deixa passar
# variações com conteúdo diferente.
LIMIAR_DUPLICADO = 0.55


def unidades_activas() -> List[Dict[str, Any]]:
    """Esquadrões activos registados no portefólio."""
    try:
        data = vault.read(SQUAD_METRICS) or {}
    except Exception:  # noqa: BLE001 — um cofre ilegível não pode parar a produção
        return []
    squads = data.get("squads") or {}
    if not isinstance(squads, dict):
        return []
    return [
        s for s in squads.values()
        if isinstance(s, dict) and s.get("status") == "active"
    ]


def texto_da_unidade(unidade: Dict[str, Any]) -> str:
    """O que identifica uma unidade para efeitos de comparação."""
    partes = [
        str(unidade.get("name") or ""),
        str(unidade.get("niche") or ""),
        str(unidade.get("type") or ""),
    ]
    return " ".join(p for p in partes if p).strip()


def encontrar_duplicado(
    ideia: str,
    nicho: str,
    *,
    ignorar_id: Optional[str] = None,
    limiar: float = LIMIAR_DUPLICADO,
) -> Optional[Dict[str, Any]]:
    """Devolve a unidade viva mais parecida, se passar do limiar.

    ``ignorar_id`` serve para uma unidade não colidir consigo própria quando
    é re-executada.
    """
    candidato = " ".join(p for p in (ideia, nicho) if p).strip()
    if not candidato:
        return None

    melhor: Optional[Dict[str, Any]] = None
    melhor_score = 0.0
    for unidade in unidades_activas():
        if ignorar_id and unidade.get("id") == ignorar_id:
            continue
        referencia = texto_da_unidade(unidade)
        if not referencia:
            continue
        score = similarity_score(candidato, referencia)["final"]
        if score > melhor_score:
            melhor_score = score
            melhor = unidade

    if melhor is None or melhor_score < limiar:
        return None
    return {
        "unidade": melhor,
        "similaridade": round(melhor_score, 4),
        "limiar": limiar,
    }

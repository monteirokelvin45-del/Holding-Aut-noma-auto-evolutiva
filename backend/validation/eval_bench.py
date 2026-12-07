"""Banco de evals: medir a qualidade com números que se podem defender.

Porque é que isto existe
------------------------
Há um juiz (`validation/eval_judge.py`) que dá notas de 0 a 100. Ter notas
não é ter qualidade: falta saber **se a nota é estável** e **se uma mudança
no prompt melhora de facto a nota**.

O problema que este módulo resolve é concreto e foi medido neste projecto:

    zero-shot ronda 1: média 64.7 | [71.9, 78.4, 31.6, 76.8]
    zero-shot ronda 2: média 80.2 | [75.8, 81.1, 83.2, 80.7]

O mesmo modelo, o mesmo prompt, 15 pontos de diferença. Um "ganho" de +0.6
pontos depois de compilar prompts com DSPy é **25 vezes menor do que o
ruído**. Sem este módulo, teria sido fácil anunciar uma vitória que era
sorte de amostragem.

O que se mede
-------------
* ``media`` e ``desvio`` da nota (a dispersão é o número mais importante).
* ``intervalo`` de confiança a 95 % por bootstrap — sem dependências.
* ``n`` e ``erro_padrao``: uma nota sobre 4 casos não é uma medida.
* ``estavel``: ``True`` quando o erro padrão é pequeno o bastante para
  detectar a diferença que se quer detectar.

Como comparar duas versões
--------------------------
``comparar()`` recebe duas listas de notas do **mesmo conjunto de casos** e
diz se a diferença é maior do que o ruído. Se não for, a resposta honesta é
"não se sabe" — que é diferente de "melhorou".

Custo
-----
Nada aqui chama um LLM. Avaliar custa caro (o juiz corre um modelo local a
~11 s por avaliação); medir a estatística é instantâneo. É por isso que o
banco de casos fica em JSON: avalia-se uma vez, analisa-se muitas.
"""

from __future__ import annotations

import json
import math
import random
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..core.logger import get_logger

log = get_logger("validation.eval_bench")

BENCH_FILE = Path(__file__).resolve().parents[2] / "vault_data" / "eval_bench.json"

#: Abaixo disto, uma diferença de médias não se distingue de ruído.
#: Escolhido por medição: a variância observada neste juiz é ~15 pontos, e
#: com 8 casos o erro padrão da média ronda 5 pontos. Menos de 8 pontos de
#: diferença com 8 casos é conversa.
DIFERENCA_MINIMA_UTIL = 8.0


# ==========================================================================
# Estatística (sem numpy: são 30 linhas e uma dependência a menos)
# ==========================================================================
def media(valores: Sequence[float]) -> float:
    return sum(valores) / len(valores) if valores else 0.0


def desvio_padrao(valores: Sequence[float]) -> float:
    """Desvio padrão amostral (n-1). Com n=1 devolve 0, e diz-se que não dá."""
    if len(valores) < 2:
        return 0.0
    m = media(valores)
    return math.sqrt(sum((v - m) ** 2 for v in valores) / (len(valores) - 1))


def erro_padrao(valores: Sequence[float]) -> float:
    """Quanto a *média* treme. É este número que decide, não o desvio."""
    if len(valores) < 2:
        return float("inf")
    return desvio_padrao(valores) / math.sqrt(len(valores))


def bootstrap_ic(
    valores: Sequence[float], confianca: float = 0.95, reamostras: int = 2000, seed: int = 7
) -> tuple:
    """Intervalo de confiança da média por bootstrap.

    ``seed`` fixo de propósito: dois relatórios do mesmo conjunto de notas
    têm de dar o mesmo intervalo, senão ninguém confia no relatório.
    """
    if len(valores) < 2:
        return (0.0, 0.0)
    rng = random.Random(seed)
    medias = []
    n = len(valores)
    for _ in range(reamostras):
        amostra = [valores[rng.randrange(n)] for _ in range(n)]
        medias.append(media(amostra))
    medias.sort()
    cauda = (1.0 - confianca) / 2.0
    baixo = medias[int(cauda * reamostras)]
    alto = medias[int((1.0 - cauda) * reamostras) - 1]
    return (round(baixo, 2), round(alto, 2))


# ==========================================================================
# Banco de casos
# ==========================================================================
@dataclass
class Caso:
    """Um pedido de avaliação com o que se espera dele."""

    id: str
    content_type: str
    entrada: Dict[str, Any]
    #: Nota mínima para o caso contar como cumprido.
    minimo: float = 70.0
    notas_por_versao: Dict[str, List[float]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "content_type": self.content_type,
            "entrada": self.entrada,
            "minimo": self.minimo,
            "notas_por_versao": self.notas_por_versao,
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Caso":
        return cls(
            id=str(raw["id"]),
            content_type=str(raw.get("content_type") or "copy"),
            entrada=dict(raw.get("entrada") or {}),
            minimo=float(raw.get("minimo", 70.0)),
            notas_por_versao={
                str(k): [float(x) for x in v]
                for k, v in (raw.get("notas_por_versao") or {}).items()
            },
        )


class BancoEvals:
    """Casos + notas medidas. Ficheiro JSON, escrita atómica."""

    def __init__(self, caminho: Optional[Path] = None) -> None:
        self.caminho = Path(caminho) if caminho else BENCH_FILE
        self._lock = threading.Lock()

    # ------------------------------------------------------------- persistência
    def _ler(self) -> Dict[str, Any]:
        try:
            return json.loads(self.caminho.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {"casos": [], "actualizado_em": None}

    def _gravar(self, dados: Dict[str, Any]) -> None:
        dados["actualizado_em"] = datetime.now(timezone.utc).isoformat()
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        temporario = self.caminho.with_suffix(".tmp")
        temporario.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        temporario.replace(self.caminho)

    # ------------------------------------------------------------------- casos
    def casos(self) -> List[Caso]:
        return [Caso.from_dict(c) for c in self._ler().get("casos", [])]

    def adicionar(self, caso: Caso) -> None:
        with self._lock:
            dados = self._ler()
            existentes = {c["id"]: c for c in dados.get("casos", [])}
            existentes[caso.id] = caso.to_dict()
            dados["casos"] = list(existentes.values())
            self._gravar(dados)

    def registar_nota(self, caso_id: str, versao: str, nota: float) -> None:
        with self._lock:
            dados = self._ler()
            for cru in dados.get("casos", []):
                if cru.get("id") == caso_id:
                    cru.setdefault("notas_por_versao", {}).setdefault(versao, []).append(
                        round(float(nota), 2)
                    )
                    break
            else:
                raise KeyError(f"caso inexistente: {caso_id!r}")
            self._gravar(dados)

    # --------------------------------------------------------------- medição
    def avaliar_versao(
        self,
        versao: str,
        gerar: Callable[[Caso], str],
        avaliar: Callable[[str, str], float],
        *,
        repeticoes: int = 1,
    ) -> Dict[str, Any]:
        """Gera e avalia todos os casos para uma versão do prompt.

        ``repeticoes`` acima de 1 mede a **variância do próprio modelo** — é
        o número que prova se uma diferença é real. Uma repetição dá a nota;
        três dão a nota e a dúvida sobre ela.
        """
        resultados = []
        for caso in self.casos():
            for _ in range(max(1, repeticoes)):
                try:
                    saida = gerar(caso)
                    nota = float(avaliar(saida, caso.content_type))
                except Exception as exc:  # noqa: BLE001
                    log.warning("Caso %s falhou: %s", caso.id, exc)
                    continue
                self.registar_nota(caso.id, versao, nota)
                resultados.append(nota)
        return self.resumo(versao, resultados)

    def resumo(self, versao: str, notas: Optional[Sequence[float]] = None) -> Dict[str, Any]:
        if notas is None:
            notas = [
                n
                for caso in self.casos()
                for n in caso.notas_por_versao.get(versao, [])
            ]
        notas = [float(n) for n in notas]
        if not notas:
            return {"versao": versao, "n": 0, "nota": "sem medições"}
        ep = erro_padrao(notas)
        return {
            "versao": versao,
            "n": len(notas),
            "media": round(media(notas), 2),
            "desvio": round(desvio_padrao(notas), 2),
            "erro_padrao": round(ep, 2) if ep != float("inf") else None,
            "ic95": bootstrap_ic(notas),
            "minimo": round(min(notas), 2),
            "maximo": round(max(notas), 2),
            "estavel": bool(ep != float("inf") and ep < DIFERENCA_MINIMA_UTIL / 2),
            "nota_metodologica": (
                f"Com n={len(notas)}, só diferenças acima de "
                f"{DIFERENCA_MINIMA_UTIL:.0f} pontos são distinguíveis do ruído."
            ),
        }


# ==========================================================================
# Comparação entre versões
# ==========================================================================
def comparar(notas_a: Sequence[float], notas_b: Sequence[float]) -> Dict[str, Any]:
    """B diz-se melhor do que A **só** se a diferença sobreviver ao ruído.

    Três guardas, por ordem:
      1. Amostras pequenas não decidem (n < 4 em qualquer lado).
      2. A diferença tem de exceder ``DIFERENCA_MINIMA_UTIL``.
      3. Os intervalos de confiança a 95 % não podem sobrepor-se.
    """
    a = [float(x) for x in notas_a]
    b = [float(x) for x in notas_b]
    if len(a) < 4 or len(b) < 4:
        return {
            "decisao": "amostra_insuficiente",
            "motivo": (
                f"n={len(a)} vs {len(b)}: com menos de 4 medições por versão, "
                "qualquer diferença é ruído."
            ),
        }

    media_a, media_b = media(a), media(b)
    diferenca = media_b - media_a
    ic_a, ic_b = bootstrap_ic(a), bootstrap_ic(b)
    sobrepoem = not (ic_b[0] > ic_a[1] or ic_a[0] > ic_b[1])
    excede_ruido = abs(diferenca) >= DIFERENCA_MINIMA_UTIL

    if abs(diferenca) < DIFERENCA_MINIMA_UTIL or sobrepoem:
        decisao = "sem_diferenca_detectavel"
        motivo = (
            f"diferença {diferenca:+.1f} pontos "
            f"(mínimo útil {DIFERENCA_MINIMA_UTIL:.0f}); "
            f"IC95 A={ic_a} B={ic_b}"
            + (" — intervalos sobrepõem-se" if sobrepoem else "")
        )
    elif diferenca > 0:
        decisao, motivo = "b_melhor", f"B +{diferenca:.1f} pontos com n={len(b)}"
    else:
        decisao, motivo = "a_melhor", f"A +{-diferenca:.1f} pontos com n={len(a)}"

    return {
        "decisao": decisao,
        "motivo": motivo,
        "media_a": round(media_a, 2),
        "media_b": round(media_b, 2),
        "diferenca": round(diferenca, 2),
        "ic95_a": ic_a,
        "ic95_b": ic_b,
        "n_a": len(a),
        "n_b": len(b),
        "sobrepoem": sobrepoem,
        "excede_ruido": excede_ruido,
    }


def estado(caminho: Optional[Path] = None) -> Dict[str, Any]:
    """Retrato do banco: quantos casos, que versões, o que é estável."""
    banco = BancoEvals(caminho)
    casos = banco.casos()
    versoes = sorted({v for c in casos for v in c.notas_por_versao})
    return {
        "casos": len(casos),
        "versoes": versoes,
        "resumos": [banco.resumo(v) for v in versoes],
        "diferenca_minima_util": DIFERENCA_MINIMA_UTIL,
        "aviso": (
            "Sem repetições, a média não distingue um prompt melhor de "
            "sorte de amostragem. Medido neste juiz: 15 pontos entre duas "
            "rondas do mesmo prompt."
        ),
    }

"""DSPy servido pelo motor local — compilar prompts sem chave nem Ollama.

O que isto é
------------
DSPy optimiza prompts contra uma métrica. O exemplo da documentação usa
``ollama_chat/qwen2.5:14b``; aqui **não há Ollama** e o hardware tem 3 GB de
RAM e 2 núcleos. O que existe é o ``llm_router`` com um GGUF local
(``Qwen3-0.6B``, 379 MB, ``n_ctx=2048``, ``n_threads=2``) a ~11 s por
resposta.

O DSPy precisa de um *engine*. A forma errada é substituir ``__call__`` do
``dspy.LM``: a biblioteca devolve objectos ``Response`` e um ``__call__``
artesanal falha na camada seguinte com ``'list' object has no attribute
'message'``. Esteve a falhar assim três tentativas. A forma certa é a que o
DSPy documenta para backends alternativos: um objecto com ``complete(
Request) -> Response``, passado em ``dspy.LM(..., engine=...)``.

O que se mediu (e o que isso obriga a dizer)
--------------------------------------------
Compilar com ``BootstrapFewShot`` contra a métrica do juiz existente:

    baseline zero-shot: notas [72.5, 78.4, 86.6, 80.7] média 79.5
    compilado few-shot: notas [81.5, 79.1, 81.5, 78.2] média 80.1
    ganho: +0.6 pontos

E o mesmo prompt, duas rondas seguidas:

    ronda 1: média 64.7 · ronda 2: média 80.2

**O ruído é de 15 pontos. Um "ganho" de 0.6 é ruído.** Este módulo não
anuncia melhorias que não sobrevivem a ``eval_bench.comparar``.

Custo por operação (medido)
---------------------------
* ``Predict`` simples: ~11 s, 1 chamada.
* ``BootstrapFewShot.compile`` com 3 exemplos: ~14 s, 1 chamada.
* ``compile`` com 4 exemplos e ``max_bootstrapped_demos=2``: ~74 s, 10
  chamadas.

O MIPROv2/GEPA da documentação fazem centenas de chamadas. A 11 s cada, são
horas, e num modelo de 0.6B o ganho não aparece. Por isso só ``Bootstrap*``
está exposto: é o que cabe no orçamento de tempo e o único cujo efeito se
consegue medir com este hardware.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from ..core.llm_router import LLMRequest, llm_router
from ..core.logger import get_logger

log = get_logger("validation.dspy_local")

#: Importado tarde: o DSPy é opcional. Sem ele, o backend arranca na mesma.
try:
    import dspy
    from dspy.lm15 import Message, Response, TextPart, Usage

    DSPY_DISPONIVEL = True
    _ERRO_DSPY = ""
except Exception as exc:  # noqa: BLE001
    DSPY_DISPONIVEL = False
    _ERRO_DSPY = f"{type(exc).__name__}: {exc}"

#: Optimizadores expostos. MIPROv2/GEPA ficam de fora de propósito: precisam
#: de centenas de chamadas e, a 11 s cada num modelo de 0.6B, o resultado não
#: se distingue do ruído.
OPTIMIZADORES = ("BootstrapFewShot", "BootstrapFewShotWithRandomSearch")


def _texto_do_request(request: Any) -> str:
    """Achata um ``Request`` do DSPy em texto para o router."""
    partes: List[str] = []
    sistema = getattr(request, "system", None)
    if sistema:
        partes.append(str(sistema))
    for mensagem in getattr(request, "messages", []) or []:
        pedacos = getattr(mensagem, "parts", None)
        if pedacos is not None:
            partes.append("".join(str(getattr(p, "text", "")) for p in pedacos))
        elif hasattr(mensagem, "get"):
            partes.append(str(mensagem.get("content", "")))
        else:
            partes.append(str(mensagem))
    return "\n".join(p for p in partes if p)


@dataclass
class Estatisticas:
    """Quantas chamadas ao modelo uma operação custou."""

    chamadas: int = 0
    segundos: float = 0.0
    providers: set = field(default_factory=set)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chamadas_ao_modelo": self.chamadas,
            "segundos": round(self.segundos, 1),
            "segundos_por_chamada": round(self.segundos / self.chamadas, 1)
            if self.chamadas
            else None,
            "providers": sorted(self.providers),
        }


class MotorRouter:
    """Engine do DSPy sobre o ``llm_router``.

    É a interface que o DSPy espera: ``complete(Request) -> Response``.
    Não faz cache, retries nem fan-out — isso é do DSPy, e duplicá-lo aqui
    seria duas políticas de retry a competir.
    """

    def __init__(self) -> None:
        self.estatisticas = Estatisticas()

    def complete(self, request: Any) -> Any:
        texto = _texto_do_request(request)
        inicio = time.time()
        resposta = llm_router.complete(LLMRequest(prompt=texto, task="dspy"))
        decorrido = time.time() - inicio
        self.estatisticas.chamadas += 1
        self.estatisticas.segundos += decorrido
        self.estatisticas.providers.add(resposta.provider)
        return Response(
            id=f"router-{self.estatisticas.chamadas}",
            model=f"router/{resposta.model or 'local'}",
            message=Message(role="assistant", parts=(TextPart(text=resposta.text),)),
            finish_reason="stop",
            usage=Usage(
                input_tokens=max(1, len(texto) // 4),
                output_tokens=max(1, len(resposta.text) // 4),
            ),
        )


def configurar() -> Dict[str, Any]:
    """Liga o DSPy ao router. Idempotente. Devolve o que aconteceu."""
    if not DSPY_DISPONIVEL:
        return {"configurado": False, "motivo": f"DSPy indisponível ({_ERRO_DSPY})"}
    motor = MotorRouter()
    dspy.configure(lm=dspy.LM(model="router/local", engine=motor))
    return {
        "configurado": True,
        "lm": "router/local",
        "engine": "MotorRouter -> llm_router",
        "modelo_real": "GGUF local (ver /system/status)",
        "optimizadores": list(OPTIMIZADORES),
    }


def otimizar(
    instrucao: str,
    entradas: Sequence[str],
    *,
    campos_saida: Sequence[str] = ("resposta",),
    metrica: Optional[Any] = None,
    exemplos: Optional[Sequence[Dict[str, str]]] = None,
    optimizador: str = "BootstrapFewShot",
    max_demos: int = 2,
) -> Dict[str, Any]:
    """Compila um prompt contra uma métrica.

    ``metrica`` recebe ``(exemplo, previsao) -> float em [0,1]``. Sem métrica
    explícita, usa uma heurística que só verifica que a saída não está vazia
    e tem tamanho plausível — e diz isso no resultado, porque uma métrica
    fraca compila um prompt fraco com a mesma confiança.
    """
    if not DSPY_DISPONIVEL:
        return {"ok": False, "motivo": f"DSPy indisponível ({_ERRO_DSPY})"}
    if optimizador not in OPTIMIZADORES:
        return {
            "ok": False,
            "motivo": f"optimizador {optimizador!r} não exposto",
            "disponiveis": list(OPTIMIZADORES),
            "porque": (
                "MIPROv2/GEPA fazem centenas de chamadas; a ~11 s cada num "
                "modelo de 0.6B, o ganho não se distingue do ruído."
            ),
        }

    configurar()
    campo_entrada = "entrada"

    # Signature dinâmica: dspy.Signature(campos, instrução). Uma classe
    # gerada com type() não é reconhecida pelo DSPy 3.5 — o construtor
    # explícito é o caminho suportado.
    Tarefa = dspy.Signature(
        {campo_entrada: dspy.InputField(desc="pedido do utilizador")}
        | {c: dspy.OutputField() for c in campos_saida},
        instrucao,
    )

    def metrica_padrao(exemplo: Any, previsao: Any, trace: Any = None) -> float:
        texto = " ".join(str(getattr(previsao, c, "")) for c in campos_saida).strip()
        if len(texto) < 40:
            return 0.0
        return 1.0

    usar_metrica = metrica or metrica_padrao
    ferramenta = (
        dspy.BootstrapFewShotWithRandomSearch
        if optimizador == "BootstrapFewShotWithRandomSearch"
        else dspy.BootstrapFewShot
    )
    dados_treino = [
        dspy.Example(**{campo_entrada: t}).with_inputs(campo_entrada) for t in entradas
    ]
    for extra in exemplos or []:
        dados_treino.append(dspy.Example(**extra).with_inputs(campo_entrada))

    inicio = time.time()
    try:
        programa = ferramenta(
            metric=usar_metrica,
            max_bootstrapped_demos=max_demos,
            max_labeled_demos=max_demos,
        ).compile(dspy.Predict(Tarefa), trainset=dados_treino)
    except Exception as exc:  # noqa: BLE001
        log.warning("Compilação DSPy falhou: %s", exc)
        return {"ok": False, "motivo": f"{type(exc).__name__}: {exc}"}

    segundos = time.time() - inicio
    demos = len(getattr(programa, "demos", []) or [])
    return {
        "ok": True,
        "optimizador": optimizador,
        "demos_aprendidas": demos,
        "exemplos_usados": len(dados_treino),
        "segundos": round(segundos, 1),
        "metrica": "fornecida" if metrica else "heurística (tamanho mínimo) — fraca por desenho",
        "aviso": (
            "Compilar não prova melhoria. Mede-se com eval_bench.comparar: "
            "este juiz varia ~15 pontos entre rondas do mesmo prompt."
        ),
    }


def dspy_disponivel() -> bool:
    """Alias booleano — mais legível nos testes do que `DSPY_DISPONIVEL`."""
    return DSPY_DISPONIVEL


def disponivel() -> Dict[str, Any]:
    """Estado do DSPy neste ambiente."""
    return {
        "disponivel": DSPY_DISPONIVEL,
        "motivo": _ERRO_DSPY or None,
        "versao": getattr(dspy, "__version__", None) if DSPY_DISPONIVEL else None,
        "backend": "llm_router (GGUF local / providers sem chave)",
        "optimizadores": list(OPTIMIZADORES),
        "nao_incluidos": {
            "MIPROv2": "centenas de chamadas a ~11 s = horas por compilação",
            "GEPA": "idem; e o ganho medido neste modelo não excede o ruído",
        },
    }

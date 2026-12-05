"""Vigia dos modelos de linguagem: mantém as AIs vivas, e diz quando não estão.

O problema, dito sem rodeios
============================

Este sistema tem nove provedores de LLM declarados e **zero chaves de API**,
por decisão do dono. A cadeia de fallback está bem feita: quando nenhum provedor
de rede responde, o router cai para um motor heurístico local e devolve sempre
uma ``LLMResponse``. O sistema nunca rebenta.

Mas há uma diferença entre **não rebentar** e **estar vivo**, e o produto estava
a escondê-la:

* ``LLMResponse.is_llm`` é ``False`` quando o texto veio da heurística;
* o ``crew_bridge`` já propaga esse campo;
* ninguém o usa para nada. O ``/system/status`` mostrava os provedores como
  «pronto», o ciclo continuava, e o resultado era texto de enchimento —
  ``«[MOTOR LOCAL — SEM LLM] Tarefa: general. Resumo: …»`` — com ar de sucesso.

Uma IA que finge que trabalhou é pior do que uma IA que falha: o dono lê a
saída, acredita, e age sobre ela.

O que este módulo faz
=====================

1. **Sonda** os provedores sem chave (``llm7``, ``pollinations``) com uma
   pergunta de controlo e regista se responderam *de facto*. Corre no CI, não
   em cada pedido — não se gasta o limite de ninguém a olhar para um mostrador.

2. **Publica um veredicto** por provedor: ``vivo``, ``morto`` ou ``nao_sondado``.
   ``nao_sondado`` é um estado legítimo e é dito como tal; o que não se faz é
   chamar «pronto» ao que nunca se testou.

3. **Persiste o histórico** num ficheiro versionável, para que o estado das AIs
   ao longo do tempo seja um facto registado e não uma memória.

O que este módulo **não** faz
=============================

Não mente. Se todos os provedores estiverem mortos, o veredicto é
``sem_llm`` e o produto tem de o mostrar. É esse o ponto.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

__all__ = [
    "SondaProvedor",
    "RelatorioIA",
    "sondar_provedores",
    "carregar_historico",
    "gravar_historico",
]

#: Pergunta de controlo. Tem de ter uma resposta curta e verificável para que
#: um provedor que devolva lixo (ou uma página de erro com HTTP 200) seja
#: apanhado. Já aconteceu neste projecto: ``models.github.ai`` devolvia
#: ``200 text/plain "OK"`` para **qualquer** pedido, incluindo um modelo
#: inexistente e um caminho que não existe.
PERGUNTA_CONTROLO = "Responde apenas com a palavra: VIVO"
RESPOSTA_ESPERADA = "vivo"


@dataclass
class SondaProvedor:
    """Resultado de uma sonda a um provedor."""

    nome: str
    estado: str  # "vivo" | "morto" | "nao_sondado"
    latencia_ms: Optional[float] = None
    resposta: str = ""
    erro: str = ""

    @property
    def vivo(self) -> bool:
        return self.estado == "vivo"


@dataclass
class RelatorioIA:
    """Veredicto agregado sobre a sobrevivência das AIs."""

    quando: str
    veredicto: str  # "llm_vivo" | "sem_llm" | "nao_sondado"
    sondas: List[SondaProvedor] = field(default_factory=list)
    nota: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "quando": self.quando,
            "veredicto": self.veredicto,
            "nota": self.nota,
            "sondas": [asdict(s) for s in self.sondas],
        }


def _decisao(resposta: str) -> bool:
    """A resposta parece mesmo de um modelo vivo?

    Exigente de propósito. Um provedor que devolva ``""``, uma página HTML de
    erro, ou um JSON de erro com HTTP 200 tem de contar como morto.
    """
    limpo = (resposta or "").strip().lower()
    if not limpo:
        return False
    if len(limpo) > 200:  # resposta de controlo não deve ser longa
        return False
    if limpo.startswith("<") or "html" in limpo[:40]:
        return False
    return RESPOSTA_ESPERADA in limpo or "vivo" in limpo


def sondar_provedores(
    nomes: Optional[List[str]] = None,
    *,
    max_tokens: int = 16,
    timeout_s: float = 20.0,
) -> RelatorioIA:
    """Sonda os provedores sem chave e devolve um veredicto honesto.

    ``nomes`` limita a sonda (útil em teste). Por omissão sonda os dois
    provedores de rede que não exigem credenciais.
    """
    from backend.core.llm_router import LLMRequest, LLMRouter

    alvos = nomes or ["llm7", "pollinations"]
    router = LLMRouter()
    sondas: List[SondaProvedor] = []

    for nome in alvos:
        inicio = time.monotonic()
        try:
            # Chama-se o cliente do provedor directamente, e não ``complete()``.
            #
            # ``complete()`` percorre a cadeia toda: se a pollinations estiver
            # morta, o resultado vem do motor local e não se distingue «a
            # pollinations falhou» de «a pollinations respondeu». Para saber se
            # *cada* provedor está vivo é preciso isolar cada um — e o custo é
            # o mesmo, um único pedido de 16 tokens.
            pedido = LLMRequest(
                prompt=PERGUNTA_CONTROLO,
                max_tokens=max_tokens,
                temperature=0.0,
                agent_id="vigia",
            )
            prompt, system = pedido.build_prompt()
            resposta = router._call_sem_chave(pedido, prompt, system, nome)
            latencia = (time.monotonic() - inicio) * 1000.0

            vivo = bool(resposta.is_llm) and _decisao(resposta.text)
            sondas.append(
                SondaProvedor(
                    nome=nome,
                    estado="vivo" if vivo else "morto",
                    latencia_ms=round(latencia, 1),
                    resposta=(resposta.text or "")[:120],
                    erro="" if vivo else (resposta.error or "resposta não convincente")[:200],
                )
            )
        except Exception as exc:  # rede, TLS, parsing — tudo conta como morto
            sondas.append(
                SondaProvedor(
                    nome=nome,
                    estado="morto",
                    latencia_ms=round((time.monotonic() - inicio) * 1000.0, 1),
                    erro=f"{type(exc).__name__}: {exc}"[:200],
                )
            )

    vivos = [s for s in sondas if s.vivo]
    if vivos:
        veredicto = "llm_vivo"
        nota = (
            f"{len(vivos)} de {len(sondas)} provedores sem chave responderam "
            "a uma pergunta de controlo."
        )
    else:
        veredicto = "sem_llm"
        nota = (
            "Nenhum provedor de rede respondeu. O sistema continua a funcionar, "
            "mas o texto produzido é heurística local, NÃO raciocínio de um "
            "modelo. Qualquer saída marcada com is_llm=False deve ser lida "
            "assim — e não como trabalho de IA."
        )

    return RelatorioIA(
        quando=datetime.now(timezone.utc).isoformat(),
        veredicto=veredicto,
        sondas=sondas,
        nota=nota,
    )


# ------------------------------------------------------------------ histórico
def carregar_historico(caminho: str | Path) -> List[Dict[str, Any]]:
    caminho = Path(caminho)
    if not caminho.is_file():
        return []
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return dados if isinstance(dados, list) else []


def gravar_historico(
    relatorio: RelatorioIA, caminho: str | Path, *, limite: int = 500
) -> Path:
    """Acrescenta ao histórico e mantém os últimos ``limite`` registos."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    historico = carregar_historico(caminho)
    historico.append(relatorio.to_dict())
    caminho.write_text(
        json.dumps(historico[-limite:], ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    return caminho

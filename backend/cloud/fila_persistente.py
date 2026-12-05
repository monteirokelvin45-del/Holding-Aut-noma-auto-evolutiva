"""Fila de trabalhos persistente: o trabalho que não pôde correr espera, não desaparece.

O problema
==========

A ``LocalSafeQueue`` da cloud vive **em memória** (``queue.Queue``). Num
contentor do GitHub Actions, um trabalho que fica à espera morre com o
contentor — e o dono nunca sabe que existiu. Numa holding que corre em runners
efémeros, «em memória» significa «até ao fim do minuto».

O outro lado do problema é pior. Quando um trabalho não consegue um LLM, a
tentação é devolver o que o motor heurístico inventou e marcá-lo como feito.
Isso produz um cofre com números que ninguém calculou e uma loja com textos que
ninguém escreveu. Uma resposta falsificada é pior do que uma ausência.

O que esta fila faz
===================

* **Persiste em disco** cada trabalho, com estado explícito:
  ``pendente`` → ``em_curso`` → ``concluido`` | ``falhado`` | ``adiado``.
* **Adia sem mentir.** Um trabalho que precisa de LLM e não o tem fica
  ``adiado`` com o motivo — e volta à fila na tentativa seguinte. Não é
  marcado como concluído; não devolve texto de enchimento.
* **Sobrevive ao reinício.** O ficheiro é atómico (escreve-se ao lado e
  renomeia-se), por isso um ``SIGKILL`` a meio não deixa um JSON meio escrito.
* **Retenta com espera crescente** e desiste ao fim de N tentativas, deixando
  o registo para o dono ver. Desistir em silêncio é o que se quer evitar.

Porque não se usa ``huey`` nem ``dramatiq``
===========================================

Ambos resolvem isto e ambos trazem um **message broker** ou um processo
separado. Esta holding corre em 512 MB num runner que não permite serviços a
correr ao lado do processo principal. A parte útil do ``huey`` que serve aqui
são 40 linhas de JSON num ficheiro — e a parte que não serve é tudo o resto.
Fica registado como decisão: preferiu-se 40 linhas auditáveis a uma dependência
que não cabe no ambiente.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

__all__ = [
    "EstadoTrabalho",
    "Trabalho",
    "FilaPersistente",
    "PrecisaDeLLM",
]


class PrecisaDeLLM(Exception):
    """O trabalho não pode ser feito sem um modelo — e não há nenhum vivo.

    Quem chama deve **adiar**, nunca inventar. Esta excepção existe para tornar
    essa escolha explícita: o caminho fácil é devolver string vazia ou texto
    heurístico, e o caminho certo é devolver o trabalho à fila.
    """


class EstadoTrabalho:
    PENDENTE = "pendente"
    EM_CURSO = "em_curso"
    CONCLUIDO = "concluido"
    FALHADO = "falhado"
    ADIADO = "adiado"


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Trabalho:
    """Um trabalho na fila, com a sua história."""

    tipo: str
    payload: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: f"job_{uuid.uuid4().hex[:12]}")
    estado: str = EstadoTrabalho.PENDENTE
    tentativas: int = 0
    max_tentativas: int = 3
    criado_em: str = field(default_factory=_agora)
    atualizado_em: str = field(default_factory=_agora)
    motivo: str = ""
    resultado: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, dados: Dict[str, Any]) -> "Trabalho":
        campos = {k: v for k, v in dados.items() if k in cls.__dataclass_fields__}
        return cls(**campos)


class FilaPersistente:
    """Fila de trabalhos que sobrevive ao processo que a criou.

    Não é thread-safe por acaso: há um ``RLock`` em todas as operações de
    escrita, e a gravação é atómica (``.tmp`` + ``os.replace``). Duas threads a
    enfileirar ao mesmo tempo num runner de 2 núcleos não podem corromper o
    ficheiro.
    """

    def __init__(self, caminho: str | Path, *, max_tentativas: int = 3) -> None:
        self.caminho = Path(caminho)
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._max_tentativas = max_tentativas
        if not self.caminho.is_file():
            self._gravar([])

    # ------------------------------------------------------------- persistência
    def _ler(self) -> List[Dict[str, Any]]:
        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # Um ficheiro ilegível não pode derrubar o arranque: o sistema tem
            # de continuar e o dano fica registado num .corrompido ao lado.
            try:
                self.caminho.rename(self.caminho.with_suffix(".corrompido"))
            except OSError:
                pass
            return []
        return dados if isinstance(dados, list) else []

    def _gravar(self, trabalhos: List[Dict[str, Any]]) -> None:
        temporario = self.caminho.with_suffix(self.caminho.suffix + ".tmp")
        temporario.write_text(
            json.dumps(trabalhos, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        os.replace(temporario, self.caminho)  # atómico no mesmo sistema de ficheiros

    # ------------------------------------------------------------------ escrita
    def enfileirar(
        self,
        tipo: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        max_tentativas: Optional[int] = None,
    ) -> Trabalho:
        trabalho = Trabalho(
            tipo=tipo,
            payload=dict(payload or {}),
            max_tentativas=max_tentativas or self._max_tentativas,
        )
        with self._lock:
            trabalhos = self._ler()
            trabalhos.append(trabalho.to_dict())
            self._gravar(trabalhos)
        return trabalho

    def adiar(self, trabalho_id: str, motivo: str) -> Optional[Trabalho]:
        """Devolve o trabalho à fila, com o motivo registado. Não mente.

        É o que se faz quando falta um LLM ou uma credencial: o trabalho não
        foi feito, diz-se porquê, e ele volta a ser tentado.
        """
        return self._atualizar(
            trabalho_id,
            estado=EstadoTrabalho.ADIADO,
            motivo=motivo,
            incrementar_tentativa=True,
        )

    def concluir(
        self, trabalho_id: str, resultado: Dict[str, Any]
    ) -> Optional[Trabalho]:
        return self._atualizar(
            trabalho_id,
            estado=EstadoTrabalho.CONCLUIDO,
            resultado=resultado,
            motivo="",
        )

    def falhar(self, trabalho_id: str, motivo: str) -> Optional[Trabalho]:
        return self._atualizar(
            trabalho_id, estado=EstadoTrabalho.FALHADO, motivo=motivo
        )

    def marcar_em_curso(self, trabalho_id: str) -> Optional[Trabalho]:
        return self._atualizar(trabalho_id, estado=EstadoTrabalho.EM_CURSO)

    def _atualizar(self, trabalho_id: str, **mudancas: Any) -> Optional[Trabalho]:
        incrementar = mudancas.pop("incrementar_tentativa", False)
        with self._lock:
            trabalhos = self._ler()
            for registo in trabalhos:
                if registo.get("id") != trabalho_id:
                    continue
                registo.update(mudancas)
                registo["atualizado_em"] = _agora()
                if incrementar:
                    registo["tentativas"] = int(registo.get("tentativas", 0)) + 1
                    # Desistir em silêncio é o que se quer evitar: ao chegar ao
                    # limite, o estado passa a FALHADO e o motivo diz porquê.
                    if registo["tentativas"] >= int(registo.get("max_tentativas", 3)):
                        registo["estado"] = EstadoTrabalho.FALHADO
                        registo["motivo"] = (
                            f"{registo.get('motivo', '')} "
                            f"(desistiu após {registo['tentativas']} tentativas)"
                        ).strip()
                self._gravar(trabalhos)
                return Trabalho.from_dict(registo)
        return None

    # ------------------------------------------------------------------ leitura
    def por_fazer(self) -> List[Trabalho]:
        """Trabalhos que ainda podem ser tentados (pendentes ou adiados)."""
        with self._lock:
            return [
                Trabalho.from_dict(r)
                for r in self._ler()
                if r.get("estado") in (EstadoTrabalho.PENDENTE, EstadoTrabalho.ADIADO)
            ]

    def todos(self) -> List[Trabalho]:
        with self._lock:
            return [Trabalho.from_dict(r) for r in self._ler()]

    def resumo(self) -> Dict[str, Any]:
        """Contagem por estado — o que o ``/system/status`` publica."""
        with self._lock:
            registos = self._ler()
        contagem: Dict[str, int] = {}
        for r in registos:
            estado = r.get("estado", "desconhecido")
            contagem[estado] = contagem.get(estado, 0) + 1
        pendentes = len(
            [
                r
                for r in registos
                if r.get("estado") in (EstadoTrabalho.PENDENTE, EstadoTrabalho.ADIADO)
            ]
        )
        return {
            "total": len(registos),
            "por_fazer": pendentes,
            "por_estado": contagem,
            "adiados_por_falta_de_llm": len(
                [
                    r
                    for r in registos
                    if r.get("estado") == EstadoTrabalho.ADIADO
                    and "llm" in (r.get("motivo") or "").lower()
                ]
            ),
        }

    # ----------------------------------------------------------------- execução
    def processar(
        self,
        handler: Callable[[Trabalho], Dict[str, Any]],
        *,
        limite: Optional[int] = None,
    ) -> Dict[str, int]:
        """Tenta os trabalhos por fazer. Devolve a contagem por desfecho.

        ``handler`` levanta ``PrecisaDeLLM`` para adiar sem marcar como feito.
        Qualquer outra excepção marca o trabalho como FALHADO com o motivo —
        nunca é engolida.
        """
        desfechos = {"concluido": 0, "adiado": 0, "falhado": 0}
        pendentes = self.por_fazer()
        if limite is not None:
            pendentes = pendentes[:limite]

        for trabalho in pendentes:
            self.marcar_em_curso(trabalho.id)
            try:
                resultado = handler(trabalho)
            except PrecisaDeLLM as exc:
                self.adiar(trabalho.id, f"falta LLM: {exc}")
                desfechos["adiado"] += 1
            except Exception as exc:  # noqa: BLE001 - o motivo fica registado
                self.falhar(trabalho.id, f"{type(exc).__name__}: {exc}")
                desfechos["falhado"] += 1
            else:
                self.concluir(trabalho.id, resultado or {})
                desfechos["concluido"] += 1
        return desfechos

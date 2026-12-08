"""Cérebro resiliente da Automaton Holding (Fase 1 do BLUEPRINT_V2).

Pacote novo e separado de ``backend.core.llm_router`` (o router legado).
O legado continua a servir os esquadrões actuais; o brain é o caminho
novo, com circuit-breaker, roteamento por tarefa e estado auditável em
``GET /api/brain/status``. A migração dos chamadores acontece na Fase 4,
depois de prova — não antes.
"""

from __future__ import annotations

__all__: list[str] = []

"""Produção: transformar demanda validada em peças concretas.

Distinto de ``backend.squads`` (que sabe executar cada tipo de produto) e de
``backend.governance`` (que decide se se publica). Aqui é o elo do meio: pegar
no que foi validado e entregar uma peça pronta, a tempo de ser aprovada.
"""

from .peca_diaria import produzir_peca_diaria, resumo_para_apk

__all__ = ["produzir_peca_diaria", "resumo_para_apk"]

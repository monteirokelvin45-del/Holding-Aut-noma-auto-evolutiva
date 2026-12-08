#!/usr/bin/env python3
"""Migra o cofre local (JSON) e as chamadas do cérebro para o Postgres.

Uso:

    # 1) ver o SQL que seria aplicado — sem rede, sem consequências
    python scripts/migrar_cofre.py --dry-run

    # 2) projecto novo: criar os documentos por omissão e ver o SQL
    python scripts/migrar_cofre.py --dry-run --seed

    # 3) aplicar (precisa de SUPABASE_URL e SUPABASE_SERVICE_KEY no ambiente)
    python scripts/migrar_cofre.py --aplicar --seed

    # 4) incluir o histórico do cérebro
    python scripts/migrar_cofre.py --aplicar --brain-calls

O ``--dry-run`` é o modo por omissão. Aplicar exige ``--aplicar`` explícito:
migrar dados de uma empresa não pode acontecer por distracção.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from backend.config.settings import settings  # noqa: E402
from backend.persistence.cofre_cloud import CofreCloud  # noqa: E402
from backend.persistence.migracao import (  # noqa: E402
    aplicar,
    documentos_locais,
    ler_brain_calls,
    sql_upsert_brain_calls,
    sql_upsert_documentos,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aplicar", action="store_true", help="enviar para o Supabase")
    parser.add_argument("--dry-run", action="store_true", help="só planear (omissão)")
    parser.add_argument("--seed", action="store_true", help="criar documentos em falta")
    parser.add_argument("--brain-calls", action="store_true", help="incluir brain_calls.jsonl")
    parser.add_argument(
        "--saida", type=Path, default=None, help="ficheiro para o SQL (omissão: stdout)"
    )
    args = parser.parse_args(argv)

    vault_dir = Path(settings.vault_path)
    documentos, avisos = documentos_locais(vault_dir, seed=args.seed)
    sql = sql_upsert_documentos(documentos)

    if args.brain_calls:
        jsonl = vault_dir / "runtime" / "brain_calls.jsonl"
        registos = ler_brain_calls(jsonl)
        sql += sql_upsert_brain_calls(registos)
        avisos.append(f"brain_calls: {len(registos)} registos de {jsonl}")

    destino = args.saida
    if destino:
        destino.write_text(sql, encoding="utf-8")

    relatorio: dict[str, object] = {
        "cofre": str(vault_dir),
        "documentos": sorted(documentos),
        "avisos": avisos,
        "sql_ficheiro": str(destino) if destino else None,
    }

    if args.aplicar:
        cloud = CofreCloud()
        if not cloud.ativo:
            relatorio["resultado"] = {
                "aplicado": False,
                "motivo": (
                    "SUPABASE_URL/SUPABASE_SERVICE_KEY ausentes ou "
                    "SUPABASE_COFRE_ATIVO=false — nada foi enviado"
                ),
            }
        else:
            relatorio["resultado"] = aplicar(documentos, cloud=cloud)
    else:
        relatorio["resultado"] = {
            "aplicado": False,
            "motivo": "dry-run (usar --aplicar para enviar)",
        }

    if not destino:
        print(sql, end="")

    print(json.dumps(relatorio, ensure_ascii=False, indent=2))
    if args.aplicar:
        resultado = relatorio["resultado"]
        if isinstance(resultado, dict) and not resultado.get("aplicado"):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

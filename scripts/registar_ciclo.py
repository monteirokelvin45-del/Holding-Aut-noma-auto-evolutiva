"""Regista o resultado de um ciclo REAL pedido pelo APK em `ciclo.json`.

Porque existe: a prova de que «o botão Ciclo funciona» é um `POST /cycle/run`
verdadeiro, e essa prova tem de deixar rasto legível fora dos logs do runner.
Um heredoc Python dentro de um `run: |` no workflow parte o YAML (o corpo
começa em coluna 0) e já aconteceu neste repositório mais de uma vez.

Uso: registar_ciclo.py <url> <resultado> [ficheiro_do_corpo]
"""
import datetime
import json
import os
import sys


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    resultado = sys.argv[2] if len(sys.argv) > 2 else "?"
    origem = sys.argv[3] if len(sys.argv) > 3 else "ciclo.json"

    corpo = {}
    try:
        with open(origem, encoding="utf-8", errors="ignore") as f:
            corpo = json.load(f)
        if not isinstance(corpo, dict):
            corpo = {}
    except Exception:
        corpo = {}

    saida = {
        "ok": resultado == "ciclo_ok",
        "resultado": resultado,
        "url": url,
        "cycle_id": corpo.get("cycle_id", ""),
        "status": corpo.get("status", ""),
        "quando": datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "run": os.environ.get("GITHUB_RUN_ID", ""),
    }
    with open("ciclo.json", "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=2)
    print(json.dumps(saida, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Publica o veredicto da sonda no ramo estado-servidor.

Ficheiro separado e não um heredoc dentro do YAML: um `<<'PY'` com linhas a
começar na coluna 0 parte a indentação do bloco `run:` e o `yaml.safe_load`
recusa o ficheiro inteiro (aconteceu ao escrever este workflow).
"""
import datetime
import json
import os
import sys


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    resultado = sys.argv[2] if len(sys.argv) > 2 else "?"
    fonte = "/tmp/sonda.txt"
    rotas = ""
    if os.path.exists(fonte):
        with open(fonte, encoding="utf-8", errors="ignore") as f:
            rotas = f.read()

    agora = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "ok": resultado == "serve",
        "resultado": resultado,
        "url": url,
        "quando": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run": os.environ.get("GITHUB_RUN_ID", ""),
        "rotas": rotas,
    }
    with open("sonda.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with open("sonda.txt", "w", encoding="utf-8") as f:
        f.write(rotas)
    print(f"sonda.json escrito: {resultado} · {url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

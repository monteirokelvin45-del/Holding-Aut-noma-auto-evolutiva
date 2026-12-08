"""Regista o veredicto do teste de token em `token.json`."""
import datetime
import hashlib
import json
import os
import sys


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    resultado = sys.argv[2] if len(sys.argv) > 2 else "?"
    # O token NÃO é escrito em `token.json`: esse ficheiro é público. Guarda-se
    # a impressão, que é o que permite comparar com `token_exigido` do /health.
    token = sys.argv[3] if len(sys.argv) > 3 else ""
    impressao = hashlib.sha256(token.encode()).hexdigest()[:12] if token else ""
    saida = ""
    if os.path.exists("/tmp/token.txt"):
        with open("/tmp/token.txt", encoding="utf-8", errors="ignore") as f:
            saida = f.read()
    agora = datetime.datetime.now(datetime.timezone.utc)
    with open("token.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "ok": resultado == "escrita_ok",
                "resultado": resultado,
                "url": url,
                "token_impressao": impressao,
                "quando": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "run": os.environ.get("GITHUB_RUN_ID", ""),
                "sonda": saida,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(resultado)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

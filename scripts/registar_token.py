"""Regista o veredicto do teste de token em `token.json`."""
import datetime
import json
import os
import sys


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    resultado = sys.argv[2] if len(sys.argv) > 2 else "?"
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

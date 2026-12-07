"""Escreve `expirada.json`, o aviso de que o endereço publicado morreu.

Porquê um ficheiro em vez de um heredoc no `servir_publico.sh`: um `<<'PY'`
cujo corpo começa na coluna 0, dentro de um `$( … )` num bloco `run: |`, parte
a indentação e o workflow deixa de ser YAML válido. Já aconteceu duas vezes.
"""
import datetime
import json
import sys


def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else ""
    agora = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "ok": False,
        "resultado": "servidor_encerrado",
        "url_que_morreu": url,
        "quando": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aviso": "este endereço já não serve; um run novo publica outro",
    }
    with open("expirada.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(json.dumps(payload, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

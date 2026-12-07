"""Escreve `README.md` e `ligacao.json` — o endereço que o APK lê.

Uso: publicar_ligacao.py <url> <token> <minutos>

Porquê um ficheiro e não o heredoc que aqui estava: o corpo de um `<<'PYJSON'`
começa na coluna 0, e dentro de um bloco `run:` isso parte a indentação do
YAML. Extraído para poder ser chamado tanto na publicação inicial como na
republicação que repõe o endereço quando dois runs se sobrepõem.
"""
import datetime
import json
import sys


def main() -> int:
    url = sys.argv[1]
    token = sys.argv[2]
    minutos = int(sys.argv[3]) if len(sys.argv) > 3 else 60

    agora = datetime.datetime.now(datetime.timezone.utc)
    valido_ate = agora + datetime.timedelta(minutes=minutos)

    with open("README.md", "w", encoding="utf-8") as f:
        f.write("# Ligação ao APK\n\n")
        f.write(f"Endereço: {url}\n\n")
        f.write(f"Token: {token}\n\n")
        f.write(f"Válido até: {valido_ate.strftime('%H:%MZ')}\n")

    with open("ligacao.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "url": url,
                "token_publico": token,
                "valido_ate": valido_ate.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "publicado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "aviso": "morre quando o processo do tunel terminar",
            },
            f,
            indent=2,
        )
    print(f"publicado: {url} (até {valido_ate.strftime('%H:%MZ')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

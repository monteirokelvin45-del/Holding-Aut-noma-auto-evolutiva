"""Diz o endereço do último servidor que morreu, ou nada.

`expirada.json` é escrito pelo `servir_publico.sh` ao encerrar e removido
quando um servidor novo publica. Existe para separar duas situações que a
sonda tratava como uma:

  * nunca houve publicação  -> o servidor nunca arrancou;
  * houve e morreu          -> o túnel caiu; há um endereço para dizer e o
                               workflow 04 tem de arrancar outro.

As duas davam o mesmo `sem_publicacao` e a mesma linha no registo, o que fazia
de uma falha recuperável e de um sistema nunca arrancado a mesma coisa.

Uso: ler_expirada.py  → imprime o URL que morreu (vazio se não houver)
Códigos: 0 = li o ficheiro (com ou sem conteúdo) · 2 = não consegui perguntar
"""
import json
import os
import sys
import urllib.request


def main() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("REPO") or ""
    if not repo:
        print("erro: GITHUB_REPOSITORY não definido", file=sys.stderr)
        return 2
    pedido = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/contents/expirada.json?ref=estado-servidor",
        headers={
            "Accept": "application/vnd.github.raw+json",
            "User-Agent": "automaton-sonda",
        },
    )
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if token:
        pedido.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(pedido, timeout=15) as resposta:
            print(json.load(resposta).get("url_que_morreu", ""))
        return 0
    except Exception:
        # 404 = não há aviso de expiração. É uma resposta, não uma falha.
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

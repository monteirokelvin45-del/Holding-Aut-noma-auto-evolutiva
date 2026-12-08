"""Lê o que o servidor publicou, dizendo também HÁ QUANTO TEMPO.

Porque existe: havia oito cópias da mesma linha de `curl` + `python3 -c` em
seis workflows e em três scripts, cada uma a pedir um campo diferente. Além de
ser oito sítios para corrigir quando o formato muda, todas tratavam
«não há publicação» do mesmo modo que «a publicação está velha» — e são coisas
diferentes.

O caso concreto: quando o servidor é substituído por um novo (o túnel morre e
o run `manter_servidor` arranca outro), o `ligacao.json` é reescrito e o
`publicado_em` salta para agora. Para o ramo, a publicação é «fresca». Mas o
processo novo pode estar a arrancar há segundos e ainda não aceitar pedidos.
Uma sonda que corre nesse instante reprova o token de um servidor que está
bem — e um alarme falso ensina a ignorar alarmes.

Com a hora de publicação em mãos, cada sonda pode decidir com factos: «isto
foi publicado há 20 segundos, dou-lhe um minuto».

Uso:
    python3 scripts/ler_publicacao.py [--campo url] [--max-idade 0]
    python3 scripts/ler_publicacao.py --json

Saída: o valor do campo (por omissão `url`). `--json` devolve o objecto todo,
acrescentando `idade_segundos` e `fresca` (true/false face a `--max-idade`).
Códigos de saída: 0 = há publicação · 1 = não há · 2 = não foi possível ler
(rede, API do GitHub a falhar) — porque «não consegui perguntar» nunca pode ser
lido como «não existe».
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import urllib.error
import urllib.request

CAMINHO = "ligacao.json"
RAMO = "estado-servidor"


def _obter(repo: str) -> tuple[int, str]:
    """Devolve (estado, corpo). Estado 0 = falha de rede/HTTP inesperada."""
    url = f"https://api.github.com/repos/{repo}/contents/{CAMINHO}?ref={RAMO}"
    pedido = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github.raw+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "automaton-sonda",
        },
    )
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    if token:
        pedido.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(pedido, timeout=20) as resposta:
            return resposta.status, resposta.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as erro:
        return erro.code, ""
    except Exception:
        return 0, ""


def _idade(publicado_em: str) -> float:
    """Segundos desde a publicação. `-1` se a data não se perceber."""
    if not publicado_em:
        return -1.0
    texto = publicado_em.strip().replace("Z", "+00:00")
    try:
        quando = datetime.datetime.fromisoformat(texto)
    except ValueError:
        return -1.0
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=datetime.timezone.utc)
    delta = datetime.datetime.now(datetime.timezone.utc) - quando
    return delta.total_seconds()


def main() -> int:
    campo = "url"
    max_idade = 0.0
    como_json = False
    argumentos = sys.argv[1:]
    i = 0
    while i < len(argumentos):
        if argumentos[i] == "--campo" and i + 1 < len(argumentos):
            campo = argumentos[i + 1]
            i += 2
        elif argumentos[i] == "--max-idade" and i + 1 < len(argumentos):
            try:
                max_idade = float(argumentos[i + 1])
            except ValueError:
                max_idade = 0.0
            i += 2
        elif argumentos[i] == "--json":
            como_json = True
            i += 1
        else:
            i += 1

    repo = os.environ.get("GITHUB_REPOSITORY") or os.environ.get("REPO") or ""
    if not repo:
        print("erro: GITHUB_REPOSITORY não definido", file=sys.stderr)
        return 2

    estado, corpo = _obter(repo)
    if estado == 0:
        print("erro: não consegui perguntar ao GitHub", file=sys.stderr)
        return 2
    if estado == 404:
        # 404 é uma resposta: não há publicação. Diferente de «não perguntei».
        if como_json:
            print(json.dumps({"existe": False}))
        return 1
    if estado != 200:
        print(f"erro: GitHub devolveu HTTP {estado}", file=sys.stderr)
        return 2

    try:
        dados = json.loads(corpo)
    except ValueError:
        print("erro: publicação ilegível", file=sys.stderr)
        return 2
    if not isinstance(dados, dict):
        print("erro: publicação não é um objecto", file=sys.stderr)
        return 2

    idade = _idade(str(dados.get("publicado_em", "")))
    dados["idade_segundos"] = round(idade, 1)
    # `max_idade` 0 significa «não me interessa a idade».
    dados["fresca"] = True if max_idade <= 0 else (0 <= idade <= max_idade)

    if como_json:
        print(json.dumps(dados, ensure_ascii=False))
        return 0 if dados.get("fresca") else 3

    valor = dados.get(campo, "")
    print(valor if valor is not None else "")
    if max_idade > 0 and not dados["fresca"]:
        print(
            f"aviso: publicação com {idade:.0f}s (limite {max_idade:.0f}s)",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Mede quais modelos de IA gratuitos respondem de verdade — com prova.

## A pergunta que isto responde

«As IAs estão ligadas?» A holding já teve uma resposta errada a esta
pergunta: um proxy de egress devolvia `200 "OK"` a qualquer pedido, e durante
uma versão o relatório dizia «LLM real» com zero inteligência lá atrás.

Este script não acredita em `200`. Faz três perguntas a cada endpoint e só
declara um modelo quando as três respostas são **diferentes e correctas**:

  1. `Quanto é 2+2?`                 → espera 4
  2. `Qual é a capital de Moçambique?` → espera Maputo
  3. `Escreve uma frase sobre chuva.` → espera texto livre, diferente da 1

Um proxy que devolve o mesmo «OK» às três falha em todas. Um modelo que
alucina em Moçambique falha a 2 — e isso também é um resultado que
interessa, porque é exactamente o que a ancoragem existe para corrigir.

## Porque é um script e não um teste

Precisa de rede aberta. O sandbox de desenvolvimento só alcança github, npm
e pypi; o runner do GitHub tem internet completa. Portanto corre-se no CI,
e o resultado é publicado no ramo `sonda-ia` para ser lido de fora.

## Custo

Zero. Todos os endpoints aqui não pedem chave, não pedem cartão e não pedem
registo. São o tier público de serviços que existem para isso.

Uso:
    python3 scripts/sonda_ia_gratis.py            # mede e imprime
    python3 scripts/sonda_ia_gratis.py --json     # só o JSON
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

TIMEOUT = 45

#: As três perguntas de controlo. Cada uma tem uma resposta verificável, e
#: são diferentes entre si para que um eco não as passe.
PERGUNTAS: List[Tuple[str, str, str]] = [
    ("aritmetica", "Quanto é 2+2? Responde só com o número.", "4"),
    ("geografia", "Qual é a capital de Moçambique? Responde só com o nome.", "maputo"),
    ("livre", "Escreve uma frase curta sobre chuva em Maputo.", ""),
]

#: Endpoints OpenAI-compatíveis que não pedem chave.
#:
#: `modelo` é o que cada serviço espera no campo `model`. Serviços diferentes
#: usam nomes diferentes; um nome errado dá 400, não uma resposta errada.
CANDIDATOS: List[Dict[str, Any]] = [
    {
        "id": "llm7",
        "url": "https://api.llm7.io/v1/chat/completions",
        "modelo": "gpt-4o-mini",
        "nota": "llm7.io — tier público, limite de pedidos por minuto",
    },
    {
        "id": "pollinations",
        "url": "https://text.pollinations.ai/openai",
        "modelo": "openai",
        "nota": "pollinations.ai — sem chave, pede atribuição",
    },
    {
        "id": "pollinations_get",
        "url": None,  # tratado à parte: é GET com o prompt no caminho
        "modelo": "openai",
        "nota": "pollinations.ai por GET — via alternativa se o POST falhar",
    },
    {
        "id": "github_models",
        "url": "https://models.github.ai/inference/chat/completions",
        "modelo": "openai/gpt-4o-mini",
        "nota": "GitHub Models — precisa de GITHUB_TOKEN, que o CI tem de graça",
        "precisa_token": True,
    },
]


def _post(url: str, payload: Dict[str, Any], token: str = "") -> Tuple[int, str]:
    corpo = json.dumps(payload).encode()
    cabecalhos = {"Content-Type": "application/json"}
    if token:
        cabecalhos["Authorization"] = f"Bearer {token}"
    pedido = urllib.request.Request(url, data=corpo, headers=cabecalhos, method="POST")
    try:
        with urllib.request.urlopen(pedido, timeout=TIMEOUT) as resposta:
            return resposta.status, resposta.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")[:500]
    except Exception as exc:  # DNS, TLS, timeout
        return 0, f"{type(exc).__name__}: {exc}"


def _extrair_texto(corpo: str) -> Optional[str]:
    """Tira o texto de um envelope OpenAI. Devolve None se não for um."""
    try:
        dados = json.loads(corpo)
    except json.JSONDecodeError:
        return None
    try:
        escolhas = dados.get("choices") or []
        if not escolhas:
            return None
        mensagem = escolhas[0].get("message") or {}
        conteudo = mensagem.get("content")
        return conteudo if isinstance(conteudo, str) else None
    except (AttributeError, IndexError, TypeError):
        return None


def _perguntar_post(candidato: Dict[str, Any], pergunta: str, token: str) -> Dict[str, Any]:
    payload = {
        "model": candidato["modelo"],
        "messages": [{"role": "user", "content": pergunta}],
        "max_tokens": 60,
        "temperature": 0,
    }
    inicio = time.monotonic()
    codigo, corpo = _post(candidato["url"], payload, token)
    latencia = int((time.monotonic() - inicio) * 1000)
    texto = _extrair_texto(corpo)
    return {
        "http": codigo,
        "latencia_ms": latencia,
        "texto": (texto or "").strip()[:200],
        "envelope_ok": texto is not None,
        "bruto": "" if texto is not None else corpo[:200],
    }


def _perguntar_get(pergunta: str) -> Dict[str, Any]:
    """Pollinations também aceita GET com o prompt no caminho."""
    from urllib.parse import quote

    url = f"https://text.pollinations.ai/{quote(pergunta)}?model=openai"
    inicio = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as resposta:
            texto = resposta.read().decode("utf-8", "replace")
            codigo = resposta.status
    except urllib.error.HTTPError as exc:
        texto, codigo = exc.read().decode("utf-8", "replace")[:300], exc.code
    except Exception as exc:
        texto, codigo = f"{type(exc).__name__}: {exc}", 0
    return {
        "http": codigo,
        "latencia_ms": int((time.monotonic() - inicio) * 1000),
        "texto": texto.strip()[:200],
        "envelope_ok": codigo == 200 and bool(texto.strip()),
        "bruto": "",
    }


def _julgar(respostas: List[Dict[str, Any]]) -> Dict[str, Any]:
    """As três respostas provam um modelo? Ou são um eco?

    Este é o coração do script. Um 200 não é prova; três respostas
    diferentes e correctas são.
    """
    textos = [r.get("texto", "").lower() for r in respostas]

    if not all(r.get("envelope_ok") for r in respostas):
        return {"veredicto": "sem_resposta", "motivo": "um ou mais pedidos não devolveram envelope OpenAI"}

    if len(set(textos)) == 1:
        return {
            "veredicto": "eco",
            "motivo": "as três perguntas diferentes devolveram o mesmo texto — é um proxy, não um modelo",
        }

    acertou_matematica = "4" in textos[0]
    acertou_geografia = "maputo" in textos[1]
    livre_e_diferente = textos[2] not in (textos[0], textos[1]) and len(textos[2]) > 10

    pontos = sum([acertou_matematica, acertou_geografia, livre_e_diferente])
    if pontos == 3:
        return {"veredicto": "modelo_real", "motivo": "3/3 perguntas de controlo correctas", "pontos": 3}
    if pontos >= 2:
        return {
            "veredicto": "modelo_instavel",
            "motivo": f"{pontos}/3 — responde mas erra factos; a ancoragem é obrigatória",
            "pontos": pontos,
            "detalhe": {
                "matematica": acertou_matematica,
                "geografia": acertou_geografia,
                "livre": livre_e_diferente,
            },
        }
    return {"veredicto": "respostas_incoerentes", "motivo": f"{pontos}/3 — não parece um modelo a responder", "pontos": pontos}


def medir(token: str = "") -> Dict[str, Any]:
    """Corre a sonda em todos os candidatos. Nunca lança."""
    resultados: List[Dict[str, Any]] = []
    for candidato in CANDIDATOS:
        if candidato.get("precisa_token") and not token:
            resultados.append({
                "id": candidato["id"],
                "nota": candidato["nota"],
                "veredicto": "sem_token",
                "motivo": "este endpoint precisa de token e não foi dado nenhum",
            })
            continue
        respostas: List[Dict[str, Any]] = []
        for nome, pergunta, _esperado in PERGUNTAS:
            if candidato["url"] is None:
                r = _perguntar_get(pergunta)
            else:
                r = _perguntar_post(candidato, pergunta, token)
            r["pergunta"] = nome
            respostas.append(r)
            time.sleep(0.4)  # não disparar o limite de pedidos por minuto
        julgamento = _julgar(respostas)
        resultados.append({
            "id": candidato["id"],
            "nota": candidato["nota"],
            "modelo_pedido": candidato["modelo"],
            **julgamento,
            "respostas": [
                {"pergunta": r["pergunta"], "http": r["http"], "texto": r["texto"]}
                for r in respostas
            ],
        })
    return {
        "medido_em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "resultados": resultados,
        "modelos_reais": [r["id"] for r in resultados if r.get("veredicto") == "modelo_real"],
    }


def main() -> int:
    token = ""
    import os
    token = os.environ.get("GITHUB_TOKEN", "") or os.environ.get("GH_TOKEN", "")
    relatorio = medir(token)
    if "--json" in sys.argv:
        print(json.dumps(relatorio, indent=2, ensure_ascii=False))
        return 0

    print("=" * 70)
    print("  SONDA DE MODELOS DE IA GRATUITOS — com prova, não com um 200")
    print("=" * 70)
    for r in relatorio["resultados"]:
        marca = {"modelo_real": "✅", "modelo_instavel": "⚠️ ", "eco": "❌",
                 "sem_resposta": "❌", "sem_token": "—", "respostas_incoerentes": "❌"}.get(
            r.get("veredicto", ""), "?")
        print(f"{marca} {r['id']:<20} {r.get('veredicto',''):<20} {r.get('motivo','')}")
        for resposta in r.get("respostas", [])[:3]:
            print(f"      {resposta['pergunta']:<12} [{resposta['http']}] {resposta['texto'][:70]}")
    print("=" * 70)
    print(f"modelos reais: {relatorio['modelos_reais'] or 'nenhum'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

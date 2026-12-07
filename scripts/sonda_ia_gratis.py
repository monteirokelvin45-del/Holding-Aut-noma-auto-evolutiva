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
        "id": "llm7_gpt4omini",
        "url": "https://api.llm7.io/v1/chat/completions",
        "modelo": "gpt-4o-mini",
        "nota": "llm7.io — tier público, sem chave",
    },
    {
        # Um 400 pode ser o nome do modelo, não a ausência do serviço. Vale a
        # pena medir os dois antes de concluir que o endpoint não serve.
        "id": "llm7_default",
        "url": "https://api.llm7.io/v1/chat/completions",
        "modelo": "gpt-4.1-nano",
        "nota": "llm7.io com outro nome de modelo",
    },
    {
        "id": "llm7_sem_modelo",
        "url": "https://api.llm7.io/v1/chat/completions",
        "modelo": "",
        "nota": "llm7.io sem campo model",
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
    payload: Dict[str, Any] = {
        "messages": [{"role": "user", "content": pergunta}],
        "max_tokens": 60,
        "temperature": 0,
    }
    if candidato.get("modelo"):
        payload["model"] = candidato["modelo"]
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


def _segundos_pedidos(texto: str, padrao: float = 10.0) -> float:
    """Lê «Please wait 27 seconds» de um 402 e devolve quanto esperar.

    Um limite de pedidos não é uma avaria: é uma instrução com um número. Ler
    o número que o serviço dá é mais fiável do que adivinhar um intervalo.
    """
    import re

    encontrado = re.search(r"(\d+)\s*second", texto or "", re.IGNORECASE)
    if not encontrado:
        return padrao
    return min(float(encontrado.group(1)) + 3.0, 120.0)


def _julgar(respostas: List[Dict[str, Any]]) -> Dict[str, Any]:
    """As três respostas provam um modelo? Ou são um eco?

    Este é o coração do script. Um 200 não é prova; três respostas
    diferentes e correctas são.
    """
    textos = [r.get("texto", "").lower() for r in respostas]

    # ORDEM IMPORTA e já me enganou uma vez neste ficheiro: a verificação do
    # corpo vazio tem de vir ANTES da do envelope. O `github_models` devolve
    # 200 com corpo vazio, portanto `envelope_ok` é False e a primeira
    # condição apanhava o caso — a mensagem «é um proxy» nunca chegava a
    # aparecer. Vi isto no run 46739565543: a correcção estava escrita e não
    # corria.
    vazios = [r for r in respostas if not (r.get("texto") or "").strip()]
    if len(vazios) == len(respostas) and all(r.get("http") == 200 for r in respostas):
        return {
            "veredicto": "proxy_sem_conteudo",
            "motivo": (
                "200 com corpo vazio às três perguntas — é um proxy de egress, "
                "não um modelo. É o mesmo padrão que já enganou esta holding "
                "com 200 text/plain \"OK\", só com outro sintoma."
            ),
        }

    if not all(r.get("envelope_ok") for r in respostas):
        codigos = [r.get("http") for r in respostas]
        if 402 in codigos:
            return {
                "veredicto": "limite_de_pedidos",
                "motivo": "o serviço pediu para esperar (402) — não é ausência de modelo, é falta de pausa; a sonda já espera o que ele pede",
            }
        if 400 in codigos and all(c == 400 for c in codigos):
            return {
                "veredicto": "pedido_recusado",
                "motivo": "400 às três — o nome do modelo ou o formato do pedido está errado para este serviço",
            }
        return {"veredicto": "sem_resposta", "motivo": "um ou mais pedidos não devolveram envelope OpenAI"}

    if len(set(textos)) == 1:
        return {
            "veredicto": "eco",
            "motivo": "as três perguntas diferentes devolveram o mesmo texto — é um proxy, não um modelo",
        }

    # Um endpoint que devolve 200 com corpo vazio às três perguntas é o mesmo
    # proxy de egress que já enganou a holding uma vez (200 text/plain "OK" a
    # tudo). Aqui o sintoma é outro — corpo vazio — mas a conclusão é igual:
    # não há IA lá. Um 200 não é prova; três respostas correctas são.
    if all(not t.strip() for t in textos):
        return {
            "veredicto": "proxy_sem_conteudo",
            "motivo": "200 com corpo vazio às três perguntas — é um proxy, não um modelo",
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
            # O limite da pollinations é 1 resposta a cada 45 segundos POR IP.
            # Um `sleep(0.4)` fixo dava 402 na segunda pergunta, e o resultado
            # era «nenhum modelo» quando havia um — medido no run 46737105082:
            # a aritmética respondeu 4 e as outras duas deram 402.
            #
            # A espera certa é a que o próprio serviço diz, no corpo do 402.
            espera = 2.0
            if r["http"] == 402:
                espera = _segundos_pedidos(r.get("bruto", "") + r.get("texto", ""), padrao=48.0)
            time.sleep(espera)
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


def estado_do_motor(url: str, token: str) -> Dict[str, Any]:
    """Pergunta ao backend o que ele pensa dos seus próprios modelos.

    Sem isto, um `provider=local` no `/llm/chat` é um sintoma sem diagnóstico:
    pode ser «nenhum provider configurado», «quota», «chave inválida» ou «todos
    falharam». O `status()` do router diz qual dos quatro.
    """
    pedido = urllib.request.Request(
        url.rstrip("/") + "/llm/status",
        headers={"X-Automaton-Token": token},
    )
    # `/agents` é a rota que já devolve `llm_router.status()` completo
    # (main.py, «llm»: llm_router.status()). Não existe `/llm/status` nem
    # `/bridge`; procurei e não encontrei — a primeira versão desta função
    # inventou um caminho e o diagnóstico saiu vazio.
    for caminho in ("/agents", "/system/status"):
        try:
            pedido = urllib.request.Request(
                url.rstrip("/") + caminho,
                headers={"X-Automaton-Token": token},
            )
            with urllib.request.urlopen(pedido, timeout=60) as resposta:
                return {"caminho": caminho, "dados": json.loads(resposta.read().decode())}
        except Exception as exc:
            ultimo = f"{caminho}: {type(exc).__name__}"
            continue
    return {"caminho": None, "erro": ultimo}


def _validar_endereco(url: str) -> Optional[str]:
    """Devolve o motivo de a URL não servir, ou None se servir.

    Existe porque a sonda reportou «URLError: Name or service not known» e isso
    mandou-me (a mim, humano) procurar DNS e rede, quando a causa era outra: o
    `ligacao.json` no ramo `estado-servidor` tinha um endereço de ONTEM,
    `valido_ate` já passado, e o túnel Cloudflare correspondente já não existia.
    O erro de rede era real; a explicação era falsa.

    Um relatório de diagnóstico que manda procurar no sítio errado é pior do
    que não ter relatório. Este valida o endereço ANTES de o tentar usar, e diz
    `expirado` quando é isso, em vez de deixar o DNS falar.
    """
    from urllib.parse import urlparse

    pedaco = urlparse(url)
    if pedaco.scheme not in ("http", "https") or not pedaco.netloc:
        return f"endereço malformado: {url!r}"
    if "trycloudflare.com" in pedaco.netloc:
        return "túnel cloudflare rápido — morre quando o processo termina"
    return None


def ler_ligacao(repo: str, token: str) -> Dict[str, Any]:
    """Lê `ligacao.json` do ramo `estado-servidor` e diz se ainda vale.

    Devolve ``{"url", "valida", "motivo"}``. Nunca inventa: se não conseguir
    ler, ``url`` é vazio e ``motivo`` diz porquê.
    """
    import urllib.request
    from datetime import datetime, timezone

    endereco = f"https://api.github.com/repos/{repo}/contents/ligacao.json?ref=estado-servidor"
    pedido = urllib.request.Request(endereco, headers={
        "Accept": "application/vnd.github.raw+json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "automaton-sonda",
    })
    try:
        with urllib.request.urlopen(pedido, timeout=25) as resposta:
            dados = json.loads(resposta.read().decode())
    except Exception as exc:
        return {"url": "", "valida": False, "motivo": f"não consegui ler ligacao.json: {type(exc).__name__}"}

    url = (dados.get("url") or "").strip()
    if not url:
        return {"url": "", "valida": False, "motivo": "ligacao.json sem url"}

    malformado = _validar_endereco(url)
    if malformado and "malformado" in malformado:
        # Endereço partido: não vale a pena olhar para a data primeiro.
        return {"url": url, "valida": False, "motivo": malformado}

    # A DATA primeiro, o aviso do túnel depois. Um endereço trycloudflare.com
    # com validade passada tem de dizer «EXPIROU», e não «é um túnel rápido»:
    # o segundo é uma característica normal, o primeiro é o problema. Foi o
    # teste `test_endereco_de_ontem_diz_expirou_nao_diz_dns` que apanhou esta
    # ordem errada — a mensagem genérica estava a esconder a específica.
    expira = dados.get("valido_ate") or ""
    if expira:
        try:
            quando = datetime.fromisoformat(expira.replace("Z", "+00:00"))
            if quando.tzinfo is None:
                quando = quando.replace(tzinfo=timezone.utc)
            agora = datetime.now(timezone.utc)
            if quando < agora:
                atraso = agora - quando
                horas = atraso.total_seconds() / 3600
                return {
                    "url": url,
                    "valida": False,
                    "motivo": (
                        f"ligacao.json EXPIRADO em {expira} (há {horas:.1f} h). "
                        f"O túnel já não existe: o job «Servir backend público» "
                        f"tem de correr antes da sonda."
                    ),
                }
        except ValueError:
            pass  # data ilegível: cai no aviso do túnel, sem recusar

    if malformado:
        # Só aviso: um túnel rápido é normal. Válido, mas o leitor fica a saber
        # que o endereço morre com o processo, e que pode ter morrido há pouco.
        return {"url": url, "valida": True, "motivo": malformado}

    return {"url": url, "valida": True, "motivo": ""}


def testar_backend(url: str, token: str) -> Dict[str, Any]:
    """Pergunta ao backend que está a correr, não só ao fornecedor.

    A sonda mede o fornecedor de fora. Isto mede o caminho completo:
    pedido HTTP → FastAPI → router → modelo → resposta, com a ancoragem de
    factos aplicada. São duas perguntas diferentes, e a segunda é a que o
    utilizador vê no APK.

    Devolve um dicionário com a resposta e a meta do router — `provider`,
    `is_llm` e `model` dizem de onde veio.
    """
    corpo = json.dumps({
        "prompt": "Qual é a moeda oficial de Moçambique? Responde só com o nome.",
        "task": "fast",
    }).encode()
    pedido = urllib.request.Request(
        url.rstrip("/") + "/llm/chat",
        data=corpo,
        headers={"Content-Type": "application/json", "X-Automaton-Token": token},
        method="POST",
    )
    inicio = time.monotonic()
    try:
        with urllib.request.urlopen(pedido, timeout=120) as resposta:
            dados = json.loads(resposta.read().decode())
    except Exception as exc:
        return {"ok": False, "erro": f"{type(exc).__name__}: {exc}"[:300]}
    meta = dados.get("meta") or {}
    texto = (dados.get("text") or "").strip()
    return {
        "ok": True,
        "http_ms": int((time.monotonic() - inicio) * 1000),
        "texto": texto[:200],
        "provider": meta.get("provider"),
        "model": meta.get("model"),
        "is_llm": meta.get("is_llm"),
        "acertou": "metical" in texto.lower() or "mzn" in texto.lower(),
    }


def testar_repeticao(url: str, token: str) -> Dict[str, Any]:
    """Duas perguntas SEGUIDAS ao backend publicado.

    É o teste que corresponde ao defeito medido: a pollinations responde 1
    pedido/minuto, e a segunda chamada caía em `provider=local` (heurística)
    porque o router desistia da janela em vez de esperar por ela.

    Uma sonda que só faz UM pedido nunca teria apanhado isto. A distinção que
    interessa é `is_llm`: se a segunda vier `False`, o sistema está a inventar
    texto — e é isso que o dono precisa de saber, não a latência.

    Demora até ~70 s quando a janela está fechada (é o router a esperar). Daí
    ser um passo próprio e não parte da sonda rápida.
    """
    corpo = json.dumps({
        "prompt": "Diz apenas: segunda chamada.",
        "task": "fast",
    }).encode()

    def _um() -> Dict[str, Any]:
        pedido = urllib.request.Request(
            url.rstrip("/") + "/llm/chat",
            data=corpo,
            headers={"Content-Type": "application/json", "X-Automaton-Token": token},
            method="POST",
        )
        inicio = time.monotonic()
        try:
            with urllib.request.urlopen(pedido, timeout=180) as resposta:
                dados = json.loads(resposta.read().decode())
        except Exception as exc:
            return {"ok": False, "erro": f"{type(exc).__name__}: {exc}"[:200]}
        meta = dados.get("meta") or {}
        return {
            "ok": True,
            "http_ms": int((time.monotonic() - inicio) * 1000),
            "provider": meta.get("provider"),
            "is_llm": meta.get("is_llm"),
        }

    primeira = _um()
    segunda = _um()
    ambas_reais = bool(primeira.get("is_llm")) and bool(segunda.get("is_llm"))
    return {
        "primeira": primeira,
        "segunda": segunda,
        "ambas_reais": ambas_reais,
        "veredicto": (
            "duas_respostas_reais"
            if ambas_reais
            else "segunda_caiu_em_heuristica"
            if primeira.get("is_llm")
            else "nenhuma_real"
        ),
    }


def main() -> int:
    token = ""
    import os
    token = os.environ.get("GITHUB_TOKEN", "") or os.environ.get("GH_TOKEN", "")
    relatorio = medir(token)

    # Se houver um backend publicado, medir o caminho completo.
    #
    # Primeiro VALIDAR o endereço, depois usá-lo. Sem esta ordem, um endereço
    # morto produzia «URLError: Name or service not known» — uma mensagem que
    # aponta para DNS quando o problema é um túnel que já morreu. A sonda chega
    # a ler o `ligacao.json` que tem `valido_ate`; ignorá-lo era desperdiçar a
    # única informação que dizia a verdade.
    import os
    url_backend = os.environ.get("BACKEND_URL", "")
    token_backend = os.environ.get("BACKEND_TOKEN", "apk-token-publico")
    repo = os.environ.get("REPO", "")
    if url_backend and repo:
        ligacao = ler_ligacao(repo, token)
        relatorio["ligacao"] = ligacao
        if not ligacao["valida"]:
            relatorio["motor"] = {"caminho": None, "erro": ligacao["motivo"]}
            relatorio["backend"] = {"ok": False, "erro": ligacao["motivo"]}
        else:
            url_backend = ligacao["url"]
            relatorio["motor"] = estado_do_motor(url_backend, token_backend)
            relatorio["backend"] = testar_backend(url_backend, token_backend)
            relatorio["repeticao"] = testar_repeticao(url_backend, token_backend)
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

    motor = relatorio.get("motor") or {}
    if motor.get("dados"):
        print("=" * 70)
        print(f"  MOTOR DO SERVIDOR ({motor['caminho']})")
        print("=" * 70)
        print(json.dumps(motor["dados"], indent=2, ensure_ascii=False)[:1800])
    elif motor:
        print(f"motor: não consegui ler ({motor.get('erro')})")

    backend = relatorio.get("backend")
    if backend:
        print("=" * 70)
        print("  CAMINHO COMPLETO (pedido ao backend publicado)")
        print("=" * 70)
        if not backend.get("ok"):
            print(f"❌ o backend não respondeu: {backend.get('erro')}")
        else:
            marca = "✅" if backend.get("acertou") else "⚠️ "
            print(f"{marca} texto: {backend['texto'][:90]}")
            print(f"   provider={backend['provider']} model={backend['model']} is_llm={backend['is_llm']}")
            print(f"   acertou Moçambique (Metical/MZN): {backend['acertou']} em {backend['http_ms']} ms")

    repeticao = relatorio.get("repeticao")
    if repeticao:
        print("=" * 70)
        print("  REPETIÇÃO (duas chamadas seguidas — a janela de 1/min)")
        print("=" * 70)
        marca = "✅" if repeticao["ambas_reais"] else "❌"
        print(f"{marca} veredicto: {repeticao['veredicto']}")
        for nome in ("primeira", "segunda"):
            r = repeticao[nome]
            if r.get("ok"):
                print(
                    f"   {nome:8} provider={r['provider']} "
                    f"is_llm={r['is_llm']} {r['http_ms']} ms"
                )
            else:
                print(f"   {nome:8} falhou: {r.get('erro')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

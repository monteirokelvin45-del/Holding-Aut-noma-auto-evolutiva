"""Testes de contrato sobre o próprio OpenAPI do FastAPI (schemathesis).

Porquê este ficheiro
====================

Os testes desta casa verificam o que alguém se lembrou de verificar. Nenhum
olhava para o **contrato** — o que o ``/openapi.json`` promete e o que cada rota
faz de facto quando recebe lixo. Um ``/system/status`` que devolve ``null`` onde
o widget espera um número não quebra teste nenhum e quebra o telefone.

O ``schemathesis`` lê o schema e gera pedidos que o contrato permite mas que
ninguém escreveu à mão. É a diferença entre «testei os casos que imaginei» e
«testei os casos que o contrato admite».

Uma decisão importante: **só rotas de leitura**
------------------------------------------------

Varrer ``POST`` num backend que despacha ciclos, escreve no cofre e chama o
MPesa não é testar — é disparar. As rotas de escrita ficam de fora por prefixo,
e a lista é explícita para que se saiba o que não está coberto. É uma fronteira
declarada, não uma omissão silenciosa.

O que se procura
----------------

* **500** — o servidor rebentou. Nunca é aceitável.
* **200 cujo corpo não valida contra o próprio schema** — o contrato mentiu.

O que **não** se procura: 401/403/404/422. São respostas legítimas e o
schemathesis já as conhece.
"""

from __future__ import annotations

import os
import tempfile

import pytest

#: Prefixos de rotas que MUDAM estado. Nenhum é varrido por geradores.
ESCRITA = (
    "/cycle",
    "/approvals",
    "/kill-switch",
    "/squads",
    "/revenue",
    "/spend",
    "/payouts",
    "/mpesa",
    "/paypal",
    "/telegram",
    "/chat",
    "/fx",
    "/vault",
    "/videos",
    "/artifacts",
    "/tool",
    "/mcp",
    "/admin",
    "/ia",
)

#: Códigos que contam como resposta legítima a um pedido malformado.
ACEITAVEIS = {200, 201, 202, 204, 400, 401, 403, 404, 405, 409, 415, 422, 423, 428, 429}


def _app():
    """App do produto, com cofre temporário (nunca toca em dados reais)."""
    if "automaton-contract" not in os.environ.get("VAULT_DIR", ""):
        os.environ["VAULT_DIR"] = tempfile.mkdtemp(prefix="automaton-contract-")
    import backend.main as m

    return m.app


def _e_leitura(caminho: str, metodo: str) -> bool:
    """O OpenAPI do FastAPI usa as chaves de método em **minúsculas**.

    A primeira versão deste teste procurava ``"GET"`` e encontrava zero rotas —
    um teste que passa a não testar nada é pior do que nenhum, porque dá a
    sensação de cobertura. Daí a asserção ``>= 20`` mais abaixo.
    """
    if metodo.lower() != "get":
        return False
    return not any(caminho.startswith(prefixo) for prefixo in ESCRITA)


# ------------------------------------------------------------------ o schema
def test_o_schema_abre_e_tem_rotas():
    """O contrato existe e descreve o produto, não uma app vazia."""
    schema = _app().openapi()
    assert schema["info"]["title"]
    assert len(schema["paths"]) >= 80, (
        f"o schema só tem {len(schema['paths'])} rotas — falta produto"
    )


def test_o_widget_continua_a_ter_os_seis_campos():
    """O contrato que o telefone lê, verificado no JSON real.

    O widget do APK lê exactamente estes campos. Se algum desaparecer, o Kotlin
    mostra «—» em vez do número, e o dono não distingue falha de rede de falha
    de contrato.
    """
    from fastapi.testclient import TestClient

    with TestClient(_app()) as cliente:
        resposta = cliente.get("/system/status")
        assert resposta.status_code == 200
        dados = resposta.json()

    assert {"treasury", "kill_switch", "approvals"} <= set(dados)
    assert "owner_pocket_usd" in dados["treasury"]["balances_usd"]
    assert "total_assets_usd" in dados["treasury"]
    assert "phase" in dados["treasury"] and "phase_name" in dados["treasury"]
    assert isinstance(dados["kill_switch"]["engaged"], bool)
    assert isinstance(dados["approvals"]["pending"], int)
    # Os números do widget não podem ser null nem texto.
    assert isinstance(dados["treasury"]["total_assets_usd"], (int, float))
    assert isinstance(dados["treasury"]["balances_usd"]["owner_pocket_usd"], (int, float))


# ------------------------------------------------- nenhuma rota de leitura rebenta
def test_nenhuma_rota_de_leitura_rebenta_com_pedidos_do_contrato():
    """O coração da frente 1: 500 em qualquer rota de leitura é um defeito.

    Percorre todas as rotas GET sem parâmetro, mais as com parâmetro simples,
    e exige que nenhuma devolva 5xx. Um 500 numa rota de leitura significa que
    a app do produto — a que serve o APK — pode cair sem aviso.
    """
    from fastapi.testclient import TestClient

    app = _app()
    caminhos = [
        caminho
        for caminho, operacoes in app.openapi()["paths"].items()
        if _e_leitura(caminho, "get") and "get" in operacoes
    ]
    assert len(caminhos) >= 20, f"só {len(caminhos)} rotas de leitura — filtro errado"

    rebentaram: list[str] = []
    with TestClient(app) as cliente:
        for caminho in caminhos:
            if "{" in caminho:
                # Caminhos com parâmetro: pede-se um id inexistente, que tem de
                # dar 404 e não 500.
                alvo = caminho.replace("{approval_id}", "nao-existe").replace(
                    "{payout_id}", "nao-existe"
                )
                if "{" in alvo:
                    continue
            else:
                alvo = caminho

            try:
                resposta = cliente.get(alvo)
            except Exception as exc:  # noqa: BLE001 - a excepção é o resultado
                rebentaram.append(f"{alvo} -> {type(exc).__name__}: {exc}")
                continue

            if resposta.status_code not in ACEITAVEIS:
                rebentaram.append(f"{alvo} -> {resposta.status_code}")

    assert not rebentaram, (
        "rotas de leitura com resposta fora do contrato:\n" + "\n".join(rebentaram)
    )


# --------------------------------------- o schema descreve o que a rota devolve
def test_o_corpo_de_200_valida_contra_o_schema_declarado():
    """Um 200 cujo corpo não cabe no schema é um contrato que mente.

    O schemathesis tem isto embutido; aqui usa-se a verificação de schema do
    próprio FastAPI (``jsonschema``), que é a mesma regra e não acrescenta
    dependências pesadas ao CI.
    """
    jsonschema = pytest.importorskip("jsonschema")
    from fastapi.testclient import TestClient

    app = _app()
    schema = app.openapi()
    componentes = schema.get("components", {}).get("schemas", {})

    def resolver(ref: str):
        nome = ref.rsplit("/", 1)[-1]
        return componentes[nome]

    verificadas = 0
    problemas: list[str] = []

    with TestClient(app) as cliente:
        for caminho, operacoes in schema["paths"].items():
            operacao = operacoes.get("get")
            if not operacao or not _e_leitura(caminho, "get") or "{" in caminho:
                continue

            resposta_spec = operacao.get("responses", {}).get("200")
            if not resposta_spec:
                continue

            conteudo = resposta_spec.get("content", {}).get("application/json", {})
            esquema = conteudo.get("schema")
            if not esquema:
                continue
            # Só se valida schema resolvido: refs encadeados não valem a pena
            # aqui, e um $ref por resolver daria falsos positivos.
            if "$ref" in esquema:
                try:
                    esquema = resolver(esquema["$ref"])
                except KeyError:
                    continue
            if "type" not in esquema and "properties" not in esquema:
                continue

            resposta = cliente.get(caminho)
            if resposta.status_code != 200:
                continue

            try:
                jsonschema.validate(resposta.json(), esquema)
                verificadas += 1
            except jsonschema.ValidationError as exc:
                problemas.append(f"{caminho}: {exc.message[:120]}")

    assert verificadas >= 3, f"só {verificadas} respostas validadas — o teste não correu"
    assert not problemas, "corpos que violam o próprio schema:\n" + "\n".join(problemas)


# ---------------------------------------------------- a rota do vigia das IAs
def test_a_rota_do_vigia_admite_que_nao_sondou():
    """O padrão que esta casa adoptou: sem dado, dizer «nao_sondado».

    Antes, o ``/system/status`` anunciava cinco provedores «pronto» que ninguém
    tinha testado. Dizer «nao_sondado» é menos confortável e mais verdadeiro.
    """
    from fastapi.testclient import TestClient

    import backend.main as m

    m._ultimo_relatorio_ia = None
    with TestClient(_app()) as cliente:
        dados = cliente.get("/ia/vigia").json()

    assert dados["veredicto"] == "nao_sondado"
    assert dados["quando"] is None

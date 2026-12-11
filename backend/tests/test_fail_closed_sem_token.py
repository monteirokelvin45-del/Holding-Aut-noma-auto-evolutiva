"""Em produção, um servidor sem token NÃO pode aceitar escritas.

Foi medido a 2026-12-11 no serviço do Render criado a partir do `render.yaml`:

```
GET https://holding-aut-noma-auto-evolutiva.onrender.com/health
  -> "token_exigido": ""            (nenhum token configurado)

GET .../auth/verificar   (sem token nenhum)
  -> HTTP 200
```

O `require_token` fazia `if not expected: log.warning(...); return` — avisava
num log e deixava passar. Um serviço nascido do blueprint (onde
`API_ACCESS_TOKEN` tem `sync: false` e vem vazio até alguém o preencher) ficava
com todas as escritas abertas a quem soubesse o URL, e o único sinal era uma
linha de `WARNING`.

«Sem token configurado» não é «sem autenticação»: é «não configurado». A
resposta passa a ser **503**, que é o código certo para isso — e não 401, que
mandaria o cliente procurar um token que está correcto.

Estes testes fixam os três casos que se confundem:
  1. produção sem token          -> 503 (não 200, não 401)
  2. produção com token, sem ele -> 401
  3. produção com token, com ele -> 200
  4. fora de produção, sem token -> aberto (deliberado)
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend import main as modulo
from backend.main import app

TOKEN = "token-de-teste-para-o-fail-closed-1234567890"

ROTA_ESCRITA = "/auth/verificar"


def _cliente_com(env: str, token: str) -> TestClient:
    """Cliente com `app_env` e `api_access_token` forçados.

    Mexe-se no objeto de settings em vez do ambiente: o módulo já leu o
    ambiente ao importar, e reimportá-lo para cada teste traria o estado
    partilhado de volta.
    """
    antigo_env = modulo.settings.app_env
    antigo_token = modulo.settings.api_access_token
    # `Settings` é um dataclass frozen: atribuir dá FrozenInstanceError. Usa-se
    # `object.__setattr__`, que é o que o próprio `frozen` usa por dentro — em
    # vez de reimportar o módulo, que traria de volta todo o estado partilhado.
    object.__setattr__(modulo.settings, "app_env", env)
    object.__setattr__(modulo.settings, "api_access_token", token)
    return TestClient(app), antigo_env, antigo_token


def _restaurar(antigo_env: str, antigo_token: str) -> None:
    object.__setattr__(modulo.settings, "app_env", antigo_env)
    object.__setattr__(modulo.settings, "api_access_token", antigo_token)


def test_producao_sem_token_recusa_com_503() -> None:
    """O caso medido: serviço do Render com API_ACCESS_TOKEN vazio."""
    cliente, env, tok = _cliente_com("production", "")
    try:
        resposta = cliente.get(ROTA_ESCRITA)
    finally:
        _restaurar(env, tok)

    assert resposta.status_code == 503, (
        "um servidor de produção sem token aceitou (ou recusou como 401) uma "
        f"rota de escrita: deu {resposta.status_code}. Se for 200, as escritas "
        "estão abertas. Se for 401, o cliente é mandado procurar um token "
        "quando o problema é a configuração do servidor."
    )
    # A mensagem tem de dizer o que fazer: é lida por quem administra, não
    # por quem chama.
    assert "API_ACCESS_TOKEN" in resposta.text


def test_producao_sem_token_nao_e_401() -> None:
    """503 e 401 querem dizer coisas diferentes, e a diferença é acionável."""
    cliente, env, tok = _cliente_com("production", "")
    try:
        resposta = cliente.get(ROTA_ESCRITA)
    finally:
        _restaurar(env, tok)
    assert resposta.status_code != 401


def test_producao_com_token_continua_a_pedir_o_token() -> None:
    """O comportamento que já estava certo não pode ser estragado."""
    cliente, env, tok = _cliente_com("production", TOKEN)
    try:
        sem = cliente.get(ROTA_ESCRITA)
        com = cliente.get(ROTA_ESCRITA, headers={"X-Automaton-Token": TOKEN})
        revogado = cliente.get(
            ROTA_ESCRITA, headers={"X-Automaton-Token": "apk-token-publico"}
        )
    finally:
        _restaurar(env, tok)

    assert sem.status_code == 401
    assert com.status_code == 200
    assert revogado.status_code == 401, (
        "apk-token-publico voltou a ser aceite: é o token que esteve num "
        "ficheiro público."
    )


def test_desenvolvimento_sem_token_continua_aberto() -> None:
    """Fora de produção, um ambiente local sem token é deliberado."""
    cliente, env, tok = _cliente_com("development", "")
    try:
        resposta = cliente.get(ROTA_ESCRITA)
    finally:
        _restaurar(env, tok)

    assert resposta.status_code != 503, (
        "o 503 de «não configurado» saltou para fora de produção e vai "
        "partir os testes locais e o emulador"
    )

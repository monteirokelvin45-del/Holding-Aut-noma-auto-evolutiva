# NOTICE — Automaton Holding

Este ficheiro existe por causa de uma regra: **só entra código externo com
licença verificada no ficheiro LICENSE (não no README), e com registo aqui.**
Se não está nesta lista, não foi copiado.

## 1. Código extraído de repositórios externos

**Nenhum, até à data (2026-12-08).**

O cérebro resiliente (`backend/brain/router.py`), a persistência durável
(`backend/persistence/`), os testes e o endpoint `/api/brain/status` são código
original desta holding. As ideias de desenho
(circuit-breaker, failover, sonda activa) são padrões públicos, não código
copiado. O router legado (`backend/core/llm_router.py`) também é original.

Quando houver extracção, cada entrada passa a ter:

```
Repositório: <url>
Commit:      <sha>
Licença:     MIT | Apache-2.0  (verificada em <path>/LICENSE do repo, commit <sha>)
Extraído:    <ficheiros/funções> -> <destino neste repo>
Motivo:      <porquê reescrever em vez de copiar>
```

## 2. Dependências de runtime (Fase 1)

Verificado com `pip-licenses --format=json` no venv desta sessão
(26 pacotes, 2026-12-08). Nenhuma GPL/AGPL/CC-BY-NC.

| Pacote | Licença | Uso |
|---|---|---|
| fastapi | MIT | API HTTP |
| uvicorn | BSD-3-Clause | servidor ASGI |
| pydantic / pydantic_core | MIT | validação de configuração |
| httpx / httpcore / h11 | BSD-3-Clause | chamadas HTTP aos provedores e `MockTransport` nos testes |
| anyio | MIT | concorrência (via FastAPI) |
| starlette | BSD-3-Clause | base do FastAPI |
| PyYAML | MIT | configuração |
| websockets | BSD-3-Clause | `/ws/live` |
| python-dotenv | BSD-3-Clause | `.env` |
| certifi | MPL-2.0 | CA bundle (permissiva, ficheiro-level copyleft) |
| idna / click / packaging / typing_extensions / annotated-types / iniconfig / pluggy / uvloop / watchfiles / httptools / ruff | MIT / BSD / Apache-2.0 / PSF-2.0 | ferramentas e utilitários |

**Nenhuma dependência nova foi adicionada na Fase 1 nem na Fase 2.** O brain e
a persistência usam `httpx`, já pinado em `requirements-deploy.txt`. O SDK
`supabase-py` foi deliberadamente **não** usado: três verbos HTTP resolvem o que
precisamos sem trazer dezenas de pacotes a um deploy de 6 dependências.

## 3. Serviços de terceiros (não é código, é infraestrutura)

Uso sujeito aos termos de cada serviço; todos em plano gratuito sem cartão, até
à data:

- GitHub (código, Actions, Models), pypi (pacotes)
- OVHcloud AI Endpoints (anónimo, 2 RPM/IP/modelo)
- AI Horde (voluntário, anónimo)
- Kilo Gateway (requer chave + créditos — **não** é keyless)
- Groq, Google Gemini (free tier com chave)
- Supabase (Postgres free, sem cartão; pausa após 7 dias de inactividade —
  mitigada pelo keep-alive de 12 min), Render (host free, sem cartão; adormece
  após 15 min e tem disco efémero — mitigado pelo mesmo cron e pelo espelho no
  Postgres), edge-tts (TTS MIT), MoviePy

## 4. O que este ficheiro não é

Não é uma licença da Automaton Holding. É o registo de proveniência que a Regra
2 exige. Enquanto a Secção 1 disser "nenhum", qualquer semelhança com código
externo é coincidência de padrão — e se deixar de ser, este ficheiro é o
primeiro a ser corrigido.

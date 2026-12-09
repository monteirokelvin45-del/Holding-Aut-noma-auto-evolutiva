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

### 2.1 Verificação automática (Fase 2, 2026-12-09)

A tabela acima era uma fotografia à mão. Passou a haver um verificador que corre
no CI a cada PR e **falha** o merge se aparecer copyleft forte:

```
python scripts/verificar_licencas.py      # no job «pytest + cobertura»
```

Estado medido hoje, com `pip-licenses --format=json` no venv do CI
(**52 pacotes**, não 26 — a tabela acima ficou desactualizada e é por isso que
o verificador existe):

| Licença | Pacotes |
|---|---|
| MIT | 23 |
| MIT License | 10 |
| BSD-3-Clause / BSD License / BSD-2-Clause | 11 |
| Apache-2.0 / Apache Software License | 3 |
| MPL-2.0 | 2 (`certifi`, `hypothesis`) |
| PSF-2.0 | 1 (`typing_extensions`) |
| Apache-2.0 OR BSD-2-Clause | 1 |

**GPL, AGPL, SSPL e CC-BY-NC: nenhuma.** Os únicos dois MPL-2.0 estão
registados com nota: `certifi` é copyleft *ao nível do ficheiro* (usá-lo sem o
modificar não impõe nada ao nosso código) e `hypothesis` nem sequer entra no
deploy — é ferramenta de teste.

### 2.2 Duas licenças avaliadas e uma rejeitada (2026-12-09)

**LiteLLM — aceite como referência, NÃO como dependência.** O `LICENSE` do
repositório diz, literalmente, que a pasta `enterprise/` tem licença própria e
o resto é MIT. Aceite como *ideia* (orçamento por chave, failover) — que já
está implementada em `backend/brain/router.py` sem a biblioteca. Recusada como
dependência por duas razões: o `enterprise/` é proprietário e o gate é uma
verificação de chave contra um servidor deles; e em 2026 houve **dois ataques
de supply-chain** a publicar versões maliciosas do LiteLLM no PyPI. Um deploy a
24/7 não ganha nada em trazer um gateway inteiro para fazer o que 200 linhas
nossas já fazem.

**Postiz — rejeitado.** AGPL-3.0. Um serviço servido por rede sob AGPL obriga a
publicar o código do servidor inteiro; a regra do projecto não o admite.

**MetaGPT — MIT confirmado** no `LICENSE`. Não foi copiada uma linha; os
padrões de papel/protocolo são desenho, não código.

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

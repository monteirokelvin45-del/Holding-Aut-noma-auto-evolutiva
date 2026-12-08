# BLUEPRINT V2 — Automaton Holding

**Versão:** 2.0 · **Data:** 2026-12-08 · **Autor:** equipa de engenharia (agente)
**Aprovação pendente:** Presidente (via APK / mensagem "PRESIDENTE APROVA")

Este documento registra o plano, as **decisões** e o que está **em dívida**.
Regra que vale para tudo aqui: só entra o que foi testado. "Deve funcionar"
não é resultado; "testei e deu X" é.

---

## 0. Restrições invioláveis

| Restrição | Como se cumpre |
|---|---|
| Orçamento **$0**, sem cartão | Só pypi/npm/GitHub Actions/Supabase·Vercel free/APIs free/keyless. Nenhum passo deste blueprint cria cobrança. |
| Presidente só com telemóvel | Nada exige terminal. Deploy, build do APK e testes correm aqui ou no GitHub Actions; o Presidente instala o APK da Release e aprova no APK. |
| Único humano no ciclo | Gastos, postagens e decisões irreversíveis → `pending` no backend → aprovação no APK. Nenhum caminho alternativo. |
| Zero segredos no código | Só `env`/GitHub Secrets. `.env.example` sem valores. |
| Código externo | Só com LICENSE verificada (MIT/Apache-2.0) no ficheiro LICENSE e registo em `NOTICE.md`. |
| Qualidade | `pytest` + `ruff` verdes antes de qualquer PR. Sem testes = sem merge. |
| Uma fase, um PR | Um PR por fase, no branch da sessão, com descrição e provas. Parar no fim e esperar aprovação. |

---

## 1. Estado do repositório (explorado antes de escrever código)

### `backend/`
- `backend/main.py` — app FastAPI de produção (2322 linhas), rotas `/health`,
  `/ia/vigia`, `/llm/chat`, `/cycle/run`, `/system/status`, `/agents/probe`.
  Já publica a impressão (sha256 truncado) do token exigido, para o APK poder
  verificar sem receber o token.
- `backend/core/llm_router.py` (1697 linhas) — router **legado**: quota por
  provedor (`RateLimiter`), `ProviderSpec`, chamadas reais a Groq, Gemini,
  GitHub Models, OpenRouter, Ollama e keyless (`llm7`, `pollinations`), e um
  motor heurístico local (`is_llm=False`) como último recurso.
  **Não tem** circuit-breaker com janela de 10 min, **não tem** sonda activa de
  5 min, **não tem** roteamento `fast`/`reasoning`, **não tem** `/api/brain/status`.
- `backend/core/llm_vigia.py`, `llm_smoke.py` — sondas e diagnósticos já
  existentes; a Fase 4 deve reaproveitá-los, não duplicá-los.
- `backend/config/settings.py` — `Settings` frozen dataclass + `_build_settings()`
  a partir de env. Toda a configuração nova entra aqui (nunca hardcoded).
- `backend/tests/conftest.py` — isola cofre (`VAULT_DIR` temporário), fixa
  `API_ACCESS_TOKEN=test-token`, desliga rede para LLM. Os testes novos
  respeitam isto e não precisam de rede (usam `httpx.MockTransport`).

### `android_apk/`
- Kotlin + Compose. `app/build.gradle.kts` **já** injecta
  `BuildConfig.BASE_URL`/`API_TOKEN` a partir de `-Pautomaton.baseUrl` ou
  `AUTOMATON_BASE_URL`. `data/EndpointSettings.kt`, `data/ApiService.kt` e
  `ui/ConnectionDialog.kt` são o que a Fase 3 vai alterar.

### `scripts/`
Automação operacional (sondas, `servir_publico.py` — túnel trycloudflare,
verificação de workflows). A Fase 2 aposenta o túnel; a Fase 4 reusa as sondas.

### `.github/workflows/` (12 workflows)
- `qualidade.yml` — ruff (bloqueia só F821/F822/F811/F402/PLW0127/PLR0124),
  vulture (só `unreachable` e `unused function`), pytest com 13 deselects de
  dependências opcionais.
- `01_autonomous_holding_cron.yml` — ciclo de 6 h, estado no branch `state/vault`.
- `02_build_android_apk.yml` — build do APK + servidor público via trycloudflare.
- `03_sonda_servidor.yml`, `04_manter_servidor.yml`, `05_provar_token.yml`,
  `06_libertar_kill_switch.yml`, `automaton_cloud_worker.yml`,
  `server_upptime_monitor.yml`, `uptime_monitor.yml`, `vigia_ia.yml`.

### Dependências novas
**Nenhuma.** O cérebro usa `httpx`, já em `requirements-deploy.txt`.
Licenças verificadas com `pip-licenses` (26 pacotes): MIT, BSD, Apache-2.0,
MPL-2.0, PSF-2.0. Nenhuma GPL/AGPL/CC-BY-NC.

---

## 2. Decisões

### 2.1 Cérebro novo em vez de cirurgia no router legado
`backend/brain/router.py` é um pacote novo; **não** substitui
`backend/core/llm_router.py` nesta fase. Motivo: o legado serve esquadrões em
produção e tem 740 testes a passar. Cirurgia nele, sem prova, arriscava o ciclo
inteiro. O brain é o caminho novo; a migração dos chamadores é Fase 4, depois de
7 dias de provas. **Dívida assumida:** dois routers coexistem até lá.

### 2.2 Ordem de failover = ordem da missão, com a verdade sobre cada provedor
1. **Keyless** — OVHcloud → Kilo Gateway → AI Horde → `llm7` → `pollinations`
2. **Free com chave via env** — Groq → Gemini → GitHub Models
3. **Local** — Ollama (`OLLAMA_ENABLED=false` por omissão)
4. **Motor heurístico local** (`is_llm=False`) — nunca finge ser LLM

Verificado por pesquisa em 2026-12-08:

| Provedor | Endpoint | Chave | Realidade medida |
|---|---|---|---|
| OVHcloud AI Endpoints | `https://oai.endpoints.kepler.ai.cloud.ovh.net/v1` | não | Anónimo, **2 RPM/IP/modelo**. `Olala-v1.0-mini-7A1B` (7B) + especializados. |
| Kilo Gateway | `https://ai-gateway.kilo.ai/api/v1` | **sim** | **Não é keyless**: exige chave e créditos; sem saldo responde **402**. Fica `down` sem `KILO_API_KEY`. |
| AI Horde | `https://oai.aihorde.net/v1` | não (pública `0000000000`) | Anónimo, mas voluntário: 2–30 s e pode não ter workers. É o caso de uso do breaker. |
| llm7 / pollinations | `api.llm7.io/v1`, `text.pollinations.ai/openai` | não | Já usados pelo router legado; pollinations deu 3/3 em 2026-12-02. |

Kilo está na lista keyless por pedido explícito da missão, mas com
`requires_key=True` e sem chave o estado é **`down`**, não `healthy`. Um painel
que dissesse "keyless OK" com o Kilo sem chave seria exactamente a mentira que a
Regra 4 proíbe.

### 2.3 Circuit-breaker passivo + sonda activa, sem threads no import
- Timeout, RateLimit (429), 5xx, erro de rede **e qualquer outra falha do
  provedor** degradam-no por `BRAIN_DEGRADE_SECONDS` (600 s).
  *Porque qualquer falha:* um 401/402/404 é tão inutilizável como um 500, e
  deixá-lo fora do breaker fazia cada ciclo gastar uma chamada morta.
- Provedor degradado é **saltado sem gastar chamada**. A falha conta como sonda
  falhada, portanto a próxima sonda só é devida 5 min depois.
- Aos ≥ `BRAIN_PROBE_INTERVAL_SECONDS` (300 s), é feita uma **sonda mínima**
  (8 tokens) antes de o saltar; se responder, volta a `healthy` e a chamada real
  segue.
- **Nada arranca no import**: sem threads, sem rede, sem I/O. O singleton é
  criado no primeiro pedido. Importar o módulo num teste não toca no disco nem
  na rede. `probe_all()` existe para o cron da Fase 4.

### 2.4 Roteamento por tarefa
- `fast` (e tarefas não classificadas): keyless primeiro.
- `reasoning` (Juiz Eval, Jurídico, estratégia, código, análise, contabilidade):
  free tiers primeiro — modelos melhores, quota limitada mas previsível.
- A preferência é **ordem, não exclusão**: se o tier preferido falhar por
  inteiro, o outro é tentado antes do local. Um ciclo nunca pára por causa de
  uma preferência de qualidade.
- Groq usa `GROQ_MODEL_FAST` em `fast` e `GROQ_MODEL_REASONING` em `reasoning`.

### 2.5 Registo por chamada
Cada tentativa grava `{provider, latency_ms, tokens, outcome}` em:
- memória (últimas 5 000) → alimenta o `/api/brain/status`;
- JSONL no cofre (`vault_data/runtime/brain_calls.jsonl`) → sobrevive a
  reinícios e deploys, para a taxa de 24 h não zerar a cada ciclo novo.

Se o disco falhar, a chamada **continua** (auditoria não pode derrubar o ciclo).

### 2.6 `healthy` não é "provado"
Três estados (contrato que o APK vai consumir): `healthy`, `degraded`, `down`.
Mas `healthy` significa apenas **"sem falha conhecida"**. Um provedor
configurado e nunca chamado aparece como `healthy` com `reason:
"nunca_testado"`, `verified: false` e latências a `null`. Só depois de responder
com sucesso é que `verified` passa a `true`. O painel «Motor de IA» pode assim
distinguir "deve dar" de "deu" — que é exactamente a diferença que a Regra 4
exige. O `summary` inclui `verificados` e uma `nota` com esta definição.

### 2.7 `/api/brain/status` é público e não toca na rede
Público como `/health` e `/ia/vigia`: o APK tem de ler o painel «Motor de IA»
sem token. Não contém segredos — só `configured: true/false`, nunca valores de
chave. **Não sonda** ao ser chamado: um painel que bloqueia 30 s por provedor
morto é um painel que o Presidente fecha. As sondas acontecem no ciclo
(`complete()`/`probe_all()`).

---

## 3. Fases

### FASE 1 — Cérebro resiliente  ← *este PR*
Entregue: `backend/brain/router.py`, `GET /api/brain/status`, 31 testes com
`httpx.MockTransport` e relógio falso, `.env.example` documentado, settings
tipados.

Critérios de aceitação e prova:
| Critério | Prova |
|---|---|
| Failover por ordem keyless → free → Ollama → local | `test_failover_usa_o_primeiro_que_responde`, `test_ordem_keyless_antes_de_free_e_local_no_fim`, `test_default_providers_seguem_ordem_da_missao` |
| Falha degrada 10 min | `test_falha_degrada_por_dez_minutos` |
| Sonda a cada 5 min reactiva | `test_sonda_activa_reactiva_antes_da_penalizacao_expirar`, `test_sonda_falhada_mantem_degradado...` |
| Nunca bloqueia o ciclo | `test_todos_falham_cai_no_local_sem_levantar`, `test_timeout_degrada_e_nao_propaga` |
| Roteamento fast/reasoning | `test_reasoning_tenta_free_primeiro`, `test_reasoning_cai_no_keyless_se_free_falhar` |
| Registo `{provider, latency_ms, tokens, outcome}` | `test_registo_jsonl_tem_provider_latency_tokens_outcome`, `test_registo_sobrevive_a_reinicio` |
| Status por provedor + 24 h | `test_status_estrutura_esperada_pelo_painel`, `test_endpoint_api_brain_status` |
| Zero segredos no status | `test_status_nunca_expoe_chaves` |

**Limite honesto:** este ambiente **não tem rede para OVH/Kilo/Horde** (só
pypi/GitHub). A prova acima é de comportamento (MockTransport + relógio falso),
não de conectividade real. A conectividade real prova-se no GitHub Actions, que
tem rede aberta — passo da Fase 2, junto do smoke test.

### FASE 2 — Cloud fixa (fim do trycloudflare)  ← *em curso*
1. Projecto Supabase free (connector) ou Vercel free.
2. Backend pronto para host: `requirements.txt` enxuto, `/health`, CORS para o
   APK, `.env.example` documentado.
3. Migração SQLite → Postgres (cofre, eventos, aprovações) + script de migração
   e seed.
4. `03_deploy_backend.yml`: deploy a cada push em `main` a partir de secrets.
5. Cron 10–15 min com `GET /health`: mantém o host acordado, evita a pausa do
   Supabase e serve de monitor (falha ⇒ alerta).
6. Smoke real contra a URL fixa: `/health`, `/api/brain/status`, auth com
   `X-Automaton-Token`. **Mostrar as respostas reais.**

Decisões da fase (2026-12-08):

- **Render free** para o host, **não Vercel**: o plano Hobby da Vercel é
  «não comercial» e o projecto é uma empresa; e o APK usa WebSocket
  (`/ws/live`), que serverless não mantém. Render free não pede cartão nem
  restringe uso comercial.
- **Supabase free** para o Postgres: o Postgres free do Render **expira em 30
  dias e apaga os dados** — para um livro de contabilidade é inaceitável.
- **PostgREST com `httpx`, sem dependência nova**: o SDK `supabase-py` traria
  dezenas de pacotes a um deploy que tem 6; o que precisamos são três verbos.
- **Disco é cache, Postgres é a verdade.** O `vault_store` restaura do Postgres
  quando o ficheiro local não existe (o cenário de o host acordar com o disco
  limpo) e espelha em cada escrita. Se o espelho falhar, o ciclo continua e o
  `/health` mostra `vault.cloud.falhas` e `ultimo_erro` — um backup que falha em
  silêncio é um backup que não existe.
- **Keep-alive a cada 12 min** serve duas coisas: impede o Render de adormecer
  (15 min ociosos) e mantém o Supabase fora da pausa de 7 dias (plano free).
- **Nada de auto-merge dos deploys:** o hook do Render é disparado pelo workflow
  e o smoke corre a seguir; se o smoke falhar, o job falha e abre issue.

### FASE 3 — APK v2 (posto de comando)
1. Fora o ecrã "Ligar ao backend" do arranque: URL/token de `BuildConfig`,
   injectados pelo Actions a partir de repository variables.
2. Fallback silencioso: últimas 3 URLs em DataStore; ecrã manual escondido em
   Configurações → Avançado.
3. `/health` a responder no arranque ⇒ o ecrã de conexão nunca aparece.
4. Design system: accent único `#22d3ee`; verde/amarelo/vermelho só para estado;
   kickers 10sp uppercase; pipeline de 6 fases no Ao Vivo; métricas em grid com
   valor > label.
5. **Não compilar localmente** (Gradle/Maven bloqueados aqui). Garantir
   `02_build_android_apk.yml` verde e artifact publicado em Release.

### FASE 4 — Ciclo vivo
1. Workflow diário: Scout → validação → produção (1 peça, edge-tts + MoviePy) →
   fila de aprovação no backend.
2. Toda decisão de gasto/postagem cria `pending` para o APK.
3. Painel «Motor de IA» no APK consome `/api/brain/status`.
4. Migrar os chamadores do router legado para o brain, com o legado como rede de
   segurança até 7 dias de ciclos sem falha.

---

## 4. Dívida conhecida (não escondida)

| # | Dívida | Fase |
|---|---|---|
| 1 | Dois routers coexistem; chamadores ainda usam o legado | 4 |
| 2 | Conectividade real dos provedores keyless não foi medida (sem rede para eles aqui) | 2 |
| 3 | Kilo exige chave + créditos: **não** é keyless, apesar da premissa da missão | — (facto) |
| 4 | AI Horde pode não ter workers; o breaker cobre, mas a latência é 2–30 s | — |
| 5 | `NOTICE.md` criado nesta fase, mas completo só quando houver código extraído | 2–4 |
| 6 | `/api/brain/status` não sonda; a sonda activa corre dentro do ciclo | 4 |
| 7 | Sem conta Render/Supabase não há URL fixa: a última milha depende do Presidente (ver `docs/FASE2_CLOUD.md`) | 2 |
| 8 | Fila SQLite (`tarefas`/`mortos`) continua local: num host com disco efémero perde-se num reinício. Migrar só quando o worker passar a correr no host | 4 |
| 9 | Escrita concorrente no cofre: última escrita ganha (não há multi-instância no plano free) | — (limite) |
| 10 | Cron de 12 min custa ~2400 min/mês de Actions: grátis em repo público, acima dos 2000 min em repo privado | 2 |

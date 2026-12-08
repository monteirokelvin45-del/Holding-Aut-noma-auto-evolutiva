# Fase 2 — Cloud fixa: o que o Presidente tem de fazer no telemóvel

Tudo o que é código já está feito e testado. Falta **uma coisa que só o dono
pode fazer**: criar as duas contas gratuitas e colar as chaves nos segredos do
GitHub. Não há forma de eu criar contas em seu nome, e pedir-lhe a chave por
mensagem seria violar a Regra 1 — as chaves vão directamente para o GitHub, eu
nunca as vejo.

Tempo estimado: **20 minutos**. Custo: **$0**, sem cartão em nenhum passo.

---

## Decisão tomada (e porquê)

| Peça | Escolha | Porque não a alternativa |
|---|---|---|
| Backend | **Render free** | Vercel Hobby é «não comercial» e o projecto é uma empresa; além disso o APK usa WebSocket (`/ws/live`), que serverless não mantém. Render free não pede cartão. |
| Base de dados | **Supabase free (Postgres)** | O Postgres free do Render **expira em 30 dias e apaga os dados** — inaceitável para a contabilidade. Supabase free não expira (pausa após 7 dias sem uso, resolvido pelo cron). |

Limites honestos do que vai ter:

- O host **adormece após 15 min** sem tráfego e acorda em ~1 min. O workflow
  `07_manter_host.yml` bate a cada 12 min para isso não acontecer.
- O disco do host é **apagado** em cada reinício → o cofre vive no Supabase e o
  disco é só cache (já implementado e testado).
- Supabase free: 500 MB, 2 projectos activos, pausa após 7 dias sem actividade
  (o cron escreve um `ping` a cada 12 min).

---

## Passo 1 — Supabase (a base de dados)

1. Abra `supabase.com` no telemóvel → **Start your project** → entre com GitHub.
2. **New project**:
   - Nome: `automaton-holding`
   - Região: **Frankfurt** (mais perto de Moçambique que os EUA)
   - Password da base de dados: o gestor de passwords do telemóvel gera e guarda.
   - Plano: **Free**. Não pede cartão.
3. Espere ~2 min até o projecto ficar verde.
4. **SQL Editor → New query** → cole todo o conteúdo de
   `docs/sql/001_cofre.sql` → **Run**. Deve dizer *Success. No rows returned*.
   Isto cria `cofre_documentos`, `eventos`, `aprovacoes`, `brain_calls`, `pings`.
5. **Project Settings → API** → copie dois valores:
   - `Project URL` (parece `https://abcdefgh.supabase.co`)
   - `service_role` key (em **Project API keys**; tem um aviso "secret" — é
     suposto: só o backend a usa, nunca o APK)

## Passo 2 — Render (o servidor)

1. `render.com` → **Get Started** → **GitHub** → autorize.
2. **New → Blueprint** → escolha o repositório
   `monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva` → **Connect**.
3. O Render lê o `render.yaml` do repositório e mostra o serviço
   `automaton-holding`. **Apply**.
4. Enquanto faz o primeiro build (~3 min), preencha **Environment**:
   - `API_ACCESS_TOKEN` → invente uma frase longa (ex.: 4 palavras + números).
     **Guarde-a**: é o token que o APK vai usar.
   - `SUPABASE_URL` → do Passo 1.
   - `SUPABASE_SERVICE_KEY` → do Passo 1.
   - `AUTOMATON_BASE_URL` → a URL do serviço (aparece no topo, tipo
     `https://automaton-holding.onrender.com`).
   - `GROQ_API_KEY` / `GEMINI_API_KEY` → opcionais; sem elas o cérebro usa os
     keyless (OVH/Horde).
5. Espere o estado **Live**. Abra a URL no browser: deve ver
   `Automaton Holding Corp API v1.0.0`.

## Passo 3 — GitHub Secrets (para o deploy e o monitor serem automáticos)

No GitHub, no telemóvel: repositório → **Settings** → **Secrets and variables**
→ **Actions** → **New repository secret**. Crie cinco:

| Nome | Valor |
|---|---|
| `AUTOMATON_BASE_URL` | a URL do Render |
| `AUTOMATON_API_TOKEN` | a mesma frase do `API_ACCESS_TOKEN` |
| `SUPABASE_URL` | do Passo 1 |
| `SUPABASE_SERVICE_KEY` | do Passo 1 |
| `RENDER_DEPLOY_HOOK` | Render → serviço → **Settings → Deploy Hook** → copiar |

> O `RENDER_DEPLOY_HOOK` é um URL secreto. Quem o tiver consegue pedir deploys;
> não dá acesso à conta. Se vazar, gera-se outro no Render e troca-se aqui.

## Passo 4 — Provar (eu faço, com o seu "ok")

Assim que os cinco segredos existirem, eu corro:

1. `03_deploy_backend.yml` → deploy + espera + smoke real.
2. `07_manter_host.yml` → keep-alive de 12 em 12 minutos.
3. `scripts/migrar_cofre.py --aplicar` → envia o cofre para o Postgres.

E mostro-lhe as respostas reais: `/health`, `/api/brain/status`, `/auth/verificar`
com e sem token. Se algo falhar, digo o quê e porquê — não "quase".

---

## Se preferir outro caminho

- **Já tem conta Supabase/Render?** Diga-me o nome do serviço e eu ajusto os
  workflows; as chaves continuam a ir só para os Secrets.
- **Quer Vercel em vez de Render?** Funciona para HTTP, mas perde o WebSocket
  do ecrã «Ao Vivo» e o plano Hobby é não comercial. Não recomendo.
- **Quer esperar?** O código fica pronto e o sistema continua a funcionar como
  hoje (túnel trycloudflare), com um router melhor e testes a mais.

---

## Se algo falhar (e como o diagnóstico diz qual é o problema)

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Actions: *«Falta o secret RENDER_DEPLOY_HOOK»* | segredo ainda não criado | criar em Settings → Secrets → Actions (Passo 3) |
| Render: build falha em `pip install` | `PYTHON_VERSION` diferente do esperado | o `render.yaml` já fixa `3.11.9`; confirmar em Environment |
| Render: *Live* mas `/health` dá 502 | app a arrancar / porta errada | Logs → deve dizer `Uvicorn running on http://0.0.0.0:$PORT` |
| `/health` responde mas `vault.cloud.ativo = false` | `SUPABASE_URL` ou `SUPABASE_SERVICE_KEY` em falta **no Render** (não só no GitHub) | Environment → preencher e **Manual Deploy** |
| `/api/brain/status` mostra `down` em `groq`/`gemini` | sem chave desses provedores | é o esperado: o cérebro usa OVH/AI Horde, que são keyless |
| Supabase: *relation "cofre_documentos" does not exist* | o SQL do Passo 1 não foi aplicado | SQL Editor → correr `docs/sql/001_cofre.sql` |
| Supabase: tabela existe mas a API devolve `[]` | falta GRANT (obrigatório desde 2026-05-30) | correr outra vez o fim do `001_cofre.sql` (secção *grants*) |
| Keep-alive verde mas sem efeito | `AUTOMATON_BASE_URL` vazio → o workflow avisa e **não** falha de propósito | criar o segredo; o cron seguinte já bate no host |
| Run vermelho em `main` no *Deploy backend* | esperado enquanto os segredos não existirem: o job falha em vez de fingir sucesso | desaparece no primeiro run após o Passo 3 |

## O que já está provado (antes das contas)

- `03_deploy_backend.yml` **correu** em `main` e parou exactamente em
  «Confirmar que os segredos existem» — não fingiu deploy.
- `07_manter_host.yml` **correu** e saiu verde com aviso, sem abrir issue,
  porque ainda não há URL. Um alerta que dispara sem avaria é ruído.
- `pytest`: **784 passed, 10 skipped** (medido agora, com os 15 deselects do CI),
  `ruff` (defeitos graves) verde.
- Smoke local contra o servidor a correr: `/health`, `/api/brain/status`,
  `401` sem token, `200` com token — 5/5 OK.

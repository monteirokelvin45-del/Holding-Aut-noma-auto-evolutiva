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

> ## Estado real deste passo (medido em 2026-12-09, 21h UTC)
>
> **A conta do Render existe e o repositório está ligado. O serviço, não.**
>
> A prova, e não a suposição: testei `https://automaton-holding.onrender.com`
> (o nome do `render.yaml`) com o passo 7 do `03_deploy_backend.yml`, que espera
> 8 minutos por um cold start. Respondeu:
>
> ```
> O host não respondeu a /health em 8 minutos.
> ```
>
> Testei também `automaton-holding-1`, `-api` e `-backend` (o Render
> acrescenta sufixo quando o nome está ocupado). Os quatro falharam.
>
> E os segredos continuam ausentes — anotações literais do run 48375363690:
>
> ```
> Falta o secret RENDER_DEPLOY_HOOK (Render → Settings → Deploy Hook).
> Sem URL: nem input, nem secret AUTOMATON_BASE_URL.
> ```
>
> ### O que falta, e são dois cliques
>
> No dashboard do Render (não no GitHub): o Blueprint pode ter sido criado sem
> **Apply**, ou o serviço ficou num estado que não chegou a *Live*. Confirma em
> **Dashboard → automaton-holding → Events**: tem de dizer `Live`, e o URL
> aparece no topo.
>
> Depois, no GitHub: **Settings → Secrets and variables → Actions**, criar
> `AUTOMATON_BASE_URL` (o URL do topo) e `RENDER_DEPLOY_HOOK` (Render →
> serviço → **Settings → Deploy Hook**).
>
> **Não consigo fazer nenhum destes passos.** O token do `gh` deste ambiente
> recebe **403** em `/actions/secrets/public-key` — é uma limitação de
> permissões, não uma escolha. E o Render exige sessão autenticada.
>
> ### Enquanto isso, o backend está no ar e com fecho
>
> O túnel do Actions serve o backend com um token de 256 bits por arranque, e a
> app descobre-o sozinha. Prova do run 48404300789:
>
> ```
> /health HTTP 200 · status=ok · websocket=True · token_exigido=32021c53150b
> /auth/verificar: sem token HTTP 401 · com o token do APK HTTP 200
> /api/brain/sondar: 1 de 4 provedores vivos
> ```
>
> A diferença face ao Render: o endereço muda a cada poucas horas, e a primeira
> ligação depois de uma mudança pode levar alguns segundos.

> ## Estado anterior (mantido como registo) deste passo (medido em 2026-12-09)
>
> **O Render ainda não está ligado.** O workflow `03_deploy_backend.yml` corre
> e falha de forma explícita, com estas duas anotações:
>
> ```
> Falta o secret RENDER_DEPLOY_HOOK (Render → Settings → Deploy Hook).
> Falta o secret AUTOMATON_BASE_URL (URL pública do serviço).
> ```
>
> Enquanto isso, o backend vive no túnel temporário do GitHub Actions, que se
> renova sozinho e é **descoberto pela app** (ela lê o endereço publicado e o
> token que vem com ele). Por isso o APK funciona hoje sem o Render — mas o
> endereço muda e a primeira ligação depois de uma mudança pode demorar.
>
> **O que só o dono da conta pode fazer** (não há API nem token que o faça por
> ti — o `gh` devolve 403 nos segredos):
>
> 1. `render.com` → **New → Blueprint** → escolher este repositório → **Apply**
>    (o `render.yaml` já tem build, start, `healthCheckPath: /health` e plano
>    free).
> 2. Preencher `API_ACCESS_TOKEN`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`,
>    `AUTOMATON_BASE_URL` no dashboard do Render.
> 3. Render → serviço → **Settings → Deploy Hook** → copiar o URL.
> 4. GitHub → **Settings → Secrets and variables → Actions** → criar
>    `RENDER_DEPLOY_HOOK` e `AUTOMATON_BASE_URL`.
>
> **Como provar quando estiver feito** — sem esperar pelo deploy:
>
> ```bash
> gh workflow run "Deploy backend (host fixo)" --ref main \
>   -f url="https://automaton-holding.onrender.com" -f so_testar=true
> ```
>
> O run tem de mostrar, no resumo:
>
> | Pedido | HTTP | Esperado |
> |---|---|---|
> | `GET /health` | 200 | 200 |
> | `GET /auth/verificar` sem token | 401 | 401 |
> | `GET /auth/verificar` com o token do APK | 200 | 200 |
>
> Se o do meio der 200, o `API_ACCESS_TOKEN` **não** está configurado no Render
> e as rotas de escrita estão abertas: corrige isso antes de dar o passo por
> bom. Se o último der 401, o token do APK não é o mesmo que está no Render.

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

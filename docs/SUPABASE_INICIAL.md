# Supabase — o que criar no início (passo a passo)

Este ficheiro é o guia de montagem do cofre cloud. Tudo o que o backup semanal
precisa está aqui: **duas tabelas, a URL e a chave**, e onde colar cada coisa.

O cliente é PostgREST puro (3 verbos: GET, POST upsert, PATCH). Não se usa o
SDK `supabase-py` — não há dependência nova a instalar.

---

## 1. Criar o projeto no Supabase

1. Entrar em https://supabase.com → «New project».
2. Escolher a organização, dar um nome (ex. `holding-autonoma`), região próxima
   (ex. `South America` ou `Europe`), senha do Postgres (guardar — só serve se
   algum dia precisar de entrar diretamente no banco).
3. Aguardar a criação (~1 minuto).

---

## 2. Copiar URL e chave (fazer agora, colar no GitHub depois)

No projeto criado, ir a **Settings → API** (ícone de engrenagem → API).

Copiar:

| O que | Onde fica | Para onde vai |
|---|---|---|
| `Project URL` | Settings → API → Project URL | GitHub secret `SUPABASE_URL` |
| `service_role` key (não a `anon`) | Settings → API → project API keys → `service_role` (esconder) | GitHub secret `SUPABASE_SERVICE_KEY` |

A `service_role` chave **nunca sai do backend** — ela é a chave de administrador
do PostgREST. É por isso que o workflow só a lê de `secrets.SUPABASE_SERVICE_KEY`
e nunca a imprime.

---

## 3. Criar as tabelas (colar no SQL Editor)

No projeto, ir a **SQL Editor → New query**, colar o SQL abaixo e **Run**.
É idempotente: rodar duas vezes não duplica nada.

```sql
-- Criado pelo setup inicial do cofre cloud da Holding Autónoma.
-- Colar em Supabase -> SQL Editor -> Run.

-- Tabela do cofre: um documento por chave, versão e conteúdo JSON.
create table if not exists public.cofre_documentos (
    nome           text primary key,
    conteudo       jsonb not null,
    versao         integer not null default 1,
    atualizado_em  timestamptz not null default now()
);

-- Registo das chamadas ao cérebro (IA): provedor, tarefa, resultado.
create table if not exists public.brain_calls (
    id            bigserial primary key,
    criado_em     timestamptz not null default now(),
    provider      text not null,
    tarefa        text not null default 'fast',
    latencia_ms   integer not null default 0,
    tokens        integer not null default 0,
    outcome       text not null default '',
    detalhe       text not null default ''
);

-- Índice para consultar por provedor/estado sem varrer a tabela toda.
create index if not exists idx_brain_calls_provider
    on public.brain_calls (provider, criado_em desc);

-- (Opcional, mas recomendado) Row Level Security desligado para a service_role.
-- A service_role key bypassa RLS por definição; a tabela é escrita apenas pelo
-- backup semanal com essa chave. Sem RLS, não há risco de a chave anon ler o
-- cofre, porque ninguém distribui a chave anon no cliente.
alter table public.cofre_documentos disable row level security;
alter table public.brain_calls disable row level security;
```

Colunas usadas pelo código (para conferir depois de criar):

| Tabela | Coluna | Usado por |
|---|---|---|
| `cofre_documentos` | `nome` (PK) | upsert por `on_conflict=(nome,)` |
| `cofre_documentos` | `conteudo` (jsonb) | guarda o documento do cofre |
| `cofre_documentos` | `versao` (int) | `schema_version` do documento |
| `cofre_documentos` | `atualizado_em` | `now()` a cada upsert |
| `brain_calls` | `provider`, `tarefa`, `outcome`, `detalhe`, `latencia_ms`, `tokens` | registo de sondas IA |
| `brain_calls` | `criado_em` | timestamp da chamada |

---

## 4. Colar as duas secrets no GitHub

No repositório, ir a **Settings → Secrets and variables → Actions** →
**New repository secret**. Criar duas:

1. Nome: `SUPABASE_URL` → Valor: o Project URL do passo 2
   (ex. `https://abcdefgh.supabase.co`)
2. Nome: `SUPABASE_SERVICE_KEY` → Valor: a chave `service_role` do passo 2

Não criar variáveis (variables) — têm de ser **secrets**, porque o workflow
as injeta como `env:` com `${{ secrets.SUPABASE_URL }}`.

---

## 5. O que muda depois disto

O workflow `.github/workflows/03_deploy_backend.yml` já tem o passo
«Migrar e guardar backup (semanal ou manual)» agendado às segundas às 3h UTC:

```
schedule:
  - cron: '0 3 * * 1'
```

Com as secrets preenchidas, esse passo:

1. Faz `--dry-run` → escreve `backup/plano.sql` (sem rede, pode ser lido no PR).
2. Faz `--aplicar` → upsert idempotente dos documentos do cofre em
   `public.cofre_documentos`.
3. Conta os documentos duráveis:
   ```http
   GET /rest/v1/cofre_documentos?select=chave
   ```
   com cabeçalhos `apikey` e `Authorization: Bearer <service_role>`.
4. Publica o artefacto `backup/` por 4 semanas.

Sem as secrets, o passo imprime:

```
::warning::Sem SUPABASE_URL/SUPABASE_SERVICE_KEY: o backup não é possível.
```

…e escreve `backup/ESTADO.txt` com `sem-credenciais`. É o que acontece hoje.

---

## 6. Atenção: plano gratuito do Supabase

O projeto gratuito **pausa após 7 dias sem uso**. Se o backup semanal for a
única coisa a tocar nele, ele acorda no próprio job e continua — mas vale
saber que a primeira leitura da semana pode demorar uns segundos a mais
(cold start).

---

## Resumo de execução (sua parte)

| Ordem | Ação | Onde |
|---|---|---|
| 1 | Criar projeto | supabase.com |
| 2 | Copiar `Project URL` e `service_role` key | Settings → API |
| 3 | Colar o SQL e Run | SQL Editor |
| 4 | Criar secrets `SUPABASE_URL` e `SUPABASE_SERVICE_KEY` | GitHub → Settings → Secrets → Actions |

Quando isso estiver feito, avisa e eu volto a disparar o run de backup para
provar que guarda de verdade (contagem > 0 em `backup/contagem.json`).
FIM
git add docs/SUPABASE_INICIAL.md && git commit -q -m "docs: guia de montagem inicial do Supabase (duas tabelas + duas secrets)" && git push origin HEAD:arena/632fbadc-holding-aut-noma-auto-evolutiv 2>&1|tail -1
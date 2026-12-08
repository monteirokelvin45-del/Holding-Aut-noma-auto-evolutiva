-- 001_cofre.sql — esquema durável da Automaton Holding (Postgres/Supabase)
--
-- Como aplicar (Presidente, telemóvel): Supabase → SQL Editor → colar → Run.
-- Idempotente: pode correr outra vez sem estragar nada.
--
-- Uma nota de 2026: projectos Supabase criados depois de 2026-05-30 exigem
-- GRANT explícito para o PostgREST. Sem os grants do fim deste ficheiro, a
-- tabela existe e a API devolve vazio — o pior tipo de falha, porque parece
-- que funciona.

-- ============================================================ cofre =========
-- Um documento por ficheiro do cofre (ledger, pending_approvals, …).
-- O conteúdo é o JSON completo: o backend continua a ler/escrever o mesmo
-- formato, e o Postgres só garante durabilidade.
create table if not exists public.cofre_documentos (
    nome          text primary key,
    conteudo      jsonb not null default '{}'::jsonb,
    versao        integer not null default 1,
    atualizado_em timestamptz not null default now(),
    criado_em     timestamptz not null default now()
);

comment on table public.cofre_documentos is
    'Cofre JSON da holding (espelho durável do vault_store).';
comment on column public.cofre_documentos.versao is
    'schema_version do documento. Não é controlo de concorrência.';

-- ============================================================ eventos =======
-- Registo append-only do que acontece (ciclos, aprovações, falhas).
create table if not exists public.eventos (
    id        bigint generated always as identity primary key,
    tipo      text not null,
    agente    text not null default 'system',
    payload   jsonb not null default '{}'::jsonb,
    criado_em timestamptz not null default now()
);
create index if not exists idx_eventos_criado_em on public.eventos (criado_em desc);
create index if not exists idx_eventos_tipo on public.eventos (tipo);

-- ============================================================ aprovações ====
-- Toda a decisão irreversível (gasto, postagem, pagamento) nasce aqui e só
-- sai com decisão humana. O APK lê e escreve nesta tabela — via backend,
-- nunca com chave de serviço.
create table if not exists public.aprovacoes (
    id           bigint generated always as identity primary key,
    pedido_id    text not null unique,
    tipo         text not null,
    titulo       text not null,
    descricao    text not null default '',
    valor_usd    numeric(12,2) not null default 0,
    payload      jsonb not null default '{}'::jsonb,
    estado       text not null default 'pendente'
                 check (estado in ('pendente', 'aprovado', 'rejeitado', 'expirado')),
    criado_em    timestamptz not null default now(),
    decidido_em  timestamptz,
    decidido_por text
);
create index if not exists idx_aprovacoes_estado on public.aprovacoes (estado, criado_em desc);

-- ============================================================ brain =========
-- Cada chamada ao cérebro: {provider, latency_ms, tokens, outcome}.
-- É isto que dá a taxa de sucesso de 24 h ao painel «Motor de IA».
create table if not exists public.brain_calls (
    id          bigint generated always as identity primary key,
    criado_em   timestamptz not null default now(),
    provider    text not null,
    tarefa      text not null default 'fast',
    latencia_ms integer not null default 0,
    tokens      integer not null default 0,
    outcome     text not null,
    detalhe     text not null default ''
);
create index if not exists idx_brain_calls_criado_em on public.brain_calls (criado_em desc);
create index if not exists idx_brain_calls_provider on public.brain_calls (provider, criado_em desc);

-- ============================================================ saúde =========
-- Ping do cron (10–15 min). Mantém o projecto Supabase acordado e serve de
-- prova de vida independente do host.
create table if not exists public.pings (
    id        bigint generated always as identity primary key,
    origem    text not null default 'cron',
    criado_em timestamptz not null default now()
);
create index if not exists idx_pings_criado_em on public.pings (criado_em desc);

-- ============================================================ grants ========
-- Só o service_role (backend) escreve. O anon não toca em nada disto: o APK
-- fala com o backend, e o backend decide. RLS ligada por precaução, sem
-- políticas para anon — o acesso anónimo fica fechado por omissão.
alter table public.cofre_documentos enable row level security;
alter table public.eventos enable row level security;
alter table public.aprovacoes enable row level security;
alter table public.brain_calls enable row level security;
alter table public.pings enable row level security;

grant usage on schema public to service_role;
grant select, insert, update, delete on public.cofre_documentos to service_role;
grant select, insert, update, delete on public.eventos to service_role;
grant select, insert, update, delete on public.aprovacoes to service_role;
grant select, insert, update, delete on public.brain_calls to service_role;
grant select, insert, update, delete on public.pings to service_role;
grant usage, select on all sequences in schema public to service_role;

-- Limpeza opcional (correr quando a tabela crescer): mantém 30 dias de pings
-- e 90 dias de chamadas ao cérebro.
-- delete from public.pings where criado_em < now() - interval '30 days';
-- delete from public.brain_calls where criado_em < now() - interval '90 days';

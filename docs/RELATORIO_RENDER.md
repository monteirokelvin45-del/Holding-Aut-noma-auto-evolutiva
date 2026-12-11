# O Render está no ar — relatório de 2026-12-11

**URL:** https://holding-aut-noma-auto-evolutiva.onrender.com
**Evidência:** run [48795265297](https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/actions/runs/48795265297), anotação lida pela API.

---

## 1. O `/health` — respondeu

O passo 7 devolveu `success` à primeira tentativa. O corpo, guardado em
`/tmp/prova/health.txt` e publicado como anotação:

```
HTTP 200
status=ok
versao=1.0.0
websocket=True
token_exigido=
commit=
url=
corpo: {"status":"ok","service":"automaton-holding-api","version":"1.0.0",
        "env":"production","websocket_disponivel":true,"url":"","origem":"",
        "token_exigido":"","started_at":"2026-12-11T13:37:05+00:00", ...}
```

**A porta está certa.** O `render.yaml` já usa `--port $PORT`, o serviço
arrancou, o WebSocket está disponível. **O ponto 1 não precisou de correcção.**

> O placeholder do seu pedido («cole o que /health devolveu») veio vazio, por
> isso fui buscá-lo eu. Três canais estavam fechados ao mesmo tempo — a anotação
> não aparecia, o log do run não abria, o artefacto não descarregava. Corrigido
> com um passo isolado que emite a anotação: agora lê-se pela API.

---

## 2. O que o `/health` revelou: o servidor não tem token

```
token_exigido = «»
```

E o passo 9, sem recorrer a nenhum token:

```
GET /auth/verificar  ->  HTTP 200
```

**As rotas de escrita estavam abertas a quem soubesse o URL.**

Não é falha do Render. É desenho nosso, em `backend/main.py`:

```python
if not expected:
    log.warning("API_ACCESS_TOKEN não configurado: rotas de escrita abertas.")
    return          # <- deixa passar tudo
```

Um serviço criado do `render.yaml` nasce com `API_ACCESS_TOKEN` vazio
(`sync: false`). Este é o **estado por omissão de um deploy novo** — e o único
sinal era uma linha de `WARNING` num log que ninguém lê.

É o mesmo defeito do `servir_publico.sh` em 2026-12-09 (token publicado e não
aplicado), noutro sítio. Uma regra falhada duas vezes merece código, não
cuidado.

### Corrigido (PR #59, fundido)

Em produção, servidor sem token responde **503** — «não configurado» — em vez
de aceitar. Não é 401: 401 manda o cliente procurar um token que pode estar
certo. Fora de produção continua aberto. 4 testes fixam os quatro casos.

**Isto não substitui o trabalho.** A solução é preencher `API_ACCESS_TOKEN`
com um token de 256 bits. Enquanto ninguém o fizer, o servidor recusa em vez
de fingir.

---

## 3. Backup semanal — existe, corre, não guarda nada

O workflow corre `schedule: "0 3 * * 1"`, o passo executa e publica artefacto
de 28 dias. O que ele diz, literalmente (run 48795495876):

```
::warning::Sem SUPABASE_URL/SUPABASE_SERVICE_KEY: o backup não é possível.
```

`backup/ESTADO.txt` contém `sem-credenciais`. Ou seja: **há um backup agendado
que não guarda nada**, e o artefacto publicado tem 28 dias de retenção e
nenhum dado dentro.

O desenho está certo — recusa-se a produzir um ficheiro vazio com nome de
backup, porque alguém confiaria nele. Falta a credencial.

**Accão sua:** Supabase → Project Settings → API → copiar `URL` e
`service_role key` para os segredos `SUPABASE_URL` e `SUPABASE_SERVICE_KEY`.

> Nota que dói: o Supabase free **pausa após 7 dias sem uso**. Sem esta
> credencial não há backup *nem* espelho durável do cofre — o Render free tem
> disco efémero.

---

## 4. Releases antigas → prerelease — feito

```
antes:  8 estáveis · 17 prerelease
depois: 1 estável   · 24 prerelease
```

As 7 marcadas levavam o alias `10.0.2.2` (endereço que só existe dentro de um
emulador) ou eram anteriores ao token. O corpo de cada uma diz a razão.

A estável que fica é `…-42-g1848780`.

---

## 5. Emulador com o `/ws/live` — o estado

O `/ws/live` remoto já está provado desde o run 48391027929 (`WebSocket ligado
ao servidor remoto`, 0 falhas). O que tem falhado desde então são **outras**
coisas, e hoje isolei-as:

| O que falhava | Causa | Estado |
|---|---|---|
| build do APK não arrancava | 8 pedidos ao `ligacao.json` sem credencial → 403 por limite de IP | **corrigido** (PR #60) |
| APK sem token → 401 em todas as escritas | marcador `token-do-emulador` entrava como token real | **corrigido** (PR #58) |
| «falhas de botões» em catadupa | eram sintomas dos dois acima | 6 → 2 |

E agora a guarda nova fez o seu trabalho no run 48796410006:

```
APK sem token: leituras funcionam, escritas respondem 401
::error::modo emulador e o APK saiu sem token: as escritas vão todas dar 401.
         O build não prova nada assim.
```

**O build falhou alto em vez de produzir um APK que parece funcionar.** Antes,
teria corrido o emulador e devolvido seis falhas a descrever sintomas.

**O que impedia:** não existe token em sítio nenhum. O `ligacao.json`
publicado expirou (`expirada.json`) e o Render não tem token. Sem um token, o
APK do emulador sai vazio por desenho — e um APK vazio não prova as escritas,
que é a razão de o emulador existir.

---

## 6. PR B — APK com URL fixa e token novo: bloqueado no ponto 2

A parte mecânica está feita e provada. Os 6 testes de
`backend/tests/test_link_estavel_do_apk.py` passam:

- a release recusa `10.0.2.2` e endereços de máquina local;
- o build recusa o token revogado e falha (não avisa);
- o endereço resolvido é publicado como output para a guarda da release poder
  lê-lo.

**O que falta é o token.** A cadeia já o procura por esta ordem, e todas as
fontes estão vazias:

1. `secrets.AUTOMATON_API_TOKEN` — vazio, e o `gh` daqui dá **403** em
   `/actions/secrets` (admin do repo, mas sem scope de Secrets);
2. `vars.AUTOMATON_API_TOKEN` — não existe;
3. `ligacao.json` publicado — expirou.

Gravar um token inventado no BuildConfig seria a pior saída possível: um APK
que instala, liga, e falha todas as escritas.

---

## O que preciso de si — três coisas

1. **Render → holding-aut-noma-auto-evolutiva → Environment →**
   `API_ACCESS_TOKEN = <256 bits>`. Pode gerar com
   `python -c "import secrets;print(secrets.token_urlsafe(48))"`.
2. **GitHub → Settings → Secrets and variables → Actions:** o **mesmo** valor
   em `AUTOMATON_API_TOKEN`, e `AUTOMATON_BASE_URL` =
   `https://holding-aut-noma-auto-evolutiva.onrender.com`.
3. **Supabase** → `SUPABASE_URL` e `SUPABASE_SERVICE_KEY` (para o backup
   deixar de ser um envelope vazio).

Com (1) e (2) executo o ponto 2, o ponto 6 — APK com URL fixa, token gravado,
**uma** release limpa — e volto com o emulador verde. Com (3) o backup passa a
guardar.

---

## Resumo

| Ponto | Estado |
|---|---|
| 1. Porta / `$PORT` | ✅ **nada a corrigir** — responde 200 |
| 2. Token novo + rejeitar o revogado | ⛔ servidor **sem token**; fail-open corrigido, falta preencher |
| 3. Backup semanal | ⚠️ agendado e a correr, **sem dados** (falta Supabase) |
| 4. Releases antigas → prerelease | ✅ **8 → 1** |
| 5. Emulador `/ws/live` | ⏳ provado antes; hoje bloqueado por falta de token |
| 6. PR B | ⛔ bloqueado no ponto 2; mecânica pronta e testada |

**Uma linha:** o Render está no ar e o `/ws/live` funciona; o que falta não é
código — é um token, e ele tem de ser colado por si porque o meu acesso aos
segredos é 403.

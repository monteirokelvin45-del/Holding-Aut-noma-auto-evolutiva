# Pedido 21 — relatório de fecho

**Data:** 2026-12-09, 21h UTC · **Ramo:** `main` @ `4cac57c` + #57 em revisão

---

## 1. O que está provado, com números

O smoke corre no GitHub Actions, com rede real, contra o servidor que serve o
APK. Run **[48404300789](https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/actions/runs/48404300789) → `success`**:

```
/health  HTTP 200 · status=ok · versao=1.0.0 · websocket=True
         token_exigido=32021c53150b
/auth/verificar  sem token         -> 401   (esperado 401)  OK
/auth/verificar  com token do APK  -> 200   (esperado 200)  OK
/api/brain/sondar: 1 de 4 provedores vivos  (sonda activa, rede tocada)
```

`32021c53150b` são os primeiros 12 hex de `sha256(token)`. O servidor exige-o:
não é um token publicado e ignorado.

**O emulador, com o `/ws/live` corrigido** — run
**[48391027929](https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/actions/runs/48391027929)**, `| Falhas | 0 |`:

```
OK  a app não está apontada a um alias de emulador
OK  o endereço do APK responde em HTTPS: /health 200 (status=ok)
OK  a app contactou seeing-charter-russell-unions.trycloudflare.com
OK  WebSocket ligado ao servidor remoto   <- o verde que faltava
OK  5 abas + sem FATAL EXCEPTION
```

A correcção do WebSocket remoto (PR #54) fica validada de ponta a ponta.

---

## 2. O que NÃO está provado, e porquê

### O Render: a conta existe, o serviço não

Testei `https://automaton-holding.onrender.com` — o nome do `render.yaml` —
com o passo que espera **8 minutos** por um cold start. Respondeu:

```
O host não respondeu a /health em 8 minutos.
```

Testei também `-1`, `-api` e `-backend` (o Render põe sufixo quando o nome está
ocupado). **Os quatro falharam** (runs 48375704895, 48377956048).

E os segredos continuam vazios — anotação literal do run 48375363690:

```
Falta o secret RENDER_DEPLOY_HOOK (Render → Settings → Deploy Hook).
Sem URL: nem input, nem secret AUTOMATON_BASE_URL.
```

**Não é falta de tentativa: é falta de permissão.** O token do `gh` deste
ambiente recebe **403** em `/actions/secrets/public-key` — não posso escrever
segredos. E o Render exige sessão autenticada, que eu não tenho.

### Consequência honesta

Os pontos 2, 3 e 5 do pedido — Postgres migrado, backup semanal, APK com URL
fixa e **uma** release limpa — **dependem dessa URL**. Não os executei, e
inventar um resultado seria pior do que dizer isto.

O backend **está** no ar, com fecho e com token: pelo túnel do Actions, que
muda de endereço a cada poucas horas. A app descobre-o sozinha — é essa a
descoberta que o run 48391027929 prova. A diferença face ao Render é a
estabilidade do endereço, não a segurança nem a funcionalidade.

---

## 3. As 6 falhas dos relatórios secundários (investigadas)

O run verde trazia `RELATORIO_BOTOES` com 4 falhas e `RELATORIO_DEEP` com 2
(25 verificações, 23 passaram).
**Não são do `/ws/live`** — são desvios entre os testes e a UI actual. Fui ao
log encontrar as seis, uma a uma:

| # | Falha literal | O que é, depois de ir ao log |
|---|---|---|
| 1 | `botão Ciclo: não encontrei «Ciclo» no ecrã` | **Teste.** O botão existe (`LiveOpsScreen.kt:251`) mas só na sub-aba Timeline; o teste procura-o a partir do ecrã inicial. |
| 2 | `toque não chegou ao botão: sem cartão e sem POST /treasury/payouts` | **Por confirmar.** O toque chegou (o teste nº 4 avança), mas não houve pedido HTTP. |
| 3 | `diálogo de endpoint não abriu` | **Teste.** A UI mostra «Procurar servidor agora» (`SettingsScreen.kt:124`); o cartão já está sempre aberto, portanto não há diálogo para abrir. |
| 4 | `aba Tesouro (paypal): não encontrei «Tesouro»` | **Teste, em cascata.** Herdou o ecrã de Configurações da falha 3 e nunca voltou atrás. |
| 5 | `sem modelo e o ecrã não avisa — o utilizador lê ONLINE` | **Teste — e o teste estava a mentir.** Ver abaixo. |
| 6 | `a app não mostra a contagem de agentes` | **Teste a ler o ecrã errado.** Ver abaixo. |

### A falha 5 era o teste a perguntar à porta errada

O teste lia `d.get('tem_modelo')` na **raiz** de `/agents`. Esse campo não está
na raiz: está dentro de `bridge` (`crew_bridge.py:435`,
`"bridge": crew_bridge.availability()`). Lido na raiz devolve sempre `None`, e
o teste concluía «sem modelo» **sempre** — mesmo num servidor com três.

O ecrã, esse, dizia a verdade. No dump do próprio run:

```
Motor de IA
ESTADO   ONLINE
MOTOR    LLM7
MODELOS  3
```

O teste é que estava errado, não a app. **Corrigido**: passa a ler
`bridge.tem_modelo` (com recuo para a raiz, para não partir servidores
antigos).

### A falha 6 escondia um número que não bate

O ecrã mostra, na primeira linha do dump, `AGENTES | 7 | A REVER | 0` — a
forma em blocos do cartão de RH. O teste só reconhecia o título
`AGENTES DE IA (n)`, que fica mais abaixo. **Corrigido** para aceitar as duas.

E aqui o resultado da correcção **não é «passou»** — é uma falha verdadeira e
diferente, que antes estava escondida atrás de um teste mal escrito:

```
a app diz 7 agentes e a API diz 17
```

**A app conta 7; o backend serve 17.** Não sei ainda de onde vêm os 7 (se é
paginação, se é uma lista antiga em cache, se são os que têm motor associado).
Fica nomeado — não o vou apresentar como resolvido.

Verifiquei as duas correcções contra o dump real do run (`textos_diretoria.txt`),
não contra a minha leitura do código.

## 3b. Um defeito sério apanhado a meio, e corrigido

Ao repetir o smoke às 21:31, o passo «Provar o token do APK» **falhou** com:

```
Falta o secret AUTOMATON_API_TOKEN (o token forte do Render).
```

Não era o secret. O passo 5 («Confirmar que os segredos existem») deu
`success`, e o mesmo código tinha passado 30 minutos antes. A causa estava duas
camadas abaixo: o recuo que lê `ligacao.json` fazia o pedido à API do GitHub
**sem credencial**. Sem autenticação o limite é de 60 pedidos/hora **por
endereço IP**, e os runners partilham IPs. Recebeu 403, o `curl -sf` falhou, o
`|| true` engoliu o erro — e a mensagem seguinte acusou o secret, o sítio
errado.

Duas correcções:
- o pedido leva `Authorization: Bearer $GH_TOKEN`, pelo que o limite é o da
  instalação e não o do IP partilhado;
- quando o recuo falha, imprime a resposta num `::warning::`. **Um recuo que
  falha calado manda procurar o defeito onde ele não está** — foi exactamente o
  que aconteceu aqui, e é a segunda vez nesta sessão que um teste mal
  instrumentado quase me fez acusar o componente errado.

Prova, run **[48410727397](https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/actions/runs/48410727397) → `success`**, passo 9 verde, anotação literal:

```
/health HTTP 200 · status=ok · versao=1.0.0 · websocket=True · token_exigido=32021c53150b
/auth/verificar: sem token HTTP 401 (401 esperado); com o token do APK HTTP 200 (200 esperado).
/api/brain/sondar: 1 de 4 provedores vivos (sonda activa, rede tocada).
```

## 4. Uma correcção pelo caminho

O GitHub voltou a mostrar **3 releases estáveis**. Duas (`g3e3dc88` de 14:26 e
`g5f2cc79` de 19:22) nasceram de runs de **emulador**, não de release, porque
nessas horas o `ligacao.json` ainda apontava ao token revogado e a guarda não
as travou. Marquei-as `prerelease`. Estado: **1 estável** (`g71361a8`), 15
prereleases.

A guarda já funciona (recusa `apk-token-publico` no build), mas o caso real que
escapou foi outro — **URL de servidor de teste a produzir release estável**. É
o que a Issue «Pós-finalização» deve apanhar.

---

## 5. O que preciso de si — dois cliques

1. **Render → Dashboard → `automaton-holding` → Events.** Tem de dizer `Live`.
   Copie-me o **URL do topo** dessa página. (Se o serviço não existir, o
   Blueprint ficou por *Apply* — o mesmo sítio tem o botão.)
2. **GitHub → Settings → Secrets and variables → Actions**, criar:
   - `AUTOMATON_BASE_URL` = o URL do ponto 1
   - `RENDER_DEPLOY_HOOK` = Render → serviço → **Settings → Deploy Hook**

Com esses dois, executo de seguida o ponto 2 (token forte + rejeição do
revogado já provada), o 3 (migração e backup) e o 5 (APK com URL fixa, **uma**
release limpa, `LIGAR_AGORA.md` a dizer «nada a fazer»).

---

**Resumo em uma linha:** o backend está no ar, fechado, com token, e o APK
encontra-o sozinho e fala com ele por WebSocket — provado com run e HTTP. O
endereço **fixo** depende de dois cliques que só você pode dar.

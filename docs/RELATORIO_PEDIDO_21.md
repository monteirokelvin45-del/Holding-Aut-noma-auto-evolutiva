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

O run verde trazia `RELATORIO_BOTOES` com 4 falhas e `RELATORIO_DEEP` com 2.
**Não são do `/ws/live`** — são desvios entre os testes e a UI actual. Fui ao
log encontrar as seis:

| # | Falha literal | Classificação |
|---|---|---|
| 1 | `botão Ciclo: não encontrei «Ciclo» no ecrã` | **Teste.** O botão existe (`LiveOpsScreen.kt:251`) mas só dentro da sub-aba Timeline; o teste procura-o a partir do ecrã inicial. |
| 2 | `toque não chegou ao botão: sem cartão e sem POST /treasury/payouts` | **Por confirmar.** O toque chegou (o teste nº 4 avança), mas não houve pedido HTTP. |
| 3 | `diálogo de endpoint não abriu` | **Teste.** A UI mostra «Procurar servidor agora» (`SettingsScreen.kt:124`); o cartão já está sempre aberto, portanto não há diálogo para abrir. |
| 4 | `aba Tesouro (paypal): não encontrei «Tesouro»` | **Teste.** Herdou o ecrã de Configurações da falha 3 e nunca voltou atrás. |
| 5 | `sem modelo e o ecrã não avisa — o utilizador lê ONLINE` | **Teste.** O texto «ONLINE» que o teste apanha **não é do cartão Motor de IA**: está no cartão «Cérebro (failover)», que o mostra quando `temModelo` **é** verdadeiro. O ecrã não mente; o teste lê a string em qualquer sítio. |
| 6 | `a app não mostra a contagem de agentes` | **Por confirmar.** A API diz `tem_modelo: nao` mas serve **17** agentes. Se são 17, o ecrã deve mostrar 17. |

**Duas são defeito de teste, duas por confirmar, e nenhuma é regressão do
`/ws/live`.** Não as corrigi: mexer nos testes agora misturava «está provado»
com «está em obra», e o pedido é PARE com relatório. Ficam aqui nomeadas, não
varridas para debaixo do tapete.

---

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

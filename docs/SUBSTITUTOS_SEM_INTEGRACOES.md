# Substitutos sem integrações — e o que a pesquisa encontrou

Pesquisa feita em 2026-11-27 com a API do GitHub (estrelas, licenças e
descrições lidas na fonte, não de memória). Complementa
`docs/mina_de_ouro.md`, que cobria os projectos *iguais a nós*; aqui o
objectivo é outro: **as duas integrações que não ligaram** (Google Calendar e
Notion) e **o que as substitui sem OAuth**.

A regra que guiou tudo: se uma integração não liga, não se insiste — procura-se
o que resolve o mesmo problema com menos peças que possam falhar.

---

## 1. O diagnóstico: as duas integrações nunca foram precisas

Antes de procurar alternativas, vale a pena olhar para o que se queria delas:

| O que se queria | Porque parecia precisar de integração | É verdade? |
|---|---|---|
| «ver no telefone o que a holding vai fazer» | Google Calendar | **Não.** Um feed `.ics` é lido nativamente pelo Google Calendar, Apple Calendar e Outlook |
| «um sítio onde o plano vive e não se perde» | Notion | **Não.** O plano já vive no cofre (`state/vault`) e no `docs/`; o Notion era um segundo sítio para o mesmo conteúdo |
| «ser avisado quando algo acontece» | Notion/Calendar | **Não.** Já existe `backend/cloud/notifier.py` com ntfy, webhook, consola e fila offline |

**Conclusão:** as duas integrações eram a solução mais frágil para problemas
que já tinham solução mais simples. Ambas exigem OAuth (logo: ecrã de
consentimento, tokens que expiram, refresh que falha em silêncio), e falhar
assim — em silêncio — é exactamente o que já custou dias neste projecto.

## 2. O que foi feito em vez disso

`backend/cloud/agenda.py` gera a agenda em **iCalendar (RFC 5545)** e
`GET /api/v1/cloud/agenda.ics` serve-a. Quem quiser vê-la no telemóvel
subscreve o URL nas definições do calendário que já usa.

Não há conta de serviço, não há ecrã de consentimento, não há nada que possa
«ficar por ligar». Um formato não expira e não depende da política de um
fornecedor.

Três cuidados que se erram sempre, e que estão testados:

1. **CRLF** em todas as linhas — um `\n` sozinho faz alguns clientes recusarem
   o ficheiro inteiro;
2. **dobragem a 75 octetos** (não caracteres) — um título com acentos cortado a
   meio produz um losango no telefone;
3. **UID estável** — se mudar a cada leitura, o cliente duplica os eventos.

18 testes em `backend/tests/test_agenda_ics.py`, incluindo o de autenticação:
o token vai no URL (`?token=`) porque **clientes de calendário não enviam
cabeçalhos**. É uma excepção consciente e limitada a esta rota, que só serve a
agenda; o caminho normal continua a ser o cabeçalho.

### Limite declarado

O feed é **só de leitura**. Escrever em calendários alheios exige OAuth e não
está feito. Quem quiser criar eventos a partir da holding precisará de outra
coisa — está dito aqui para não ser descoberto por surpresa.

---

## 3. A pesquisa: o que existe e presta

Tudo abaixo foi verificado na API do GitHub nesta data. A coluna «licença» é a
que o repositório declara — e é o primeiro filtro, porque uma dependência com
licença incompatível contamina o produto inteiro.

### 3.1 Calendário e agendamento

| Projecto | ★ | Licença | Serve para | Veredicto |
|---|---|---|---|---|
| `PyCalendar/icalendar` | 1 198 | BSD-2-Clause | Parser/gerador iCalendar em Python, maduro | ⚪ **não precisámos** — 60 linhas nossas resolvem, sem dependência. Fica como referência se um dia houver convites (`VEVENT` com `ATTENDEE`, `VTIMEZONE` a sério) |
| `python-caldav/caldav` | 415 | Apache-2.0 | Cliente CalDAV: escrever em calendários | ⚪ só faria sentido para escrita, que exige credenciais — o problema que evitámos |
| `spatie/icalendar-generator` | 697 | MIT | Gerador iCalendar em PHP | ❌ outra linguagem |

**Decisão:** nenhuma dependência nova. O formato é simples o suficiente para
ser escrito e testado aqui, e uma dependência a menos é uma coisa a menos para
actualizar num repositório onde cada peça extra custa minutos de CI.

### 3.2 Notificações (o substituto do Notion como «avisar»)

| Projecto | ★ | Licença | Serve para | Veredicto |
|---|---|---|---|---|
| `caronc/apprise` | 18 000 | BSD-2-Clause | Um URL para 100+ serviços de notificação | ⚪ **o mais interessante para o futuro**: substituiria o `notifier.py` inteiro por 3 linhas |
| `caronc/apprise-api` | 1 373 | MIT | Apprise exposto por REST | ⚪ só com um servidor a mais para manter |
| `gotify/server` | 16 272 | NOASSERTION | Push self-hosted com app Android própria | ❌ precisa de servidor; e o nosso APK já é o cliente |
| `gotify/android` | 1 541 | MIT | App Android do Gotify | ❌ duplicaria o nosso APK |

**Decisão:** o `notifier.py` já cobre o que interessa (ntfy, webhook, fila
offline). O `apprise` fica registado como **troca futura** caso se queira
suportar Telegram/Signal/e-mail sem escrever um canal por serviço — mas
introduzi-lo agora seria trocar código que funciona e está testado por código
que funciona e não está testado *aqui*.

### 3.3 Monitorização e estado (o que o Notion fazia de facto)

| Projecto | ★ | Licença | Serve para | Veredicto |
|---|---|---|---|---|
| `louislam/uptime-kuma` | 95 352 | MIT | Monitorização self-hosted com 14+ canais de alerta | ⚪ excelente, mas é **mais um serviço** para manter acordado |
| `lucasheld/uptime-kuma-api` | 398 | MIT | Cliente Python para o Uptime Kuma | ⚪ só com o anterior |
| `outline/outline` | 41 506 | NOASSERTION | Base de conhecimento para equipas | ❌ NOASSERTION = licença por esclarecer; e é mais um serviço |
| `AppFlowy-IO/AppFlowy` | 80 140 | **AGPL-3.0** | Notion open-source, local-first | ❌ AGPL num produto servido por rede é uma obrigação séria |

**Decisão:** nada. O `cloud_routes.py` já tem `/monitor` (uptime, latência,
incidentes) e o `docs/` já é a base de conhecimento. O Notion era um segundo
sítio para informação que já cá estava.

### 3.4 Testes de uma app Android que não se pode compilar localmente

| Projecto | ★ | Licença | Serve para | Veredicto |
|---|---|---|---|---|
| `mobile-dev-inc/Maestro` | 16 655 | Apache-2.0 | E2E móvel por YAML, corre no emulador do CI | ✅ **o único que resolve uma dor real nossa** |

**Porquê este interessa.** A Fase 3 tem um critério que não conseguimos provar:
«`/health` a responder no arranque ⇒ o ecrã de conexão nunca aparece». Não há
testes de UI do arranque, e o Gradle não corre neste ambiente. O Maestro corre
no emulador que o `02_build_android_apk.yml` **já levanta** e descreve um teste
de arranque em YAML:

```yaml
- launchApp
- assertNotVisible: "Ligar ao backend"
- assertVisible: "Ao Vivo"
```

Isso fecharia o critério 3 com prova em vez de leitura de código.

**Não foi adoptado neste PR** por uma razão de disciplina: introduzir um
runner de UI novo num PR que já muda o arranque torna impossível saber o que
falhou se o build ficar vermelho. Fica como o passo seguinte, com o caminho
já identificado.

### 3.5 Referências que já usamos e continuam certas

| Projecto | ★ | Licença | Onde já está |
|---|---|---|---|
| `dani-garcia/vaultwarden` | 72 297 | AGPL-3.0 | inspiração do cofre — **não é dependência**, é ideia |

---

## 4. O que a pesquisa ensinou

1. **A maior parte das «integrações» resolve-se com um formato.** `.ics` para
   calendário, Markdown para conhecimento, JSON para estado. Um formato não
   pede permissões.
2. **AGPL é uma armadilha real.** `AppFlowy` (80k estrelas) e `vaultwarden`
   (72k) são AGPL: usá-los num produto servido por rede obrigaria a publicar o
   produto. Não se copiou código de nenhum.
3. **NOASSERTION não é uma licença.** `outline` e o `gotify/server` aparecem
   como NOASSERTION — o GitHub não conseguiu identificar a licença. Isso é
   «todos os direitos reservados» até prova em contrário.
4. **O que nos falta não é software, é prova.** Todos os candidatos acima
   acrescentam peças; só o Maestro acrescenta *verificação*. É o próximo.

## 5. Dívida que esta pesquisa deixa registada

| # | Dívida | Custo de não resolver |
|---|---|---|
| 1 | Sem teste de UI do arranque (critério 3 da Fase 3) | Um refactor pode trazer o ecrã de ligação de volta sem ninguém notar |
| 2 | Feed `.ics` é só de leitura | Não se criam eventos a partir da holding |
| 3 | `apprise` não adoptado | Suportar um canal novo exige escrever um canal novo |
| 4 | `/monitor` e Uptime Kuma não estão ligados | Não há página de estado pública com histórico |

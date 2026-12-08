# Instalar a holding no telefone

## O link (não muda)

**https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/releases/latest/download/automaton-holding.apk**

Este endereço é sempre a **versão mais recente**. Pode ficar nos favoritos ou no
telefone: quando houver uma versão nova, é este mesmo link que a dá. O nome do
ficheiro é fixo de propósito (`automaton-holding.apk`) — se mudasse a cada
versão, o link guardado deixava de servir.

Para uma versão **exacta** (e não a última), o padrão é:

```
https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/releases/download/<tag>/automaton-holding.apk
```

Nota: a tag usa o **commit** (ex.: `v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6-2-g40e5388-4-ge8786e0-2-g9d0d148`), não um número
`1.2.3`. Porquê, está mais abaixo. O link de `latest` acima não precisa de saber
isto — é o que deve usar.

## Instalar

1. Abrir o link no telefone e descarregar.
2. Abrir o ficheiro descarregado (pasta «Downloads»).
3. O Android avisa que «este tipo de ficheiro pode ser perigoso» e que a
   aplicação «não vem da Play Store». É esperado: é uma app assinada com uma
   chave de debug, não publicada na loja. Permitir a instalação.
4. Fica com **duas** entradas no telefone: `Holding` (a app normal) e
   `Holding (debug)`. São pacotes diferentes (`com.automaton.holding` e
   `com.automaton.holding.debug`) e instalam-se ao lado um do outro.

Já tem uma instalada? Instale por cima. A chave é sempre a mesma, por isso o
Android aceita a actualização sem desinstalar.

## Esta versão liga-se sozinha — e continua a ligar-se quando o endereço muda

O APK traz o endereço dentro dele. Abre, liga-se, e mostra os dados.

**E se o endereço mudar** (acontece quando o servidor muda de casa): a app
detecta em ~60 segundos que a ligação caiu, procura o endereço actual sozinha e
volta a ligar-se. Não é preciso carregar em nada, nem reinstalar.

**O que já não acontece:**
- o ecrã «Ligar ao backend» não fica aberto depois de a app estar ligada — era
  um defeito: a app descobria o endereço, gravava-o, e o diálogo continuava a
  pedir (visto no telemóvel em 2026-12-08);
- o APK não é mais compilado antes de o servidor ter publicado o endereço. Foi
  exactamente isso que produziu o APK que dizia «não encontro
  letters-husband-olympus-intimate…»: o build começou às 03:59:29 e o
  endereço só foi publicado às 03:59:49. O build passou a esperar.

### Se mesmo assim aparecer o ecrã

Carregue em **Descobrir**. Ele lê o endereço actual de
`estado-servidor/ligacao.json`. Se nem isso resultar, o servidor está mesmo em
baixo e o passo seguinte é arrancar outro (workflow «04 · Manter o servidor no
ar»).

## Esta versão já traz o servidor — não precisa escrever nada

O APK é compilado **com o endereço e o token do servidor** dentro dele. Abre e
liga-se sozinho. Não aparece o ecrã «Ligar ao backend» a pedir um URL.

Confirmado no ficheiro entregue, não em logs:

```
URL no APK:    https://footage-explosion-pork-campaign.trycloudflare.com
Token no APK:  apk-token-publico
```

E o servidor respondeu, na sonda do CI:

```
/health          -> 200  {"status":"ok","service":"automaton-holding-api"}
/system/status   -> 200
/treasury        -> 200
/approvals       -> 200
/agents          -> 200  (17 agentes)
/governance      -> 200
```

### O que ainda tem prazo

O servidor corre num runner do GitHub com um túnel Cloudflare. O endereço
publicado vive enquanto esse run viver (algumas horas). Quando mudar, **a app
descobre o novo sozinha** no arranque — é para isso que serve o botão
«Descobrir», e agora ele corre antes de a app perguntar nada.

Se em algum momento a app mostrar «sem servidor configurado», carregue na seta
de «Descobrir» no ecrã de ligação: ela lê o endereço actual de
`estado-servidor/ligacao.json`. Não é preciso reinstalar o APK.

### Porque não há um domínio fixo

Não existe alojamento gratuito permanente e sem intervenção — está verificado
em `docs/servidor_dedicado.md`, com as opções e o que cada uma custa. O que dá
para fazer sem pagar é o que está feito: o servidor publica onde está, e a app
lê. O que não dá é prometer um endereço que não depende de ninguém.

## O que mudou nesta versão (a que fechava sozinha)

A versão anterior **abria e fechava-se sozinha** ao fim de ~1 segundo. Se ainda
a tiver no telefone, desinstale-a ou instale esta por cima — esta já não fecha.

Causa, encontrada no logcat do emulador e não por adivinhação: o APK era
compilado sem endereço de servidor, o `OkHttp` recusava o pedido vazio
(`Expected URL scheme 'http' or 'https'`), a excepção não era apanhada e matava
o processo.

O que ficou corrigido:

- o pedido sem endereço dá erro no ecrã em vez de matar a app;
- qualquer falha inesperada numa corrotina passa a mostrar mensagem em vez de
  fechar a app (rede de segurança nos dois ViewModels);
- sem servidor, o ecrã «Ligar ao backend» abre logo, e agora tem sempre
  «Agora não» para sair (antes ficava preso — o «Fechar» só aparecia depois de
  ligar com sucesso);
- o teste do CI passou a verificar que a app **continua viva** 8, 15 e 20 s
  depois de abrir, com o mesmo processo. Foi por isso que este defeito passou
  antes: o teste olhava uma vez, aos 12 s, e via-a viva.

Prova: o emulador correu esta versão com o backend a responder e deu **0
falhas** — app viva, 5 abas a abrir, WebSocket ligado, 27 pedidos ao backend.
O ecrã mostra o stepper das 6 fases e o estado «em directo».

## Saber que versão está instalada

O cabeçalho da app mostra, por baixo da fase, uma linha assim:

```
v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6-2-g40e5388-4-ge8786e0-2-g9d0d148 debug
```

- `139a909` — a última tag com nome
- `-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6` — a cadeia de tags/releases desde então
  (cada release é uma tag, por isso o `describe` vai encadeando)
- `debug` — build de debug

A cadeia comprida é feia mas não mente: diz exactamente de onde vem o build.
Tradução prática: o que interessa é o **último** pedaço (`ge7cdfb6` = commit).

O `versionCode` interno (o número que o Android usa para saber o que é mais
recente) é a **contagem de commits** do repositório. Para esta entrega: **323**.

## Versão no ficheiro, e porquê

Já foi dito que era melhor pôr a versão no nome do ficheiro (`1.0`, `1.1.0`).
A intenção é certa, o sítio não: um nome que muda a cada build parte o link —
quem guardou `automaton-holding.apk` teria de descobrir o nome novo sempre que
sai uma versão, e o documento que devia dizer qual é o ficheiro bom passaria a
estar desactualizado no dia seguinte. Aconteceu exactamente isso com este
documento na primeira entrega.

A versão está em três sítios, nenhum deles o nome do ficheiro:

| onde | o quê | serve para |
|---|---|---|
| `versionName` | `git describe` (ex.: `v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6-2-g40e5388-4-ge8786e0-2-g9d0d148`) | ver no ecrã que build está instalada |
| `versionCode` | `git rev-list --count HEAD` = 323 | o Android distinguir o mais recente |
| tag da release | a mesma do `versionName` | escolher uma versão exacta pelo link |

Os dois primeiros são derivados do git no build, sem ninguém os escrever à mão:
cada commit novo muda os dois, e o commit antigo mantém os seus para sempre.

## Se a actualização não quiser instalar

Uma versão que se instalou por cima nunca perde os dados. Se o Android recusar,
é quase sempre porque a versão instalada é **mais recente ou igual** à que está
a instalar — o link `latest` já traz a última, portanto isto só acontece se
estiver a usar um link de versão exacta antigo.

## Se o ecrã mostrar «token do APK inválido»

Esta era a avaria de 2026-12-08 e está fechada na raiz. O que estava mal:

A app guardava o endereço **e** o token. Quando descobria um servidor novo,
substituía o endereço e **mantinha o token antigo** — de um arranque anterior.
O `/health` não devolve tokens (e não deve), por isso a app nunca tinha como
saber que o par estava desencontrado. Resultado: Wi-Fi verde, timeline a rolar,
e `401` em tudo o que escreve. O utilizador via «token do APK inválido» ao
carregar em «Ciclo», e nada no sistema dizia que algo estava mal.

O que passou a existir:

- o `/health` publica `token_exigido` — a **impressão** (sha256 truncado) do
  token que o servidor exige, nunca o token;
- o `ligacao.json` publica `token_impressao` do token que distribui;
- a app **compara as duas** e, antes de se dar por ligada, prova o token contra
  `GET /auth/verificar` — uma rota que não faz nada além de confirmar a
  credencial;
- um `401` em qualquer chamada dispara nova procura de endereço+token (duas
  seguidas, no máximo uma vez por minuto). Antes um `401` não contava como
  falha de rede e a app ficava ligada e muda para sempre.

Se ainda assim acontecer: instale esta versão. Se continuar, é o servidor que
está a exigir outro token — nesse caso a app diz qual é a impressão que ele
pede, e essa mensagem é suficiente para diagnosticar sem adivinhar.

## Ficha técnica desta entrega

```
ficheiro      automaton-holding.apk
bytes         21 198 440
sha256        e5959f8a949a8d77c3b4b5c23db9edf67b06eb6c06d694a32974c07642ccbe7b
release       v190560d-8-g32a522f-3-g8d751b9  (publicada 2026-12-08 10:45:35Z)
pacote        com.automaton.holding.debug
versionCode   323   (= commits no main no momento do build)
minSdk 26 · targetSdk 35
```

Confirmado **dentro do ficheiro** que verifiquei, não em logs:

```
URL no APK            https://footage-explosion-pork-campaign.trycloudflare.com
token no APK          apk-token-publico
rotas novas no DEX    auth/verificar · token_exigido
```

E o token provado contra o servidor real, sem efeitos
(`estado-servidor/token.json`, run `48042421811`):

```
/health              -> 200
kill switch          -> false
token_exigido        -> f9dc3f3b29f8
temos                -> f9dc3f3b29f8   (coincidem)
/auth/verificar      -> 200  {"ok":true,"autenticado":true}
```

## O botão «Ciclo» — provado, não suposto

A avaria que o utilizador viu era carregar em «Ciclo» e receber «token
inválido». A prova de que está resolvido não é a app abrir: é **o mesmo pedido
que o botão faz** correr bem pelo URL público.

Feito pelo caminho exacto do APK (mesmo URL, mesmo header), com
`produce: false` para analisar sem produzir:

```
POST /cycle/run   -> 200
cycle_id          cyc_20261208T120153
status            completed
```

Ficou registado em `estado-servidor/ciclo.json`, run `48055460873`, contra o
servidor `footage-explosion-pork-campaign` — o mesmo que está dentro deste APK.

E a sonda horária, que prova a credencial **sem efeitos** (porque a primeira
versão desta prova correu ciclos e accionou o kill switch), diz:

```
/health          -> 200
kill switch      -> false
token_exigido    -> f9dc3f3b29f8
/auth/verificar  -> 200   {"ok":true,"autenticado":true}
```

## O endereço muda — o link não

O servidor vive num runner do GitHub com um túnel Cloudflare, por isso o
endereço muda de vez em quando (o do APK é só o **ponto de partida**). A app
encontra o actual sozinha: lê `estado-servidor/ligacao.json`, compara tokens
por impressão e liga-se. O link de instalação não muda nunca.

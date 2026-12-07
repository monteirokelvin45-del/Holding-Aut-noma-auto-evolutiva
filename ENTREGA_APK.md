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

Nota: a tag usa o **commit** (ex.: `v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6`), não um número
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
v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6 debug
```

- `139a909` — a última tag com nome
- `-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6` — a cadeia de tags/releases desde então
  (cada release é uma tag, por isso o `describe` vai encadeando)
- `debug` — build de debug

A cadeia comprida é feia mas não mente: diz exactamente de onde vem o build.
Tradução prática: o que interessa é o **último** pedaço (`ge7cdfb6` = commit).

O `versionCode` interno (o número que o Android usa para saber o que é mais
recente) é a **contagem de commits** do repositório. Para o build publicado no
run `47905766551`: **320**.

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
| `versionName` | `git describe` (ex.: `v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6`) | ver no ecrã que build está instalada |
| `versionCode` | `git rev-list --count HEAD` = 320 | o Android distinguir o mais recente |
| tag da release | a mesma do `versionName` | escolher uma versão exacta pelo link |

Os dois primeiros são derivados do git no build, sem ninguém os escrever à mão:
cada commit novo muda os dois, e o commit antigo mantém os seus para sempre.

## Se a actualização não quiser instalar

Uma versão que se instalou por cima nunca perde os dados. Se o Android recusar,
é quase sempre porque a versão instalada é **mais recente ou igual** à que está
a instalar — o link `latest` já traz a última, portanto isto só acontece se
estiver a usar um link de versão exacta antigo.

## Ficha técnica (verificada, não copiada de um log)

```
ficheiro      automaton-holding.apk
bytes         21 198 448
sha256        887a9b991434be302ff9221159b57ef574ed35b292ee34d32a143f44da0b0869
              (= SHA256SUMS publicado na release e no ramo apk-artifact)
pacote        com.automaton.holding.debug
versionName   v139a909-2-g0342f6c-2-gbf5be0c-5-ge7cdfb6
versionCode   320   (= commits no main no momento do build)
minSdk 26 · targetSdk 35
```

O APK vem de um run do GitHub Actions que passou `Build debug`, `Correr testes
unitários`, `Verificar o APK gerado` e `Publicar release`. O
`SHA256SUMS.txt` está na própria release, para quem quiser conferir o ficheiro
que recebeu:

```
sha256sum automaton-holding.apk
```

## O que este APK ainda não faz

A app compila, instala e mostra o estado real da holding, mas este build **não
tem backend configurado**. Verificado, não suposto: o ramo `estado-servidor`
(onde o workflow procura o endereço público) não existe, não há
`AUTOMATON_BASE_URL` nos segredos, e o `.dex` do APK publicado não contém
nenhum URL de backend — só as referências das bibliotecas (Google, JetBrains).

Consequência: os ecrãs que dependem de rede mostram estado de erro, não dados.
As tabelas de referência (taxas cambiais, portarias, regras de tokenização)
funcionam offline. Isto resolve-se publicando o servidor, não com um número de
versão bonito.

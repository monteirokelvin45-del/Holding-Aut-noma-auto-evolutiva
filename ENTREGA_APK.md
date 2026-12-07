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

Nota: a tag usa o **commit** (ex.: `v139a909-2-g0342f6c`), não um número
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

## Saber que versão está instalada

O cabeçalho da app mostra, por baixo da fase, uma linha assim:

```
v139a909-2-g0342f6c debug
```

- `139a909` — a última release / tag
- `-2-g0342f6c` — 2 commits depois dessa tag, no commit `0342f6c`
- `debug` — build de debug

O `versionCode` interno (o número que o Android usa para saber o que é mais
recente) é a **contagem de commits** do repositório. Para o build publicado no
run `47875728398`: **313**.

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
| `versionName` | `git describe` (ex.: `v139a909-2-g0342f6c`) | ver no ecrã que build está instalada |
| `versionCode` | `git rev-list --count HEAD` = 313 | o Android distinguir o mais recente |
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
bytes         21 182 044
sha256        302a3dfdea05ab42e2d186a33bdce15324808a1411ca432351f82aadfe544318
              (= SHA256SUMS publicado na release e no ramo apk-artifact)
pacote        com.automaton.holding.debug
versionName   v139a909-2-g0342f6c
versionCode   313   (= commits no main no momento do build)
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

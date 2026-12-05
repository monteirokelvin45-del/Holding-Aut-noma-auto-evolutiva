# A chave de assinatura do APK de debug

## Porque existe este documento

O APK não instalava por cima do anterior. O Android recusava com «Assinatura
inconsistente entre o pacote e a aplicativo instalado». Motivo: cada build
gerava uma chave nova, portanto cada APK era, para o Android, uma aplicação
diferente a tentar ocupar o lugar de outra.

A chave de **debug** não é secreta. É pública por desenho: a password é
`android`, o alias é `androiddebugkey`, e todos os APK de debug do mundo a
partilham. O que ela tem de ser é **sempre a mesma**. Uma chave de debug que
muda a cada build é um APK que nunca actualiza.

## Onde está

No ramo `apk-artifact`, ao lado do APK, com o nome `debug.keystore` (2 666
bytes). É gravada no mesmo `git push` que publica o APK — o único push deste
workflow que funciona em todas as corridas, provado durante semanas.

O ramo é reescrito a cada build (force-push), mas o `debug.keystore` que lá
está é copiado do build anterior e volta a ser depositado igual. É essa
continuidade que faz a chave ser estável.

## Impressão digital

```
SHA-256: 4dc0617f7b1f3a8122786749948423569a18b73cbea3ac7b9c89557938e7a6e
```

Confirmada em dois builds consecutivos (runs 46721222236 e 46721461149) com
APK de conteúdo diferente — que é exactamente o que se quer: o código muda,
a identidade não.

## As cinco coisas que tentei e não funcionaram

Guardadas aqui para não se repetirem.

1. **`actions/cache@v4` para o `debug.keystore`.** Não restaura de forma
   fiável. Medido em quatro builds consecutivos: quatro impressões
   diferentes (`6f87ce6b`, `15a996e9`, `f4a27e5d`, `4dc0617f`). Depois,
   mais tarde, passou a restaurar — mas com uma chave **fixa**, invisível,
   que impedia perceber de onde vinha a chave. Removida.

2. **API do GitHub (`contents` + `git/refs`) para gravar a chave.** Três
   variantes, todas falharam em silêncio. O `curl` do PUT não tinha `-o`,
   portanto o corpo da resposta ia para o stdout e a variável ficava vazia.
   O erro ficou escondido durante três commits.

3. **`git push` para um ramo novo (`chave-debug`).** O ramo nunca chegou a
   ser criado. O diagnóstico também não, porque o diagnóstico era publicado
   pelo mesmo push que estava a falhar.

4. **`exit 1` / `set -e` dentro do passo da chave.** Deixava o build
   vermelho e o APK por compilar por um problema acessório. A assinatura é o
   objectivo; publicar a chave é um meio.

5. **`cat /tmp/diag_chave.txt 2>/dev/null`** — `2>/dev/null` esconde a
   mensagem de erro mas **não** o código de saída. O Actions corre os blocos
   com `bash -e`, portanto o passo morreu, e ao morrer saltou o passo
   seguinte, que era justamente quem depositava a chave. Foi esta a causa
   final, e estava dois passos antes do sítio onde eu a procurava.

## As duas lições que valem para lá deste ficheiro

**Uma fonte só.** Havia duas fontes de chave (cache e ramo). Enquanto
houvesse duas, o diagnóstico mentia: o passo dizia «origem: nova» e a
impressão não mudava, porque a chave já lá estava quando o passo começava.
Agora a origem é reportada como `pre-existente`, `ramo` ou `nova`.

**Comparar no mesmo formato.** O `keytool` imprime `4D:C0:61:7F` (maiúsculas,
dois pontos) e o `apksigner` imprime `4dc0617f` (minúsculas, sem nada).
Comparei-os directamente e o build falhou com as duas pontas a dizerem a
mesma chave. Normalizado com `tr -d ':'` e `tr 'A-F' 'a-f'`.

## Verificação automática

`scripts/verificar_workflows.py` passa os blocos `run:` dos workflows por
`bash -n` e detecta `2>/dev/null` sem `|| true`. Corre no CI antes do Gradle.
Cada uma destas duas verificações corresponde a um run queimado.

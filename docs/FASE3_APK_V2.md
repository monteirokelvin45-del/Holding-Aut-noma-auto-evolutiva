# Fase 3 — APK v2 (posto de comando)

O que mudou no APK, porque mudou, e o que **ainda não** está provado.
Este documento acompanha o `docs/BLUEPRINT_V2.md` §3; não é um plano
alternativo, é o registo do que foi feito contra ele.

> **Regra desta fase:** nada aqui é dado como bom por compilar. O que não foi
> medido num telemóvel ou num run do Actions diz-se que não foi medido.

## 1. O ecrã «Ligar ao backend» deixou de existir no arranque

**Antes.** Numa instalação nova, ou quando a descoberta falhava, abria um
diálogo a pedir um endereço. Pior: o ícone de ligação na barra do topo
reabria-o a qualquer toque. Ou seja, o ecrã não tinha desaparecido — tinha
passado a aparecer no pior momento possível (sem rede, servidor em baixo).

**Agora.**

| Caminho | Comportamento |
|---|---|
| App arranca | sonda `/health`; se falhar, procura sozinha. Não pergunta nada. |
| Descoberta falha | nada abre; o aviso é o ícone vermelho e a explicação no snackbar |
| Toque no ícone de ligação | abre **Configurações**, não o diálogo |
| Mudar endereço à mão | Configurações → **Avançado** → «Escrever endereço e token» |

O campo manual continua a existir. Só deixou de ser o primeiro contacto e
deixou de ser obrigatório para arrancar. A regra que fica: **a app nunca pede
um endereço para arrancar; o endereço vem do build, da publicação do servidor
ou do histórico de endereços que já funcionaram.**

Implementação: `ui/SettingsScreen.kt` (novo), `MainActivity.kt`
(`mostrarConfiguracoes`; `mostrarLigacao` só se liga a partir de «Avançado»).

## 2. Histórico das últimas 3 URLs

**Antes.** Havia **uma** posição para o «último bom». Se o servidor publicasse
um endereço morto — ou se a app lesse `ligacao.json` a meio de uma reescrita,
que já aconteceu e produziu o alarme falso das 11:53 —, o único endereço que
servia era substituído por um que não serve, e não havia para onde voltar.

**Agora.** `data/HistoricoDeEnderecos.kt` guarda 3 endereços, do mais recente
para o mais antigo, e `EndpointDiscovery.candidatos(...)` tenta-os depois do
endereço actual e do endereço do build. Só entra no histórico um endereço que
passou a **prova de escrita** (`tokenAceitoParaEscrita`), não basta responder a
`/health`: um endereço que só serve para ler desalojaria um que serve para
trabalhar.

A aritmética (o que se guarda, o que se esquece, sem duplicados, com máximo)
está em `data/HistoricoDeEnderecosRegras.kt`, **sem Android**, para ser testada
na JVM: `test/.../HistoricoDeEnderecosTest.kt`.

> **Divergência declarada.** O blueprint diz «DataStore». O projecto não tem a
> dependência `androidx.datastore` e já usa `SharedPreferences` em
> `EndpointSettings`; a lista é escrita só pelo fio da descoberta, não há
> escrita concorrente. Introduzir DataStore significaria uma dependência nova
> por uma garantia que aqui não é necessária. Fica registado como desvio
> consciente, não como esquecimento — se um dia houver escrita concorrente
> (vários processos, widget a escrever), a migração é o passo seguinte.

## 3. `/health` no arranque

`HoldingViewModel.init` passou a perguntar `/health` **antes** de pedir dados,
com tecto de 8 s:

- responde ⇒ `ligado = true` e segue o refrescamento normal;
- não responde ⇒ `ligado = false` e a descoberta arranca **imediatamente**,
  em vez de esperar pelo ciclo de polling (60 s);
- qualquer excepção é capturada: uma falha a perguntar não pode impedir a app
  de tentar.

**Não está provado** que o ecrã de conexão «nunca aparece» em todos os
caminhos: `ConnectionDialog` continua a ser desenhado quando `mostrarLigacao`
é verdadeiro, e só o botão de «Avançado» o põe a verdadeiro. Um teste de UI
(Compose) sobre o arranque seria a prova; não existe neste repositório.

## 4. Design system

| Item | Estado |
|---|---|
| accent único `#22d3ee` | já existia (`HoldingsColors.Accent`), com teste de contraste WCAG |
| verde/amarelo/vermelho só para estado | já existia (`Success`/`Warning`/`Danger`) |
| kickers 10sp uppercase | **novo** — `ui/components/Kicker.kt` + `KickerRegraTest` |
| pipeline de 6 fases no Ao Vivo | **novo** — `PhaseStepper` por cima das duas vistas do Ao Vivo |
| métricas em grid valor > label | já existia (`MetricChip` em `LiveOpsScreen`) |

O kicker era a única regra repetida à mão em cinco ecrãs, com três tamanhos
(9, 10, 11 sp) e maiusculização inconsistente. Passou a ser um componente e
uma regra testada (`KickerRegra.texto`).

## 5. Build

**Não se compila localmente** (Gradle/Maven bloqueados neste ambiente), como o
blueprint manda. A prova é o run verde de `02_build_android_apk.yml` e o
artefacto publicado. Antes de abrir o PR correm-se os verificadores locais:

```
python3 scripts/verificar_workflows.py      # 97 blocos, 0 problemas
python3 scripts/verificar_imports_kotlin.py # 31 ficheiros, 0 problemas
```

## O que continua em dívida

1. **Prova em telemóvel.** Nenhuma destas mudanças foi vista a correr num
   aparelho nesta fase; a evidência é estática (código + verificadores) até o
   run do Actions produzir APK e alguém o instalar.
2. **`ConnectionDialog` não foi removido**, só escondido. Enquanto existir,
   pode ser reaberto por engano num refactor futuro. Removê-lo exige que a
   ligação manual passe a viver inteiramente dentro de `SettingsScreen` — é o
   passo seguinte natural.
3. **Testes de UI do arranque** (critério 3) não existem.
4. **DataStore** não foi adoptado (ver §2).

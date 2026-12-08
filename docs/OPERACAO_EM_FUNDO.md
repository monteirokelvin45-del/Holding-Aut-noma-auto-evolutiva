# Operação em segundo plano

Como a app se mantém ligada depois de fechar o ecrã, e o que fazer quando o
fabricante do telefone decide que sabe melhor.

Este documento existe porque a promessa «já vem ligada e nunca mais morre» é
fácil de escrever e difícil de cumprir. Um telefone Xiaomi, Samsung ou Oppo
mata serviços em segundo plano com uma agressividade que não está documentada
em lado nenhum de forma oficial. Sem instruções, o Presidente conclui que a
app está avariada — e tem razão, do ponto de vista dele.

---

## As três vias, por ordem de rapidez

| Via | Latência | Precisa de | Estado |
|---|---|---|---|
| **Push (FCM)** | instantâneo | Firebase configurado | por configurar |
| **WorkManager** | até 15 min | nada | **activo** |
| **Serviço em primeiro plano** | — | consentimento | activo |

Nenhuma é um ciclo de polling. Não há um `while (true)`, não há um alarme
exacto, não há pedidos a cada 30 segundos. Foi uma decisão, não uma omissão:
o Android corta a bateria a apps que fazem isso, e o corte é definitivo.

### Push (instantâneo) — quando estiver configurado

O código está escrito e desligado, porque o FCM exige um
`google-services.json` gerado para `com.automaton.holding` numa conta Google
que ninguém autorizou ainda. Um JSON inventado parte o build; um serviço FCM
sem configuração não recebe nada e a app mentiria.

Para ligar (sem tocar em código Kotlin):

1. [Firebase Console](https://console.firebase.google.com) → criar projecto.
2. Adicionar app Android com o package `com.automaton.holding`.
3. Descarregar `google-services.json` para `android_apk/app/`.
4. Acrescentar ao `android_apk/build.gradle.kts` (plugins do projecto):
   ```kotlin
   id("com.google.gms.google-services") version "4.4.2" apply false
   ```
   e ao `android_apk/app/build.gradle.kts`: `id("com.google.gms.google-services")`.
5. Compilar com `-PFCM_ACTIVO=true`.

Enquanto isto não acontecer, a app diz no painel
*«Push por configurar. As decisões chegam pela sincronização de 15 min.»* —
não finge.

### WorkManager (rede de segurança) — activo

`TrabalhoDeSincronizacao` corre a cada 15 minutos (o mínimo que o sistema
aceita) com o constraint `NetworkType.CONNECTED`. Encontra os pendentes,
publica as notificações que faltam e **retira** as que já foram decididas.

Respeita o Doze: durante o repouso profundo o sistema adia o trabalho, e é o
comportamento desejado. O push é a via que atravessa o Doze; esta é a rede
que apanha o que ele deixar cair.

### Serviço em primeiro plano — activo

`ServicoDaHolding` mantém o processo em primeiro plano com uma notificação
discreta no canal **Actividade em fundo** (importância mínima, silenciosa,
não deslizável). Tipo `dataSync`, obrigatório desde o Android 14.

**Pergunta antes de arrancar, no primeiro arranque.** Quem recusa não volta a
ser incomodado — e um reinício do telefone não conta como consentimento.

---

## O limite de 6 horas do Android 15 — e porque não é uma falha

A partir do Android 15, um serviço em primeiro plano do tipo `dataSync` não
pode correr **mais de 6 horas em cada 24**. O sistema chama `onTimeout` e mata
o serviço a seguir, quer ele colabore ou não.

O serviço deste projecto **para quando o sistema manda** (`onTimeout`). Não
tenta contornar: contornar o limite é o que faz o Android classificar a app
como abusiva e cortar tudo, incluindo o WorkManager.

O que isto significa na prática:

| Camada | Cobre |
|---|---|
| Push (quando configurado) | as 24 h, sem limite de serviço |
| **WorkManager (15 min)** | **as 24 h — não tem este limite** |
| Serviço em primeiro plano | até 6 h por janela de 24 |

É por isto que o WorkManager não é apenas o plano B do push: é a única camada
que não tem prazo. O serviço em primeiro plano existe para o processo não
estar congelado entre janelas — não para ser eterno.

## Os dois canais de notificação

| Canal | Importância | Para quê |
|---|---|---|
| **Decisões pendentes** | alta (som, heads-up) | pedidos que param a holding |
| **Actividade em fundo** | mínima (silenciosa) | «estou ligada», nada mais |

São dois de propósito: se tudo caísse no mesmo canal, o Presidente silenciava-o
por causa do ruído e deixava de ver as decisões que contam.

Mudar em: **Definições do Android → Apps → Automaton Holding → Notificações**.

---

## Biometria: porque a notificação não decide sozinha

Os botões **Aprovar** e **Rejeitar** na notificação **não decidem**. Abrem a
app no cartão certo, com o diálogo já aberto, e a decisão é enviada só depois
da impressão digital.

Não é preguiça: o `BiometricPrompt` do Android exige uma activity em primeiro
plano, e um botão de notificação não a tem. Um botão que decidisse
directamente contornava a biometria — e a biometria é o que impede alguém que
encontre o telefone desbloqueado de publicar em nome do Presidente.

Custo: um toque a mais. É o preço certo.

---

## Quando o telefone mata o serviço

O Android standard, com bateria normal, não mata um serviço em primeiro plano
com notificação persistente. **Os fabricantes, sim.** Cada um tem o seu
gestor de bateria, com nomes diferentes, e nenhum respeita as regras do
Android standard.

### Xiaomi / Redmi / POCO (MIUI / HyperOS)

1. **Definições → Aplicações → Gerir aplicações → Automaton Holding**
2. **Economia de bateria → Sem restrições** (o passo que importa)
3. **Arranque automático → Ligado**
4. **Outras permissões → Mostrar em ecrã bloqueado → Ligado**
5. Recentes → arrastar o cartão da app para baixo para o **fixar** (cadeado)

### Samsung (One UI)

1. **Definições → Bateria → Utilização da bateria → Limites de utilização em
   segundo plano** → remover a app da lista de «apps em suspensão»
2. **Definições → Aplicações → Automaton Holding → Bateria → Sem restrições**
3. **Definições → Aplicações → ⋮ → Acesso especial → Optimizar utilização da
   bateria** → a app deve estar em **“Não optimizada”**

### Oppo / Realme / OnePlus (ColorOS / OxygenOS)

1. **Definições → Bateria → Optimização de bateria** → Automaton Holding →
   **Não optimizar**
2. **Definições → Bateria → Utilização em segundo plano** → **Permitir**
3. **Definições → Aplicações → Automaton Holding → Arranque automático** →
   ligado

### Huawei (EMUI)

1. **Definições → Bateria → Iniciar aplicações** → Automaton Holding →
   gerir manualmente: **Auto-arranque**, **Arranque secundário** e
   **Execução em segundo plano** todos ligados

### Android «puro» (Pixel, Motorola, Nothing)

Normalmente não é preciso nada. Se o serviço desaparecer, verificar
**Definições → Aplicações → Automaton Holding → Bateria → Sem restrições**.

### Como saber se o problema é este

O sintoma é sempre o mesmo: a notificação «Automaton Holding activa»
desaparece do painel de notificações, e as decisões só chegam quando a app é
aberta. Se isso acontecer, é o fabricante. Contacte o suporte do telemóvel,
não o da app: do lado da app não há mais nada a fazer — já está tudo pedido
ao sistema.

---

## O que foi deliberadamente NÃO feito

- **Polling contínuo.** Gasta bateria, e o Android corta a app.
- **`AlarmManager.setExactAndAllowWhileIdle` a cada minuto.** Atravessa o
  Doze, e é a via mais rápida para o sistema nos banir.
- **`REQUEST_IGNORE_BATTERY_OPTIMIZATIONS` sem explicar.** Pede-se ao
  utilizador que desactive a optimização, e um pedido desses sem contexto é
  recusado — com razão.
- **Acordar o telefone para verificar.** O push acorda; a verificação espera.

---

## Ficheiros

| Ficheiro | Papel |
|---|---|
| `fundo/Canais.kt` | os dois canais de notificação |
| `fundo/ServicoDaHolding.kt` | serviço em primeiro plano + consentimento |
| `fundo/TrabalhoDeSincronizacao.kt` | WorkManager de 15 min |
| `fundo/NotificadorDeDecisoes.kt` | notificações com Aprovar / Rejeitar / Abrir |
| `fundo/ArranqueNoBoot.kt` | voltar a ligar depois de reiniciar |
| `fundo/Fcm.kt` | detecção do push e registo do token |
| `src/fcm/…/ServicoDeMensagens.kt` | recepção do push (só com `FCM_ACTIVO=true`) |

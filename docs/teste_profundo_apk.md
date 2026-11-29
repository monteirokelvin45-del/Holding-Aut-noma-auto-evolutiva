# Teste profundo do APK — resultados reais

Medido no emulador do GitHub Actions, run **46292253033**, com o backend a
correr no mesmo runner e o APK compilado desse commit.

## Resultado

| | |
|---|---|
| Verificações | 15 |
| Passaram | 4 |
| Falharam | 11 |

**Um número destes sem contexto engana.** Das 11 falhas, 8 são do meu
instrumento de medida, não do produto. O que interessa está em baixo.

## O que ficou PROVADO a funcionar

### A timeline reage a um ciclo real

```
progresso: 17 -> 50   depois de POST /cycle/run
```

Esta é a parte difícil: um evento real do backend → bus → timeline → API.
O caminho inteiro funciona. Não é um mock.

### As seis fases desenham no telemóvel

Lido do `uiautomator dump` do emulador, não de um screenshot que eu
interpreto:

```
✨ Timeline   ⌨ Terminal
Sem missão em curso
● em directo
🔍 🧪 🏭 ⚖️ ✋ 💸
Caça  Validação  Produção  Qualidade  Aprovação  Pagamento
⏱️ 0 marcos   🪙 0   💲 0.000
```

O toggle existe, o cabeçalho existe, o stepper existe, as etiquetas estão
em português.

### O WebSocket da timeline liga

Do log do backend, com o APK a correr:

```
WebSocket /ws/live     [accepted]
WebSocket /ws/timeline [accepted]
```

Sem `FATAL EXCEPTION`. 16 pedidos GET da app.

## O que estava errado no TESTE (8 das 11 falhas)

O `dump_ui` fazia **uma** tentativa. O `uiautomator dump` falha em silêncio
enquanto a UI anima: devolve sucesso, escreve um ficheiro vazio. Eu lia
isso como «a app não desenha».

Corrigido: três tentativas, validação de que há nós, e — o mais importante
— **o dump é guardado quando uma verificação falha**. Sem isso, um parser
cego custa 40 minutos de run por iteração.

## O que está errado no PRODUTO (3 falhas)

### 1. O «Motor de IA» diz que funciona quando não funciona

No CI, sem o GGUF:

```
[MOTOR LOCAL — SEM LLM] Tarefa: general.
Resumo: Em uma frase curta: qual e a capital de Mocambique?
Termos-chave: capital, curta, frase, mocambique, qual
```

O ecrã do APK diz **«MOTOR NATIVO · ONLINE · zero chave, zero custo»**.

A resposta **ecoa a pergunta**. Quem lê «ONLINE» conclui que há um modelo a
responder. Não há: há uma heurística a reorganizar as palavras da pergunta.

**Estado:** identificado, medido, ainda não corrigido. A correcção é de UI
(mostrar «stub heurístico» quando é stub) e quero-a com prova no emulador.

### 2. Os botões da barra inferior não são tocáveis pelo teste

Onze falhas em «não consegui abrir a aba X» — mas o smoke, no mesmo run,
abriu as cinco abas com sucesso. Ou seja: a app está bem, o meu
`tocar_aba` é que procura o menor nó clicável e apanha o texto em vez do
`NavigationBarItem`. O smoke já resolveu isto (`tocar_texto`).

**Estado:** a corrigir — reutilizar a lógica do smoke em vez de a repetir.

### 3. `/llm/chat` devolve 200 com o stub

Não há erro HTTP. Um cliente que verifique só o código de estado conclui
que a IA funcionou. O `meta.provider` diz a verdade (`local`), mas nenhum
consumidor o verifica.

**Estado:** o teste passa a verificar o texto e o provider.

## A lição que fica registada

Um teste que diz «passou» sem distinguir *funcionou* de *não rebentou* é
pior do que não ter teste: dá confiança falsa. Este teste falhou em 11 de
15 e mesmo assim o relatório útil é o que está acima — e é por ter falhado
que o problema do motor stub apareceu.

# Os três problemas e a raiz

## A raiz: o endereço do backend era uma coisa que alguém tinha de escrever

A captura do telemóvel mostra o resultado:

```
Endereço: https://answered-deserve-cheap-believe.trycloudflare.com
Token:    apk-token-publico
✕ não encontro "answered-deserve-cheap-believe.trycloudflare.com".
  Confirme o endereço e que o telemóvel está na mesma rede Wi-Fi do computador.
```

Três verdades incómodas nesse ecrã:

1. **O túnel morreu** às 17:55. O nome `trycloudflare` é gerado em cada
   arranque — quando o processo acaba, o nome morre com ele.
2. **A mensagem estava errada.** Fala de «computador» e «Wi-Fi» quando o
   endereço é um túnel https e não há computador nenhum na história.
3. **O utilizador não tem culpa nenhuma.** Fez o que lhe foi pedido.

Enquanto o endereço for algo que uma pessoa copia à mão de um log do GitHub
para um telemóvel, isto vai voltar a acontecer. Uma solução que exige
manutenção manual de hora a hora não é uma solução — é o problema com
passos extra.

## O que mudou para o eliminar

### O servidor diz onde está

`backend/core/endereco_publico.py` — o backend publica o seu URL em dois
sítios:

| Destino | Serve para |
|---|---|
| `POST api.github.com/gists/<id>` | Sobrevive a reinícios. O telefone lê o URL actual no arranque seguinte. |
| `GET /health` e `GET /endereco` | Um telefone que já saiba um endereço descobre o resto numa chamada. |

Regras que estão testadas:
- prefere **HTTPS público** ao IP de LAN (um telemóvel em 4G não alcança
  `192.168.x.x`; publicar o endereço errado é pior do que não publicar);
- `172.16–172.31` é privado, `172.32` não é — o caso que quase todos erram;
- **o token de escrita nunca vai no Gist nem no `/health`**;
- um Gist mal configurado devolve `False` e não impede o servidor de servir.

### O telemóvel procura sozinho

`android_apk/.../data/EndpointDiscovery.kt` — quatro fontes, por confiança:

| Fonte | Confiança | Quando serve |
|---|---|---|
| Gist | 100 | O túnel mudou de nome; o servidor publicou o novo. |
| Último bom | 80 | O caso normal — o servidor não mudou. |
| Variantes | 40 | Mudou de http↔https ou de porta. |
| Build | 20 | Primeira instalação. |

**Só guarda o endereço depois de ele responder ao `/health`.** Nunca fixa um
que não foi confirmado. E diz de onde veio — mudar de servidor em silêncio
seria indistinguível de um cliente comprometido.

Deliberadamente **não** varre a rede local: num telemóvel em dados móveis
não há rede local, e um varrimento cego é a receita para a operadora
bloquear a app.

### As mensagens passam a dizer a verdade

Antes: «confirme que o telemóvel está na mesma rede Wi-Fi do computador».
Agora distingue túnel de rede local, e diz que um túnel morre com o
servidor que o criou.

## Problema 1 — o «Motor de IA» dizia ONLINE sem modelo

O ecrã mostrava `MOTOR DE IA · ONLINE · zero chave, zero custo` num
servidor sem o GGUF, onde a resposta era a pergunta reorganizada:

```
[MOTOR LOCAL — SEM LLM] Tarefa: general.
Resumo: Em uma frase curta: qual e a capital de Mocambique?
```

A causa estava em três camadas, cada uma a esconder a seguinte:

```
llm_router.status()      → available: True  (sem dizer que não é modelo)
crew_bridge.availability()→ providers: ["local_gguf", "local"]
GovernanceScreen.kt      → online = providers.isNotEmpty()
```

Corrigido na fonte: cada provider tem `is_model`; o status tem `tem_modelo`,
`motor_real`, `modelos_disponiveis`; o ecrã mostra **SEM MODELO** a
vermelho e o texto dos agentes avisa que respondem por regras.

## Problema 2 — o teste estava cego e não dizia porquê

Onze falhas em «não consegui abrir a aba X» no mesmo run em que o smoke
abria as cinco. O parser comparava por substring em `content-desc` em vez
do texto exacto. Passa a usar o `scripts/tocar_botao.py` que o smoke já
usa — e quando falha, **imprime as etiquetas da barra inferior com o
`clickable` de cada uma**, para não haver mais iterações às cegas.

## Problema 3 — `/llm/chat` devolvia 200 com o stub

Um cliente que só verifique o código HTTP conclui que a IA funcionou. O
`meta.provider` dizia a verdade (`local`) e ninguém o lia. O teste passa a
verificar o texto **e** o provider.

## O que ainda não está provado

Não vi o ecrã «SEM MODELO» num telemóvel. O código compila e o backend
Reporta `tem_modelo: False` quando não há GGUF, mas a prova visual depende
do próximo run do emulador — e essa prova tem de ser minha, não do
utilizador.

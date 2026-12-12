### APK de debug produzido

| Propriedade | Valor |
|---|---|
| Ficheiro | `app-debug.apk` |
| Tamanho | 21M (21264917 bytes) |
| sha256 | `9c0a3dcaa9fa2b894adffb3f5be61ea76996d6fd3d94e4ecc70930aa0f75a022` |

**Identidade (aapt2):**
```
package: name='com.automaton.holding.debug' versionCode='427' versionName='v190560d-8-g32a522f-3-g8d751b9-21-ge1ca320-36-g52ea3c9-1-g2deb370-3-gf6d12b1-2-g3f1f0ca' platformBuildVersionName='15' platformBuildVersionCode='35' compileSdkVersion='35' compileSdkVersionCodename='15'
targetSdkVersion:'35'
uses-permission: name='android.permission.INTERNET'
uses-permission: name='android.permission.ACCESS_NETWORK_STATE'
uses-permission: name='android.permission.USE_BIOMETRIC'
uses-permission: name='android.permission.POST_NOTIFICATIONS'
uses-permission: name='android.permission.VIBRATE'
uses-permission: name='android.permission.FOREGROUND_SERVICE'
uses-permission: name='android.permission.FOREGROUND_SERVICE_DATA_SYNC'
uses-permission: name='android.permission.RECEIVE_BOOT_COMPLETED'
uses-permission: name='android.permission.USE_FINGERPRINT'
uses-permission: name='android.permission.WAKE_LOCK'
uses-permission: name='com.automaton.holding.debug.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION'
application-label:'Automaton Holding'
```
**Assinatura (apksigner):**
```
Signer #1 certificate DN: CN=Android Debug, O=Android, C=US
Signer #1 certificate SHA-256 digest: 4dc0617f7b1f3a8122786749948423569a18b73cbea3eac7b9c89557938e7a6e
Signer #1 certificate SHA-1 digest: cc60c9c495cd379f6ff45b05abe3d89862dd1493
Signer #1 certificate MD5 digest: 52da4fe8f510294b716cb4f60341289e
```
assinatura: verificável
| sha256 do certificado | `4dc0617f7b1f3a8122786749948423569a18b73cbea3eac7b9c89557938e7a6e` |
chave de debug: success | origem: ramo | publicada: nao

impressão esperada: `4D:C0:61:7F:7B:1F:3A:81:22:78:67:49:94:84:23:56:9A:18:B7:3C:BE:A3:EA:C7:B9:C8:95:57:93:8E:7A:6E`
assinatura: verificável e estável (4dc0617f7b1f3a8122786749948423569a18b73cbea3eac7b9c89557938e7a6e)
**Conteúdo do classes.dex:**
```
ficheiros DEX: 10 (62M)
classes da app: 915
BASE_URL e API_TOKEN em BuildConfig (constantes literais no DEX):
https://api.github.com/gists/
https://api.github.com/zen
endpoints e nomes de campos:
/agents
/approvals
/approvals/
/cycle/run
/governance
/health
/kill-switch/engage
/kill-switch/release
/squads
/squads/
/squads/scout/portoes
/treasury/payouts/reserve
X-Automaton-Token
amount_usd
biometric_verified
lido (X-Automaton-Token)
```
classes da app: 915
versão do APK: v190560d-8-g32a522f-3-g8d751b9-21-ge1ca320-36-g52ea3c9-1-g2deb370-3-gf6d12b1-2-g3f1f0ca (versionCode 427)
versão: identifica o build (commit )
classes obrigatórias: presentes todas (11)
conversão de dinheiro: presente

**Testes unitários:** 127 casos, 0 falhas
```
10_0_2_2 e a maquina de desenvolvimento
172_32 ja nao e privado
JSON com url que nao e http nao vale
JSON malformado cai para a leitura em texto
JSON sem campo url nao vale
a barra final nao cria duplicados
a borda e discreta de proposito e nao precisa de AA
a constante de desconhecido e o travessao
a pontuacao de veredicto nunca passa de 12
a publicacao entra como primeiro candidato
a resposta real do backend descodifica
aceita Endereco sem cedilha e com acento
aceita as tres gamas privadas
aceita emulador e loopback
acentos e cedilhas sobrevivem
agents decodifica modo do motor de IA
approvals traz itens e deck coerentes
aprovacoes com criticas e dinheiro
aprovacoes sem dinheiro nao acrescenta zero
as cores de estado leem-se como texto sobre o fundo
cada item da amostra traz o veredicto
campo url que e um numero nao derruba a leitura
campos desconhecidos nao partem a app
campos novos do servidor nao rebentam o APK antigo
candidatos ficam ordenados por confianca
candidatos nao tem duplicados
chave do evento e estavel e unica
cobranca em dry run diz que nada aconteceu
cobranca mapeia amount_usd e approval_url
com dados frescos o rodape diz ha quanto tempo
congelado troca o rotulo e o selo
conteudo vazio nao vale um endereco
conversao com taxa inventada e recusada
conversao exige valor e taxa
cor hex valida e convertida
cor invalida nao rebenta
corpo de erro em texto simples nao impede a leitura
decide approval codifica biometric_verified
endereco malformado nao rebenta
endereco vazio ou em branco nao entra
eventos da live ops tem sempre chaves unicas
extrai url e token do gist
falha depois de um sucesso diz que os dados sao velhos
ferramentas do agente chegam com 42 e com nome
gist com json invalido devolve null em vez de rebentar
gist com url em texto puro tambem serve
gist com url que nao comeca por http e ignorado
gist id com barra e aceite
gist sem url valido devolve null
gist tem prioridade sobre o ultimo bom
governance decodifica juiz com limiar de 85
health decodifica e tem kill switch desligado
hora respeita o fuso dado
http em claro para a internet e recusado
idade dos dados em segundos minutos horas e dias
ip de wifi sem esquema assume http
le a publicacao verdadeira do repositorio
le o README em texto que o servidor escreve hoje
le o formato JSON que o servidor passa a escrever
livre nao pinta de vermelho
loopback e a maquina de desenvolvimento
maiusculas no anfitriao contam
mensagem de heartbeat nao traz payload e nao rebenta
nao deixa espacos nas pontas
negativo mantem o sinal
nunca passa do maximo
o caminho padrao aponta para o ramo estado-servidor
o caminho padrao usa a api do github e nao o raw
o caso GTA VI continua a ser reprovado com zero
o catalogo de agentes com portoes liga os dois
o catalogo de agentes sem portoes nao parte
o ciano de accao contrasta com o texto escuro que leva em cima
o espaco entre letras e positivo
o link codifica o caminho
o resumo diz quantas foram aprovadas e quantas avaliadas
o tamanho e 10 sp
o texto principal le-se sobre todos os fundos
o texto secundario le-se sobre todos os fundos
o tipo deduz-se da extensao quando o backend nao o manda
os cabecalhos pedem o ficheiro em bruto
passa a maiusculas
paypal status decodifica
paypal status mapeia snake_case
pdf leva etiqueta Ver PDF
perder o endereco actual nao perde os antigos
progresso limitado entre zero e um
progresso sem limiar devolve nulo em vez de dividir por zero
quando nao ha instante devolve nulo
recusa lixo e esquemas desconhecidos
relogio atrasado nao da idade negativa
reserve payout codifica os nomes que o backend espera
resposta completa do servidor descodifica
resposta sem campos nao rebenta
resposta vazia da o empty state em vez de crash
saldo formatado com duas casas e separador de milhares
sem aprovacoes diz nada a espera
sem artefacto nao ha botao
sem estado nao mostra zero mostra travessao
sem publicacao nao ha candidato de publicacao
snapshot do websocket entrega o backlog
snapshot e heartbeat trazem o estado do kill switch
squads decodifica portefolio e politica de abate
system status decodifica os contadores todos
testar devolve falha em vez de lancar para endereco invalido
texto sem URL nao inventa um endereco
texto vazio continua vazio
tira a barra final para nao duplicar caminhos
tira as aspas que vieram de colar
treasury mantem o split da fase e o imposto de 5 por cento
ultima rede aceita uma linha solta com um URL
um endereco novo entra a frente
um endereco publico nao e da maquina de desenvolvimento
um endereco que volta sobe e nao duplica
um ip privado pode ser um servidor real e nao entra nesta regra
um servidor antigo sem portoes continua a descodificar
validation decodifica o resumo
valor ausente vira travessao, nunca zero
valor invalido nao vira numero
valor pequeno nao aparece como zero
valores nao finitos nao sao numeros
valores reais sao formatados com separador de milhares
variante troca a porta conhecida
variante troca http por https
variantes de vazio sao vazias
variantes nunca devolvem o proprio endereco
video leva etiqueta Ver video
zero medido continua a ser zero
```

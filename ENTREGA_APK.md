# APK de debug — como instalar

`automaton-holding-debug.apk` · **21 182 012 bytes** (21 MB)

```
sha256: 54e5cfb64bba05f3d67689d02c6ec902cf9b2894e6050a043e8d7cea1a3a323e
```

Esta é a build do commit **`2a0038a`** (o merge do PR #10), saída do CI
`47869175729` e publicada no ramo `apk-artifact`. Substitui a versão anterior,
que estava a apontar para um commit de há várias horas.

> **Este ficheiro já mentiu, e é por isso que começa com os números.**
> A versão anterior deste documento dizia `18 746 792 bytes` e sha256
> `5818099f…`, de um build antigo, e continuou a dizê-lo depois de o ramo já
> ter outro APK. Quem seguisse o link instalava código velho e achava que era
> novo. O sha256 daqui foi conferido contra o ficheiro descarregado do ramo e
> contra o `SHA256SUMS` que está ao lado dele — os três coincidem.

## Link directo

```
https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/raw/apk-artifact/app-debug.apk
```

O mesmo ficheiro, na página com histórico:

```
https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/blob/apk-artifact/app-debug.apk
```

O repositório é público, por isso o link abre sem login.

## Instalar

1. Abrir o link no telemóvel (ou transferir o ficheiro).
2. Instalar — o Android avisa sobre «fontes desconhecidas»; é normal para um
   APK de debug fora da Play Store.
3. **Não precisa desinstalar** a versão anterior: a chave de assinatura é a
   mesma de sempre (`e0609ada…`), por isso o Android aceita como actualização.
4. Abrir a app. Aparece o ecrã **«Ligar ao backend»**.

## O que mudou nesta versão

- **O ecrã do tesouro mostra «—» quando não sabe o saldo**, nunca `0.00`. Um
  saldo não medido aparecia como `$0.00` — uma afirmação falsa sobre o
  património do dono — em oito sítios.
- **Endereços da rede local passam a funcionar de verdade.** Até aqui escrever
  `192.168.1.42:8000` dava «endereço válido» e depois «erro de rede»: a
  validação da app aceitava toda a RFC 1918 mas a política de rede do Android
  só autorizava `10.0.2.2`, `localhost`, `127.0.0.1` e `*.local`. A app
  validava o que não podia cumprir. As duas concordam agora.
- **O widget distingue «não sei» de «é zero»**: sem servidor mostra «—», com o
  servidor a responder `0.00` mostra `US$ 0.00` — que é a verdade.

## Ligar ao backend

No computador, na pasta do repositório:

```bash
python scripts/servir_para_apk.py
```

Imprime três coisas:

```
Endereço (telemóvel na mesma Wi-Fi): http://192.168.1.42:8000
Endereço (emulador Android):        http://10.0.2.2:8000
Token:                              ...
```

Escreve no telemóvel o **primeiro** endereço e o token. A app guarda-os.

Se o telemóvel não estiver na mesma rede que o computador:

```bash
python scripts/servir_para_apk.py --tunel   # requer cloudflared
```

Isso dá um endereço `https://...trycloudflare.com` que funciona de qualquer
rede. Para endereços públicos o `https://` é obrigatório: HTTP em claro fora da
rede local continua proibido, e é o que impede o token de viajar em texto
aberto.

## O que deves ver

| Ecrã | Esperado |
|---|---|
| Ao Vivo | stream liga, eventos aparecem |
| Tesouro | saldos, cartão PayPal, botão «Pedir saque» |
| Aprovar | os pedidos pendentes |
| Diretoria / Esquadrões | relatórios dos departamentos |
| STOP vermelho | congela escritas, leituras continuam |

## O que NÃO vai funcionar (e é desenho)

`/system/config` mostra `github_models: true` e `github: true`. Tudo o resto
está `false`:

- **pagamentos** (`mpesa`, `paypal`, `wise`) — sem credenciais, tudo em
  dry-run: o pedido é registado e nenhum dinheiro se move;
- **vídeo** — sem modelo de vídeo neste hardware;
- **busca** — Reddit e Gumroad devolvem «sem resultados».

Sem o backend a responder, a app abre mas os ecrãs ficam a zeros. Não é avaria:
é a app a não inventar dados que não recebeu. Desde esta versão, o tesouro
mostra «—» nesse caso, e não `0.00`.

## O que esta build NÃO foi verificada a fazer

Não foi executada num telefone nem num emulador. O que **foi** verificado:

- compilou, e os **115 testes unitários** passaram no CI;
- **47 desses testes foram executados aqui**, fora do Gradle, com um Kotlin
  2.5.0 e um JDK 17 reais (18 do widget, 7 do dinheiro, 7 dos endereços, mais
  15 verificações independentes da regra do dinheiro);
- o conteúdo do APK foi verificado classe a classe: as 11 classes essenciais
  estão lá, o `Dinheiro.conversaoMzn` está referenciado 2 vezes, o zip tem
  1508 ficheiros e não está corrompido;
- a assinatura é a mesma da versão anterior, por isso instala por cima.

«Compila e os testes passam» não é o mesmo que «abre no seu telefone». Se falhar
ao abrir, diga o que aparece no ecrã — a mensagem de erro foi escrita para
ensinar, não para decorar.

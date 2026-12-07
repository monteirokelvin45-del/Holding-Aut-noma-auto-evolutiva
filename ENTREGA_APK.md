# APK de debug — como instalar

`AutomatonHolding-debug.apk` · 18 746 792 bytes

```
sha256: 5818099fdb3038105470632849de174a9aea5190e75ed1fd2c7a90e4b20fb869
```

É a build do commit **`9ecadc5`** (HEAD), saída do CI `46277895454` e
publicada no ramo `apk-artifact`.

## Link directo

```
https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/raw/apk-artifact/app-debug.apk
```

O mesmo ficheiro, na página com histórico:

```
https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/blob/apk-artifact/app-debug.apk
```

O repositório é público, por isso o link abre sem login.

> **Porque é que o sha256 mudou?** Houve duas builds do mesmo código. A
> diferença está em `classes5.dex` e `classes6.dex` — 24 bytes cada. Os
> `resources.arsc`, `AndroidManifest.xml` e os restantes 515 ficheiros são
> byte-a-byte iguais. É o comportamento normal do R8/D8, que não é
> reprodutível byte-a-byte entre execuções. **Não são APKs de código
> diferente.**

## Instalar

1. Abrir o link no telemóvel (ou transferir o ficheiro).
2. Instalar — o Android avisa sobre «fontes desconhecidas»; é normal para
   um APK de debug fora da Play Store.
3. Abrir a app. Aparece o ecrã **«Ligar ao backend»**.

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

Isso dá um endereço `https://...trycloudflare.com` que funciona de
qualquer rede.

## O que deves ver

| Ecrã | Esperado |
|---|---|
| Ao Vivo | stream liga, eventos aparecem |
| Tesouro | saldos, cartão PayPal, botão «Pedir saque» |
| Aprovar | os pedidos pendentes |
| Diretoria / Esquadrões | relatórios dos departamentos |
| STOP vermelho | congela escritas, leituras continuam |

## O que NÃO vai funcionar (e é desenho)

`/system/config` mostra `github_models: true` e `github: true`. Tudo o
resto está `false`:

- **pagamentos** (`mpesa`, `paypal`, `wise`) — sem credenciais, tudo em
  dry-run: o pedido é registado e nenhum dinheiro se move;
- **vídeo** — sem modelo de vídeo neste hardware;
- **busca** — Reddit e Gumroad devolvem «sem resultados».

Sem o backend a responder, a app abre mas os ecrãs ficam a zeros. Não é
avaria: é a app a não inventar dados que não recebeu.

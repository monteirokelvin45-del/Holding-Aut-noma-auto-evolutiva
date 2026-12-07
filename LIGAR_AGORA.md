# Liga o APK agora — sem computador

**Endereço:** `https://answered-deserve-cheap-believe.trycloudflare.com`
**Token:** `apk-token-publico`

## O que fazer

1. Abre o APK.
2. No ecrã «Ligar ao backend», apaga o `10.0.2.2:8000`.
3. Escreve o endereço acima, com `https://`.
4. Escreve o token acima.
5. Guarda.

Funciona em **4G** — não precisas de Wi-Fi.

## Quanto tempo dura

**Até às 16:55 UTC** (mesma hora em Maputo). O run do GitHub está a servir
o backend nesse URL. Depois disso o endereço morre e é preciso outro.

Para mais tempo: Actions → «02 · Build Android APK» → Run workflow →
`servir_publico` ligado, `minutos_publico` = 350 (quase 6 h, o máximo).

## Se não abrir

O endereço é novo; o DNS pode demorar 1-2 minutos. Tenta outra vez.

Se continuar a falhar, diz-me o erro exacto que o APK mostra.

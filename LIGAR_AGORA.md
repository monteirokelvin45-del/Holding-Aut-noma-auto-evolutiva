# Liga o APK

## Nada a fazer. Instalar a última release e abrir.

**https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/releases/latest/download/automaton-holding.apk**

Este link é sempre o mesmo e aponta para a única release estável. As versões
antigas estão marcadas como *pre-release* — o GitHub não as serve por este link,
por isso não há como instalar uma delas por engano.

---

## O que a app faz sozinha

Não há nada para configurar. Ao abrir, a app:

1. **Usa o endereço gravado no APK** — a release é compilada com o endereço do
   servidor dentro (`BuildConfig.BASE_URL`), o mesmo mecanismo que grava o token
   (`BuildConfig.API_TOKEN`).
2. **Se esse endereço não responder**, lê o endereço vivo que o servidor publica
   e passa a usá-lo — com o token certo, provado por uma chamada de escrita antes
   de ficar guardado. Nenhum token é guardado sem o servidor o aceitar.
3. **Se o token for recusado** (dois 401 seguidos), procura endereço e token
   outra vez. É a razão pela qual rodar um token não deixa o telefone sem
   ligação.

Endereço e token viajam sempre juntos. Um sem o outro dá 401 — e a app sabe
distinguir isso de «sem rede», porque mostra a impressão do token que o servidor
exige.

## Se não abrir

Não há nada para copiar nem colar. As causas, por ordem de probabilidade:

| O que vês | O que é | O que fazer |
|---|---|---|
| «Sem ligação» nos primeiros segundos | O servidor estava a acordar (plano free adormece após 15 min) | Esperar um minuto; a app volta sozinha |
| Continua «sem ligação» ao fim de 5 min | O servidor está mesmo em baixo | Diz-me; trato do servidor, não do telefone |
| «Token do APK inválido» | O APK é anterior à mudança de token | Instalar o do link acima |
| Ecrã abre mas tudo a zeros | O APK é antigo | Instalar o do link acima |
| Pede para permitir «fontes desconhecidas» | Normal — não vem da Play Store | Permitir e instalar |

Em qualquer caso, o que ajuda é **o texto exacto** que o ecrã mostra. Sem isso
estou a adivinhar.

## Detalhes que interessam a quem instala

- Instala **por cima** das versões anteriores: a assinatura de debug é a mesma e
  os dados ficam.
- Só existe **uma** release estável de cada vez. Se aparecerem duas na lista do
  GitHub, a mais antiga está mal marcada — diz-me.

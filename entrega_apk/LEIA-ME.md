# APK mais recente

O ficheiro `automaton-holding-debug.apk` nesta pasta é o build do commit
`8d751b9`, o mesmo que está publicado na release.

```
sha256      e5959f8a949a8d77c3b4b5c23db9edf67b06eb6c06d694a32974c07642ccbe7b
bytes       21 198 440
release     v190560d-8-g32a522f-3-g8d751b9   (2026-12-08 10:45:35Z)
versionCode 323
   servidor dentro do APK:  footage-explosion-pork-campaign.trycloudflare.com
   token dentro do APK:     apk-token-publico
   rotas novas no DEX:      auth/verificar · token_exigido
```

## O que esta versão corrige

O APK ligava-se (Wi-Fi verde, timeline a rolar) e falhava **todas** as
escritas com «token do APK inválido». A causa não era o token estar errado: a
app descobria um servidor novo, substituía o **endereço** e mantinha o
**token** do servidor anterior. Como o `/health` não devolve tokens, o par
ficava desencontrado sem ninguém notar.

Agora o servidor publica a **impressão** do token que exige, o `ligacao.json`
publica a impressão do token que distribui, e a app compara as duas antes de
se dar por ligada — e prova o token em `GET /auth/verificar`, que não tem
efeitos. Um `401` em qualquer chamada volta a disparar a procura de
endereço+token, em vez de deixar a app «ligada e muda».

Instruções de instalação, o link que não muda e o porquê de a versão não ir no
nome do ficheiro estão em [`../ENTREGA_APK.md`](../ENTREGA_APK.md).

Este ficheiro está ignorado pelo git (`*.apk` no `.gitignore`): 21 MB não entram
no repositório. O APK vive no ramo `apk-artifact` e na release
`latest/download/automaton-holding.apk`; o `SHA256SUMS` ao lado dele, e o
`SHA256SUMS.txt` dentro da release, são a referência.

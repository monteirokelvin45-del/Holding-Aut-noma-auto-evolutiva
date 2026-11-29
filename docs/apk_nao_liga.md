# O APK não liga — diagnóstico e solução

Capturas de 2026-11-29 17:41, telemóvel do Presidente.

## O que a imagem mostra

| Sinal | Significado |
|---|---|
| `MOVITEL 4G` / `TMcel` na barra de estado | O telemóvel está em **dados móveis** |
| Ícone de Wi-Fi riscado no topo | **Wi-Fi desligado** |
| Endereço pré-preenchido `http://10.0.2.2:8000` | É o alias do **emulador Android**; não existe em rede nenhuma |
| `"10.0.2.2:8000" não respondeu a tempo` | Correcto — não há nada para responder |

**Não é uma avaria do APK.** A app fez exactamente o que devia: tentou, não
conseguiu, e disse-o. O problema é que **não existe endereço nenhum que o
telemóvel em 4G consiga alcançar sem mais nada**.

---

## Três soluções, da mais simples para a mais elaborada

### Opção 1 — Hotspot do telemóvel (a mais rápida, sem instalar nada)

O telefone passa a ser a rede, e o computador entra nela.

1. No telemóvel: **Definições → Hotspot Wi-Fi** (ou «Partilha de Internet»).
2. No computador: ligar à Wi-Fi que o telemóvel criou.
3. No computador, na pasta do repositório:

   ```bash
   python scripts/servir_para_apk.py
   ```

4. O script imprime o endereço — agora um `192.168.x.x` alcançável.
5. No APK, escrever esse endereço e o token.

**USB tethering** funciona igual e é mais estável (cabo em vez de rádio).

### Opção 2 — Mesma Wi-Fi de casa

1. Telemóvel e computador na **mesma** rede Wi-Fi.
2. Cuidado com o **isolamento de clientes** em routers de operadora: dois
   aparelhos na mesma Wi-Fi podem não se ver. Se falhar, testar a Opção 1.
3. `python scripts/servir_para_apk.py` e escrever o endereço.

### Opção 3 — Túnel (funciona em 4G, sem rede comum)

```bash
python scripts/servir_para_apk.py --tunel
```

Dá um `https://...trycloudflare.com` que funciona de qualquer rede.

**Estado honesto:** o suporte está escrito e o letreiro UDP anuncia o URL
do túnel ao APK. Mas **não executei este caminho ponta a ponta** — o
`cloudflared` não é descarregável no ambiente onde desenvolvi (os release
assets do GitHub devolvem EOF). Não vou dizer que testei o que não testei.

Para usar: instalar o `cloudflared`
(`https://developers.cloudflare.com/cloudflare-tunnel/downloads/`) e correr
o comando acima.

---

## O que mudou no código por causa disto

### `core/letreiro.py` — o backend anuncia-se

O APK não devia obrigar ninguém a descobrir um IP à mão. O backend emite
um datagrama UDP em broadcast de 3 em 3 segundos:

```json
{"v":1,"servico":"automaton-holding","url":"http://192.168.1.42:8000","token_publico":"","ts":1795967134}
```

Provado com socket real: emissão e recepção, o datagrama chegou com a URL
certa.

**O token de escrita não vai no anúncio.** Há um teste que injecta
`API_ACCESS_TOKEN` no ambiente e verifica que ele não aparece no
datagrama. Qualquer telefone na mesma Wi-Fi pode *ver* que existe um
servidor — isso já se descobriria com um `nmap` — mas não ganha acesso.

Verificar: `GET /letreiro` diz se está activo e com que endereço.

> **Limite:** broadcast não atravessa a internet. O letreiro resolve a
> Opção 2 (mesma Wi-Fi). As Opções 1 e 3 não dependem dele.

### O ecrã «Ligar ao backend» está correcto

As dicas da app («mesma Wi-Fi», «uvicorn --host 0.0.0.0», «HTTP só em rede
local») são todas verdadeiras. O que faltava era um sítio onde
**descobrir** o endereço — e era isso que o script não dava.

---

## Resumo em uma linha

**O telefone em 4G não fala com um backend que está na tua mesa.** Liga o
hotspot do telemóvel, liga o computador a ele, e corre
`python scripts/servir_para_apk.py`. Cinco minutos.

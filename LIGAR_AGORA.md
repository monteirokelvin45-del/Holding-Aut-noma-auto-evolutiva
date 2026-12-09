# Liga o APK

## Nada a fazer.

Instala o APK e abre. O endereço do servidor **já vem dentro** do ficheiro, e a
partir daí a app trata disso sozinha.

Descarrega aqui — o link é sempre o mesmo:

**https://github.com/monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva/releases/latest/download/automaton-holding.apk**

---

## Porque não há nada para escrever à mão

Havia: antes era preciso copiar um endereço de um sítio e colá-lo no ecrã
«Ligar ao backend», e esse endereço morria ao fim de uma hora. Isso acabou.

O que mudou, por ordem de importância:

1. **O endereço vem no APK.** A release é compilada já com o endereço do
   servidor gravado.
2. **A app sabe procurar outro.** Se o endereço que tem dentro deixar de
   responder, a app lê o endereço vivo que o servidor publica e passa a usá-lo,
   com o token certo. Isto acontece sem ninguém tocar no telefone — é a razão
   pela qual o link pode continuar a ser o mesmo e continuar a funcionar.
3. **O token também viaja com o endereço.** Endereço e token andam sempre
   juntos; um sem o outro dá 401 e a app sabe disso.

## Se não abrir

Não é para copiar nada. As causas, por ordem de probabilidade:

| O que vês | O que é | O que fazer |
|---|---|---|
| «Sem ligação» nos primeiros segundos | O servidor estava a acordar (plano free adormece) | Espera um minuto; a app volta sozinha |
| Continua «sem ligação» ao fim de 5 min | O servidor não está a correr | Diz-me; trato do servidor, não do telefone |
| Ecrã abre mas tudo a zeros | O APK é antigo (de antes desta mudança) | Instala o do link acima |
| Pede para permitir «fontes desconhecidas» | É normal, não vem da Play Store | Permitir e instalar |

Em qualquer dos casos, o que me ajuda é o **texto exacto** que o ecrã mostra.
Sem isso estou a adivinhar.

## Detalhe que interessa a quem instala

- Instala **por cima** das versões anteriores: a assinatura é a mesma, os dados
  ficam.
- As versões antigas estão marcadas como *pre-release* no GitHub, para não
  aparecerem como «a última». Só a boa é que é a última.

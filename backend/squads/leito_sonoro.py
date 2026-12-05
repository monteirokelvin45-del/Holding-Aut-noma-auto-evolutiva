"""Leito sonoro gerado por síntese — sem licenças de terceiros.

O pedido era um banco de áudio CC0 offline. Não foi possível: `archive.org`,
`freesound.org` e `opengameart.org` estão bloqueados nesta rede (medido: HTTP
000 nos três), e um banco de áudio não se escreve de memória — o que se
escrevesse seria inventado, com a licença escolhida ao acaso. Fazer download
de música «CC0» de um sítio que não se consegue verificar é como aceitar um
preço sem o ver.

A alternativa que fica é melhor para este caso: **gerar** o áudio. Um tom
gerado por nós não tem licença nenhuma a respeitar — não há autor, não há
obra derivada, não há atribuição a falhar. É a única categoria de áudio que se
pode usar comercialmente sem dúvida nenhuma.

O que se gera aqui:
- um pad de fundo (duas ou três notas sustentadas, com vibrato lento e
  atenuação suave) para pôr por baixo da narração a volume baixo;
- um «sting» curto de abertura/fecho (duas notas a subir), opcional.

O que NÃO se gera: música com melodia, ritmo ou variação. Um gerador
algorítmico sem samples de instrumentos reais produz exactamente isto — um
pad. Prometer «trilha sonora» era prometer o que o código não faz.
"""

from __future__ import annotations

import logging
import math
import struct
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence

log = logging.getLogger(__name__)

TAXA = 44_100          # Hz do WAV que o pipeline já usa (espeak-ng: 22050)


@dataclass
class Leito:
    caminho: Path
    duracao_s: float
    taxa: int
    gerado: bool = True

    def to_dict(self) -> Dict[str, object]:
        return {
            "caminho": str(self.caminho),
            "duracao_s": round(self.duracao_s, 2),
            "taxa": self.taxa,
            "licenca": "gerado por síntese — sem obra de terceiros",
            "gerado": self.gerado,
        }


# Frequências em Hz. Uma tríade menor dá um tom contido; uma maior soa a
# anúncio. Para um vídeo de produto informativo, menor é o que não distrai.
NOTAS = {
    "A2": 110.00, "C3": 130.81, "E3": 164.81, "G3": 196.00,
    "A3": 220.00, "C4": 261.63, "E4": 329.63, "G4": 392.00,
}


def _amostra_pad(t: float, base: float, vibrato_hz: float, profundidade: float) -> float:
    """Uma nota sustentada com vibrato e harmónicos suaves.

    O vibrato é o que separa «tom de teste» de «pad»: um seno puro constante
    soa a avaria. 0,25% de desvio a 0,2 Hz é lento que chegue para não se
    notar como trémulo.
    """
    f = base * (1.0 + profundidade * math.sin(2 * math.pi * vibrato_hz * t))
    fase = 2 * math.pi * f * t
    # Terceiro harmónico a 1/3 e quinto a 1/5: aproxima uma onda triangular, que
    # é mais quente que o seno sem soar a distorção.
    return (
        math.sin(fase)
        + 0.33 * math.sin(3 * fase)
        + 0.20 * math.sin(5 * fase)
    ) / 1.53


def gerar_pad(
    destino: Path,
    duracao_s: float,
    notas: Sequence[str] = ("A2", "E3", "A3"),
    volume: float = 0.16,
    fundir_s: float = 2.0,
) -> Leito:
    """Escreve um pad em WAV mono 16 bits.

    @param duracao_s duração pedida; a saída tem exactamente esta duração
    @param volume amplitude de pico (0..1). 0,16 é «por baixo da voz»: alto que
        chegue para se ouvir, baixo que chegue para a narração mandar.
    @param fundir_s fade-in e fade-out, para não haver um clique no início
    """
    duracao = max(0.5, float(duracao_s))
    total = int(duracao * TAXA)
    fundir = max(0.0, min(fundir_s, duracao / 2))
    frequencias = [NOTAS[n] for n in notas if n in NOTAS] or [NOTAS["A2"]]

    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(destino), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(TAXA)
        blocos: List[bytes] = []
        for i in range(total):
            t = i / TAXA
            valor = sum(
                _amostra_pad(t, f, 0.2 + 0.05 * k, 0.0025)
                for k, f in enumerate(frequencias)
            ) / len(frequencias)
            # Envelope: rampa linear no início e no fim.
            if fundir > 0:
                if t < fundir:
                    valor *= t / fundir
                elif t > duracao - fundir:
                    valor *= (duracao - t) / fundir
            # Limita antes de converter: passar de ±1 num int16 dá estalo.
            amostra = int(max(-1.0, min(1.0, valor * volume)) * 32767)
            blocos.append(struct.pack("<h", amostra))
        wav.writeframes(b"".join(blocos))

    return Leito(caminho=destino, duracao_s=duracao, taxa=TAXA)


def gerar_sting(
    destino: Path, notas: Sequence[str] = ("A3", "E4"), por_nota_s: float = 0.45
) -> Leito:
    """Duas notas curtas a subir — abertura ou fecho de um vídeo curto."""
    total_s = por_nota_s * len(notas)
    total = int(total_s * TAXA)
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)

    with wave.open(str(destino), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(TAXA)
        blocos: List[bytes] = []
        for i in range(total):
            t = i / TAXA
            indice = min(int(t / por_nota_s), len(notas) - 1)
            local = t - indice * por_nota_s
            f = NOTAS.get(notas[indice], NOTAS["A3"])
            # Decaimento exponencial por nota: ataque seco, cauda curta.
            env = math.exp(-3.0 * local / por_nota_s)
            valor = math.sin(2 * math.pi * f * t) * env * 0.30
            blocos.append(struct.pack("<h", int(max(-1.0, min(1.0, valor)) * 32767)))
        wav.writeframes(b"".join(blocos))

    return Leito(caminho=destino, duracao_s=total_s, taxa=TAXA)


def garantir_leito(
    pasta: Path, duracao_s: float, nome: str = "leito.wav"
) -> Optional[Leito]:
    """Gera o pad uma vez e reutiliza-o (o custo é a síntese, não a cópia)."""
    destino = Path(pasta) / nome
    if destino.is_file() and destino.stat().st_size > 1024:
        try:
            with wave.open(str(destino), "rb") as wav:
                real = wav.getnframes() / wav.getframerate()
        except (wave.Error, OSError):
            real = 0.0
        # Só se reutiliza se a duração servir: um leito de 3 s debaixo de uma
        # narração de 30 s deixaria 27 s de silêncio.
        if real >= duracao_s - 0.5:
            return Leito(caminho=destino, duracao_s=real, taxa=TAXA, gerado=False)
    return gerar_pad(destino, duracao_s)

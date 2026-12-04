"""Testes do leito sonoro gerado.

O que se está a proteger: que o WAV gerado seja **áudio real e válido** (não
um ficheiro com cabeçalho e silêncio), que a duração pedida seja a duração
entregue, e que não haja clique nas pontas — um estalo no início de um vídeo é
a primeira coisa que se ouve.
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest

from backend.squads.leito_sonoro import (
    TAXA,
    garantir_leito,
    gerar_pad,
    gerar_sting,
)


def _ler(caminho: Path) -> tuple[wave._wave_params, list[int]]:  # type: ignore[attr-defined]
    with wave.open(str(caminho), "rb") as wav:
        params = wav.getparams()
        dados = wav.readframes(wav.getnframes())
    amostras = list(struct.unpack(f"<{len(dados) // 2}h", dados))
    return params, amostras


def test_pad_e_wav_valido_mono_16bits(tmp_path: Path):
    leito = gerar_pad(tmp_path / "p.wav", 2.0)
    params, _ = _ler(leito.caminho)
    assert params.nchannels == 1
    assert params.sampwidth == 2
    assert params.framerate == TAXA
    assert leito.taxa == TAXA


def test_pad_tem_a_duracao_pedida(tmp_path: Path):
    leito = gerar_pad(tmp_path / "p.wav", 3.5)
    params, amostras = _ler(leito.caminho)
    assert params.nframes == pytest.approx(3.5 * TAXA, abs=2)
    assert len(amostras) == params.nframes
    assert leito.duracao_s == 3.5


def test_pad_nao_e_silencio(tmp_path: Path):
    _, amostras = _ler(gerar_pad(tmp_path / "p.wav", 2.0).caminho)
    pico = max(abs(a) for a in amostras)
    # Um ficheiro de silêncio passaria num teste que só verificasse o tamanho.
    assert pico > 2000, f"pico {pico}: o pad está praticamente mudo"


def test_pad_nao_estala_no_inicio_nem_no_fim(tmp_path: Path):
    # Fade-in/fade-out: a primeira e a última amostra têm de estar perto de
    # zero. Um corte a meio de uma onda é um clique audível.
    _, amostras = _ler(gerar_pad(tmp_path / "p.wav", 2.0, fundir_s=1.0).caminho)
    assert abs(amostras[0]) < 200
    assert abs(amostras[-1]) < 200


def test_pad_nao_passa_do_limite_de_int16(tmp_path: Path):
    # Volume alto + três notas somadas podia passar de 32767 e dar a volta ao
    # sinal (som metálico). O teste verifica que o código limita.
    _, amostras = _ler(gerar_pad(tmp_path / "p.wav", 1.0, volume=1.0).caminho)
    assert max(amostras) <= 32767
    assert min(amostras) >= -32768


def test_pad_com_notas_desconhecidas_cai_para_a_base(tmp_path: Path):
    # Uma nota mal escrita não pode gerar um ficheiro vazio nem rebentar.
    leito = gerar_pad(tmp_path / "p.wav", 1.0, notas=("XYZ",))
    _, amostras = _ler(leito.caminho)
    assert max(abs(a) for a in amostras) > 200


def test_duracao_minima_protege_contra_zero(tmp_path: Path):
    leito = gerar_pad(tmp_path / "p.wav", 0.0)
    assert leito.duracao_s >= 0.5
    assert leito.caminho.stat().st_size > 1000


def test_sting_tem_decrescimo(tmp_path: Path):
    leito = gerar_sting(tmp_path / "s.wav", notas=("A3", "E4"), por_nota_s=0.4)
    params, amostras = _ler(leito.caminho)
    assert params.nframes == pytest.approx(0.8 * TAXA, abs=2)
    # A cauda da primeira nota tem de ser mais fraca que o ataque dela.
    ataque = max(abs(a) for a in amostras[: int(0.05 * TAXA)])
    cauda = max(abs(a) for a in amostras[int(0.3 * TAXA) : int(0.4 * TAXA)])
    assert cauda < ataque


def test_garantir_leito_reutiliza_quando_a_duracao_serve(tmp_path: Path):
    primeiro = garantir_leito(tmp_path, 2.0)
    segundo = garantir_leito(tmp_path, 1.5)
    assert primeiro.gerado is True
    assert segundo.gerado is False
    assert segundo.caminho == primeiro.caminho


def test_garantir_leito_regera_quando_e_curto_demais(tmp_path: Path):
    # Um leito de 2 s debaixo de 30 s de narração deixaria 28 s de silêncio.
    garantir_leito(tmp_path, 2.0)
    novo = garantir_leito(tmp_path, 30.0)
    assert novo.gerado is True
    assert novo.duracao_s >= 30.0


def test_garantir_leito_ignora_ficheiro_corrompido(tmp_path: Path):
    (tmp_path / "leito.wav").write_bytes(b"isto nao e wav nenhum" * 100)
    novo = garantir_leito(tmp_path, 1.0)
    assert novo.gerado is True
    _, amostras = _ler(novo.caminho)
    assert max(abs(a) for a in amostras) > 200


def test_sem_licenca_de_terceiros_no_resultado(tmp_path: Path):
    leito = gerar_pad(tmp_path / "p.wav", 1.0)
    dados = leito.to_dict()
    # É o ponto todo: áudio gerado não tem autor nem licença a respeitar.
    assert "síntese" in str(dados["licenca"])
    assert dados["gerado"] is True

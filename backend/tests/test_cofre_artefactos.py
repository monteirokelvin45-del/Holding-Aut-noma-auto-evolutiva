"""O cofre de métricas não pode crescer sem fim.

O ciclo autónomo corre de 6 em 6 horas. Cada ciclo gravava um `scout_report`
completo (~36 KB, 14 oportunidades), mesmo quando o scan era o mesmo scan.
Medido no ramo `state/vault`: 60 KB → 274 KB em cinco ciclos. O limite antigo
era por CONTAGEM (300 artefactos) — 10,8 MB, mais do que o orçamento de 15 MB
do SQLite tem para tudo.

Os testes abaixo incluem os dois enganos que cometi a escrever isto, porque
são eles que explicam a forma final da função. Uma dedução que nunca dispara
é pior do que nenhuma: dá a impressão de estar resolvido.
"""

from __future__ import annotations

import json

from backend.squads.squad_base import BaseSquad


def _scan(momento: str, *, estrelas: int = 12073, n: int = 14) -> dict:
    """Um scan com a mesma forma que o real — incluindo a deriva do GitHub."""
    return {
        "scanned_at": momento,
        "total_found": n,
        "opportunities": [
            {
                "id": f"opp_{i}",
                "source": "github_trending",
                "url": f"https://github.com/exemplo/repo{i}",
                # As métricas que mudam a cada seis horas:
                "signal": {"stars": estrelas + i, "forks": 981, "open_issues": 157},
                # E o carimbo ANINHADO que me escapou à segunda tentativa:
                "discovered_at": momento,
            }
            for i in range(n)
        ],
    }


def _artefacto(momento: str, *, estrelas: int = 12073, n: int = 14) -> dict:
    return {
        "type": "scout_report",
        "scan": _scan(momento, estrelas=estrelas, n=n),
        "proposals": [],
        "at": momento,
    }


def test_o_mesmo_scan_em_horas_diferentes_tem_a_mesma_assinatura():
    """`scanned_at` muda sempre; não pode fazer parte da identidade.

    Engano nº 1: a primeira versão fazia hash do `scan` inteiro. Nunca disparava.
    """
    a = _artefacto("2026-12-07T11:50:47+00:00")
    b = _artefacto("2026-12-07T12:17:53+00:00")
    assert BaseSquad._assinatura_do_artefacto(a) == BaseSquad._assinatura_do_artefacto(b)


def test_estrelas_a_mais_nao_fazem_um_scan_diferente():
    """12073 → 12088 estrelas em 12 min é o mesmo scan, não outro.

    Engano nº 2: a segunda versão filtrava carimbos só no TOPO do `scan`. O
    `discovered_at` está aninhado, e as estrelas mudam sempre. Nunca disparava.
    """
    a = _artefacto("2026-12-07T11:50:47+00:00", estrelas=12073)
    b = _artefacto("2026-12-07T12:02:34+00:00", estrelas=12088)
    assert BaseSquad._assinatura_do_artefacto(a) == BaseSquad._assinatura_do_artefacto(b)


def test_conjunto_de_oportunidades_different_e_outro_scan():
    """Se o ciclo viu outras oportunidades, é outro artefacto — não se colapsa."""
    a = _artefacto("2026-12-07T11:50:47+00:00", n=14)
    b = _artefacto("2026-12-07T11:50:47+00:00", n=3)
    assert BaseSquad._assinatura_do_artefacto(a) != BaseSquad._assinatura_do_artefacto(b)


def test_artefacto_sem_scan_nunca_e_deduplicado():
    """Um vídeo ou um relatório não tem `scan`; é único e não se toca."""
    assert BaseSquad._assinatura_do_artefacto({"type": "video", "at": "x"}) is None
    assert BaseSquad._assinatura_do_artefacto({"type": "x", "scan": "não é dict"}) is None


def test_sem_lista_de_oportunidades_a_assinatura_ignora_carimbos_aninhados():
    """O caminho de recurso também tem de resistir à deriva."""
    a = {"type": "relatorio", "scan": {"scanned_at": "1", "meta": {"criado_at": "2"}}}
    b = {"type": "relatorio", "scan": {"scanned_at": "9", "meta": {"criado_at": "9"}}}
    assert BaseSquad._assinatura_do_artefacto(a) == BaseSquad._assinatura_do_artefacto(b)


def test_aplicar_a_dedup_sobre_os_cinco_artefactos_reais_reduz_a_um():
    """O caso medido: cinco ciclos seguidos, o mesmo scan, 180 KB → 36 KB.

    Reproduz a sequência real, sem tocar no cofre nem na rede.
    """
    momentos = [
        "2026-12-07T11:50:47+00:00",
        "2026-12-07T12:02:34+00:00",
        "2026-12-07T12:08:11+00:00",
        "2026-12-07T12:12:32+00:00",
        "2026-12-07T12:17:53+00:00",
    ]
    artefactos = [
        _artefacto(m, estrelas=12073 + indice * 5) for indice, m in enumerate(momentos)
    ]
    antes = len(json.dumps(artefactos))

    guardados: list[dict] = []
    for artefacto in artefactos:
        assinatura = BaseSquad._assinatura_do_artefacto(artefacto)
        guardados = [
            g for g in guardados if BaseSquad._assinatura_do_artefacto(g) != assinatura
        ]
        guardados.append(artefacto)

    assert len(guardados) == 1
    assert len(json.dumps(guardados)) < antes / 4
    # O que fica é o MAIS RECENTE, não o primeiro.
    assert guardados[0]["at"] == momentos[-1]


def test_o_tecto_e_em_bytes_nao_em_contagem():
    """Quatro artefactos de 1 MB: entram quatro, os mais antigos saem."""
    gordos = [{"type": "x", "blob": "z" * 1_000_000, "n": i} for i in range(6)]
    mantidos = BaseSquad._cortar_por_bytes(gordos)
    assert len(mantidos) == 4
    assert [a["n"] for a in mantidos] == [2, 3, 4, 5]


def test_um_unico_artefacto_maior_que_o_tecto_e_mantido():
    """Perder o último ciclo por ser grande é pior do que o problema a resolver."""
    sozinho = [{"type": "x", "blob": "z" * 5_000_000, "n": 0}]
    assert BaseSquad._cortar_por_bytes(sozinho) == sozinho


def test_lista_vazia_continua_vazia():
    assert BaseSquad._cortar_por_bytes([]) == []

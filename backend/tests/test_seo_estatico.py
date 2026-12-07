"""Testes da camada de SEO estático.

O que se está a proteger: que o sitemap só contenha URLs que existem, que as
páginas de entrega (com o código da transacção no nome) não sejam indexadas, e
que o `.nojekyll` apareça — o Pages sem ele engole pastas com `_`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.squads.seo_estatico import (
    BASE_POR_OMISSAO,
    SeoEstatico,
    gerar_site_completo,
    url_de,
)


def _pagina(diretorio: Path, nome: str, *, titulo: str = "", desc: str = "", head: bool = True) -> Path:
    diretorio.mkdir(parents=True, exist_ok=True)
    partes = ["<html><head>"]
    if titulo:
        partes.append(f"<title>{titulo}</title>")
    if desc:
        partes.append(f'<meta name="description" content="{desc}">')
    if head:
        partes.append("</head>")
    partes.append("<body>conteúdo</body></html>")
    ficheiro = diretorio / nome
    ficheiro.write_text("".join(partes), encoding="utf-8")
    return ficheiro


# ------------------------------------------------------------------- url_de
def test_url_de_nao_duplica_barras():
    assert url_de("/store/a.html", "https://x.io/repo/") == "https://x.io/repo/store/a.html"
    assert url_de("store/a.html", "https://x.io/repo") == "https://x.io/repo/store/a.html"


# --------------------------------------------------------------- descoberta
def test_recolhe_titulo_descricao_e_prioridade(tmp_path: Path):
    _pagina(tmp_path, "index.html", titulo="Loja", desc="A loja da holding.")
    _pagina(tmp_path, "produto.html", titulo="E-book", desc="Um livro.")

    paginas = SeoEstatico("https://x.io/repo").recolher(tmp_path, url_prefixo="store")

    por_nome = {p.caminho.name: p for p in paginas}
    assert por_nome["index.html"].titulo == "Loja"
    assert por_nome["index.html"].descricao == "A loja da holding."
    assert por_nome["index.html"].prioridade == 1.0
    assert por_nome["produto.html"].prioridade == 0.6
    assert por_nome["produto.html"].url == "https://x.io/repo/store/produto.html"


def test_sem_titulo_usa_o_nome_do_ficheiro(tmp_path: Path):
    _pagina(tmp_path, "guia-de-precos.html")
    paginas = SeoEstatico("https://x.io").recolher(tmp_path)
    assert paginas[0].titulo == "guia de precos"


def test_paginas_de_entrega_ficam_de_fora(tmp_path: Path):
    _pagina(tmp_path, "index.html", titulo="Loja")
    _pagina(tmp_path / "entregas", "MP2406AB12CD.html", titulo="A sua compra")

    paginas = SeoEstatico("https://x.io").recolher(tmp_path, url_prefixo="store")

    assert [p.caminho.name for p in paginas] == ["index.html"]
    assert all("entregas" not in p.url for p in paginas)


def test_ficheiro_vazio_e_ignorado(tmp_path: Path):
    (tmp_path / "vazio.html").write_text("   ", encoding="utf-8")
    assert SeoEstatico("https://x.io").recolher(tmp_path) == []


def test_directorio_inexistente_devolve_lista_vazia(tmp_path: Path):
    assert SeoEstatico("https://x.io").recolher(tmp_path / "nao-existe") == []


def test_titulo_longo_e_cortado_em_fronteira_de_palavra(tmp_path: Path):
    _pagina(tmp_path, "a.html", titulo="palavra " * 30)
    paginas = SeoEstatico("https://x.io").recolher(tmp_path)
    assert len(paginas[0].titulo) <= 71
    assert paginas[0].titulo.endswith("…")
    assert "  " not in paginas[0].titulo


# ----------------------------------------------------------------- canónico
def test_remeda_canonical_em_quem_nao_tem(tmp_path: Path):
    ficheiro = _pagina(tmp_path, "a.html", titulo="A")
    seo = SeoEstatico("https://x.io/repo")
    paginas = seo.recolher(tmp_path)

    assert seo.remedar_canonicals(paginas) == 1
    assert '<link rel="canonical" href="https://x.io/repo/a.html">' in ficheiro.read_text(encoding="utf-8")


def test_nao_toca_em_quem_ja_tem_canonical(tmp_path: Path):
    (tmp_path / "a.html").write_text(
        '<html><head><link rel="canonical" href="https://outro.io/a">'
        "</head><body>x</body></html>",
        encoding="utf-8",
    )
    seo = SeoEstatico("https://x.io/repo")
    paginas = seo.recolher(tmp_path)

    assert paginas[0].tem_canonical is True
    assert seo.remedar_canonicals(paginas) == 0
    # O canónico de outra pessoa não é substituído: pode ser correcto (ex.: o
    # artigo foi publicado primeiro noutro sítio).
    assert "https://outro.io/a" in (tmp_path / "a.html").read_text(encoding="utf-8")


def test_html_sem_head_nao_e_alterado(tmp_path: Path):
    (tmp_path / "a.html").write_text("<html><body>partido</body></html>", encoding="utf-8")
    seo = SeoEstatico("https://x.io")
    paginas = seo.recolher(tmp_path)
    assert seo.remedar_canonicals(paginas) == 0


# ------------------------------------------------------------------ sitemap
def test_sitemap_valido_e_com_a_raiz_primeiro(tmp_path: Path):
    import xml.etree.ElementTree as ET

    _pagina(tmp_path, "index.html", titulo="Loja")
    seo = SeoEstatico("https://x.io/repo")
    relatorio = seo.gerar(tmp_path, url_prefixo="store")

    xml = (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    raiz = ET.fromstring(xml)  # falha se o XML estiver malformado
    nomes = [e.tag.split("}")[-1] for e in raiz.iter()]
    assert nomes[0] == "urlset"
    locs = [e.text for e in raiz.iter() if e.tag.endswith("loc")]
    assert locs[0] == "https://x.io/repo/"
    assert "https://x.io/repo/store/index.html" in locs
    assert relatorio.ok


def test_sitemap_nao_repete_urls(tmp_path: Path):
    _pagina(tmp_path, "index.html", titulo="Loja")
    seo = SeoEstatico("https://x.io")
    paginas = seo.recolher(tmp_path)
    xml = seo.sitemap_xml(paginas + paginas)
    assert xml.count("<loc>") == len(set(p.url for p in paginas)) + 1


def test_sitemap_sem_produtos_ainda_tem_a_raiz(tmp_path: Path):
    relatorio = SeoEstatico("https://x.io").gerar(tmp_path / "vazio")
    xml = (tmp_path / "vazio" / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://x.io/</loc>" in xml
    assert any("nenhuma página" in a for a in relatorio.avisos)


# ------------------------------------------------------------------- robots
def test_robots_bloqueia_entregas_e_aponta_o_sitemap(tmp_path: Path):
    SeoEstatico("https://x.io/repo").gerar(tmp_path)
    robots = (tmp_path / "robots.txt").read_text(encoding="utf-8")
    assert "Disallow: /store/entregas/" in robots
    assert "Sitemap: https://x.io/repo/sitemap.xml" in robots
    assert "User-agent: *" in robots


def test_nojekyll_e_escrito(tmp_path: Path):
    relatorio = SeoEstatico("https://x.io").gerar(tmp_path)
    assert (tmp_path / ".nojekyll").exists()
    assert ".nojekyll" in relatorio.escritos


# ------------------------------------------------------------------ avisos
def test_base_por_omissao_e_avisada(tmp_path: Path):
    # O valor por omissão do settings.py não é o Pages deste repositório
    # (é um projecto de outra pessoa). Gerar um sitemap a apontar para lá seria
    # entregar o nosso SEO a um estranho — tem de ser dito, não silenciado.
    relatorio = SeoEstatico(BASE_POR_OMISSAO).gerar(tmp_path)
    assert any("valor por omissão" in a for a in relatorio.avisos)


# ------------------------------------------------------------ site completo
def test_site_completo_põe_robots_na_raiz(tmp_path: Path):
    docs = tmp_path / "docs"
    _pagina(docs / "store", "index.html", titulo="Loja")
    _pagina(docs / "store", "produto.html", titulo="Produto")

    relatorio = gerar_site_completo(docs, "https://x.io/repo")

    assert (docs / "robots.txt").is_file()
    assert (docs / "sitemap.xml").is_file()
    assert (docs / ".nojekyll").is_file()
    assert (docs / "seo_relatorio.json").is_file()

    xml = (docs / "sitemap.xml").read_text(encoding="utf-8")
    assert "https://x.io/repo/store/index.html" in xml
    assert "https://x.io/repo/store/produto.html" in xml
    assert relatorio.corrigidos == 2

    dados = json.loads((docs / "seo_relatorio.json").read_text(encoding="utf-8"))
    assert dados["total_paginas"] == 2


def test_site_completo_sem_loja_diz_isso(tmp_path: Path):
    relatorio = gerar_site_completo(tmp_path / "docs", "https://x.io/repo")
    assert any("docs/store" in a for a in relatorio.avisos)
    assert (tmp_path / "docs" / "sitemap.xml").is_file()


def test_canonical_usa_o_prefixo_store(tmp_path: Path):
    docs = tmp_path / "docs"
    _pagina(docs / "store", "index.html", titulo="Loja")
    gerar_site_completo(docs, "https://x.io/repo")
    texto = (docs / "store" / "index.html").read_text(encoding="utf-8")
    # Sem o prefixo, o canónico seria https://x.io/repo/index.html — outro URL.
    assert '<link rel="canonical" href="https://x.io/repo/store/index.html">' in texto

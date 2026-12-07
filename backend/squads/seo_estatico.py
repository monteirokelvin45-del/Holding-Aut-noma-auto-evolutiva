"""Camada de SEO técnico para o site estático do GitHub Pages.

Porque existe: há meses que o `StorefrontPublisher` e o esquadrão de
infoprodutos escrevem HTML para `docs/`, e nada disso é indexável. Medido no
repositório: existe um `docs/store/index.html`, não existe `sitemap.xml`, não
existe `robots.txt`, e as páginas não têm `<link rel="canonical">`. Sem os três,
o Google encontra (quando encontra) um site sem estrutura, e a Pages responde
404 ao endereço que o backend anuncia.

O que este módulo faz, e só isto:

* varre um directório de HTML já gerado e recolhe título, descrição e URL
  canónico de cada página;
* escreve `sitemap.xml` (todas as páginas + a raiz), `robots.txt` (a apontar
  para o sitemap) e `.nojekyll` (sem ele o Pages passa o site pelo Jekyll, que
  ignora ficheiros e pastas que começam por `_`);
* corrige os HTML que não têm `<link rel="canonical">`, sem lhes tocar no resto.

O que **não** faz: inventar páginas. Se não houver produtos, o sitemap tem só
a raiz — um sitemap com URLs que não existem é pior que nenhum, porque ensina
o motor de busca a desconfiar do domínio todo.

Regra do projecto que se aplica aqui: nenhum URL é adivinhado. A base vem de
`settings.github_pages_base_url`, que é configuração, não palpite. E se ela
ainda apontar para o valor por omissão (`https://automaton-holding.github.io`,
que **não** é o endereço deste repositório), o módulo diz isso em voz alta em
vez de gerar um sitemap a apontar para o site de outra pessoa.
"""

from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

log = logging.getLogger(__name__)

# O endereço por omissão do `settings.py`. Não corresponde a este repositório:
# o Pages deste repo vive em `monteirokelvin45-del.github.io/Holding-.../`.
BASE_POR_OMISSAO = "https://automaton-holding.github.io"

# Pastas que nunca entram no sitemap: são páginas de entrega (só servem a quem
# comprou e têm o código da transacção no nome) e não devem ser indexadas.
PASTAS_PRIVADAS = ("entregas",)


@dataclass
class Pagina:
    """Uma página HTML encontrada no site."""

    caminho: Path
    url: str
    titulo: str
    descricao: str
    prioridade: float = 0.5
    tem_canonical: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "titulo": self.titulo,
            "descricao": self.descricao,
            "prioridade": self.prioridade,
            "canonical": self.tem_canonical,
            "ficheiro": str(self.caminho.name),
        }


@dataclass
class Relatorio:
    base: str
    paginas: List[Pagina] = field(default_factory=list)
    escritos: List[str] = field(default_factory=list)
    avisos: List[str] = field(default_factory=list)
    corrigidos: int = 0

    @property
    def ok(self) -> bool:
        return bool(self.paginas)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "base": self.base,
            "paginas": [p.to_dict() for p in self.paginas],
            "total_paginas": len(self.paginas),
            "escritos": self.escritos,
            "corrigidos": self.corrigidos,
            "avisos": self.avisos,
        }


def _ler(ficheiro: Path) -> str:
    try:
        return ficheiro.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:  # pragma: no cover - disco cheio, permissões
        log.warning("não consegui ler %s: %s", ficheiro, exc)
        return ""


_TITULO = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_META_DESC = re.compile(
    r'<meta[^>]+name=["\']description["\'][^>]*content=["\'](.*?)["\']',
    re.IGNORECASE | re.DOTALL,
)
_CANONICAL = re.compile(r'<link[^>]+rel=["\']canonical["\']', re.IGNORECASE)


def _limpar(texto: str, limite: int) -> str:
    """Texto de uma linha, sem tags, cortado em fronteira de palavra."""
    sem_tags = re.sub(r"<[^>]+>", " ", texto)
    junto = re.sub(r"\s+", " ", html.unescape(sem_tags)).strip()
    if len(junto) <= limite:
        return junto
    cortado = junto[:limite].rsplit(" ", 1)[0]
    return cortado.rstrip(" ,.;:—-") + "…"


def url_de(caminho_relativo: str, base: str) -> str:
    """Constrói o URL absoluto de uma página a partir do caminho no site."""
    base_limpa = base.rstrip("/")
    relativo = caminho_relativo.lstrip("./").replace("\\", "/")
    return f"{base_limpa}/{relativo}"


class SeoEstatico:
    """Gera sitemap/robots e remenda canónicos num site estático."""

    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")

    # ------------------------------------------------------------ descoberta
    def recolher(self, site_dir: Path, url_prefixo: str = "") -> List[Pagina]:
        """Varre o directório e devolve as páginas indexáveis.

        ``url_prefixo`` é o caminho no URL (ex.: ``store`` quando o directório
        é ``docs/store``). É passado explicitamente em vez de derivado do nome
        da pasta porque o `StorefrontPublisher` aceita qualquer ``base_dir``
        nos testes, e adivinhar o prefixo a partir de um `tmp_path` daria URLs
        como ``/tmp/pytest-123/store/``.
        """
        paginas: List[Pagina] = []
        if not site_dir.is_dir():
            return paginas
        for ficheiro in sorted(site_dir.rglob("*.html")):
            relativo = ficheiro.relative_to(site_dir).as_posix()
            if any(parte in PASTAS_PRIVADAS for parte in relativo.split("/")):
                log.info("a ignorar página de entrega: %s", relativo)
                continue
            texto = _ler(ficheiro)
            if not texto.strip():
                continue
            titulo_m = _TITULO.search(texto)
            desc_m = _META_DESC.search(texto)
            titulo = _limpar(titulo_m.group(1), 70) if titulo_m else ""
            # O nome do ficheiro é o que sobra quando não há <title>: é feio,
            # mas é verdade, e um sitemap precisa de alguma etiqueta.
            if not titulo:
                titulo = ficheiro.stem.replace("-", " ")[:70]
            descricao = _limpar(desc_m.group(1), 160) if desc_m else ""
            no_url = f"{url_prefixo}/{relativo}" if url_prefixo else relativo
            indice = relativo in {"index.html"} or relativo.endswith("/index.html")
            paginas.append(
                Pagina(
                    caminho=ficheiro,
                    url=url_de(no_url, self.base),
                    titulo=titulo,
                    descricao=descricao,
                    prioridade=1.0 if indice else 0.6,
                    tem_canonical=bool(_CANONICAL.search(texto)),
                )
            )
        return paginas

    # --------------------------------------------------------------- canónico
    def remedar_canonicals(self, paginas: List[Pagina]) -> int:
        """Acrescenta `<link rel="canonical">` a quem não tem.

        Insere antes de `</head>`. Se a página não tiver `</head>` (HTML
        quebrado), não se mexe — inventar um `<head>` a meio de um documento
        partido só piora.
        """
        corrigidos = 0
        for pagina in paginas:
            if pagina.tem_canonical:
                continue
            texto = _ler(pagina.caminho)
            if "</head>" not in texto:
                continue
            tag = f'<link rel="canonical" href="{html.escape(pagina.url)}">'
            novo = texto.replace("</head>", f"  {tag}\n</head>", 1)
            try:
                pagina.caminho.write_text(novo, encoding="utf-8")
                pagina.tem_canonical = True
                corrigidos += 1
            except OSError as exc:  # pragma: no cover
                log.warning("não consegui escrever %s: %s", pagina.caminho, exc)
        return corrigidos

    # ----------------------------------------------------------------- saída
    def sitemap_xml(self, paginas: List[Pagina]) -> str:
        """XML do sitemap, com a raiz do site à cabeça.

        A raiz entra sempre: é a única URL que existe por construção quando o
        Pages está ligado (a página do directório), e um sitemap sem entrada
        nenhuma é inválido para o protocolo.
        """
        linhas = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
            "  <url>",
            f"    <loc>{xml_escape(self.base + '/')}</loc>",
            "    <priority>1.0</priority>",
            "  </url>",
        ]
        vistos = {self.base + "/"}
        for pagina in paginas:
            if pagina.url in vistos:
                continue
            vistos.add(pagina.url)
            linhas.append("  <url>")
            linhas.append(f"    <loc>{xml_escape(pagina.url)}</loc>")
            linhas.append(f"    <priority>{pagina.prioridade:.1f}</priority>")
            # Nada de <news:title> nem de outros campos fora do protocolo: um
            # namespace não declarado torna o XML inválido para os validadores
            # do Google, e o sitemap inteiro é descartado por um detalhe.
            linhas.append("  </url>")
        linhas.append("</urlset>")
        return "\n".join(linhas) + "\n"

    def robots_txt(self) -> str:
        return (
            "User-agent: *\n"
            "Allow: /\n"
            # Páginas de entrega: têm o código da transacção no nome e só
            # interessam a quem comprou. Indexá-las expunha os códigos.
            "Disallow: /store/entregas/\n"
            "\n"
            f"Sitemap: {self.base}/sitemap.xml\n"
        )

    # ------------------------------------------------------------------ tudo
    def gerar(
        self,
        site_dir: Path,
        url_prefixo: str = "",
        escrever_robots: bool = True,
    ) -> Relatorio:
        """Recolhe, remenda e escreve. Devolve o que fez, não o que esperava."""
        relatorio = Relatorio(base=self.base)

        if self.base == BASE_POR_OMISSAO:
            relatorio.avisos.append(
                "GITHUB_PAGES_BASE_URL ainda é o valor por omissão "
                f"({BASE_POR_OMISSAO}), que NÃO é o endereço deste repositório. "
                "O sitemap aponta para o site de outra pessoa. Definir a "
                "variável com o endereço real do Pages."
            )

        relatorio.paginas = self.recolher(site_dir, url_prefixo)
        if not relatorio.paginas:
            relatorio.avisos.append(
                f"nenhuma página HTML em {site_dir}; só a raiz vai no sitemap"
            )

        relatorio.corrigidos = self.remedar_canonicals(relatorio.paginas)

        site_dir.mkdir(parents=True, exist_ok=True)
        try:
            (site_dir / "sitemap.xml").write_text(
                self.sitemap_xml(relatorio.paginas), encoding="utf-8"
            )
            relatorio.escritos.append("sitemap.xml")
            if escrever_robots:
                # O robots.txt fica na RAIZ do site, que é o directório pai
                # quando o site está em docs/store. Escreve-se nos dois sítios?
                # Não: o protocolo só lê o da raiz, e ter dois a divergir é
                # pior que um. Quem chama decide (ver `gerar_site_completo`).
                (site_dir / "robots.txt").write_text(
                    self.robots_txt(), encoding="utf-8"
                )
                relatorio.escritos.append("robots.txt")
            # .nojekyll: sem isto o Pages passa tudo por Jekyll, que ignora
            # ficheiros e pastas que começam por `_`.
            (site_dir / ".nojekyll").write_text("", encoding="utf-8")
            relatorio.escritos.append(".nojekyll")
        except OSError as exc:  # pragma: no cover
            relatorio.avisos.append(f"falhou a escrita: {exc}")

        return relatorio


def gerar_site_completo(
    docs_dir: Path,
    base_url: str,
    incluir_loja: bool = True,
) -> Relatorio:
    """Gera o SEO de todo o site que o Pages serve, a partir de ``docs/``.

    Porque não só a loja: o endereço que o backend anuncia é a raiz do Pages.
    Se o `robots.txt` ficar em `docs/store/`, ninguém o lê. Aqui o
    `robots.txt`, o `.nojekyll` e o `sitemap.xml` ficam na raiz de `docs/`, e o
    sitemap inclui as páginas de `docs/store/` com o prefixo `store/`.
    """
    seo = SeoEstatico(base_url)
    relatorio = Relatorio(base=seo.base)

    if seo.base == BASE_POR_OMISSAO:
        relatorio.avisos.append(
            "GITHUB_PAGES_BASE_URL ainda é o valor por omissão "
            f"({BASE_POR_OMISSAO}), que NÃO é o endereço deste repositório. "
            "O sitemap apontaria para o site de outra pessoa."
        )

    loja = docs_dir / "store"
    if incluir_loja and loja.is_dir():
        paginas_loja = seo.recolher(loja, url_prefixo="store")
        relatorio.corrigidos += seo.remedar_canonicals(paginas_loja)
        relatorio.paginas.extend(paginas_loja)
    elif incluir_loja:
        relatorio.avisos.append("não há docs/store/ — a loja ainda não foi publicada")

    docs_dir.mkdir(parents=True, exist_ok=True)
    try:
        (docs_dir / "sitemap.xml").write_text(
            seo.sitemap_xml(relatorio.paginas), encoding="utf-8"
        )
        (docs_dir / "robots.txt").write_text(seo.robots_txt(), encoding="utf-8")
        (docs_dir / ".nojekyll").write_text("", encoding="utf-8")
        relatorio.escritos.extend(["sitemap.xml", "robots.txt", ".nojekyll"])
        (docs_dir / "seo_relatorio.json").write_text(
            json.dumps(relatorio.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        relatorio.escritos.append("seo_relatorio.json")
    except OSError as exc:  # pragma: no cover
        relatorio.avisos.append(f"falhou a escrita: {exc}")

    return relatorio



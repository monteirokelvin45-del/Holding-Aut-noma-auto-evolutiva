"""Pipeline offline-first de construção e deploy de site SEO (custo zero).

Gera um site estático completo (index.html com meta tags SEO + OpenGraph +
JSON-LD, sitemap.xml e robots.txt) a partir do payload do job SEO_SITE_BUILD e,
quando há credenciais GitHub, publica no GitHub Pages (branch gh-pages) via
Contents API. Sem rede/credenciais, o site fica como artefato local determinístico.

Formato do payload (JSON):
{
  "business": "AI Automaton Corp",
  "tagline": "Automação de negócios com IA em Moçambique",
  "locale": "pt-MZ",
  "keywords": ["automação", "IA", "Moçambique"],
  "sections": [{"heading": "Serviços", "body": "..."}, ...],
  "base_url": "https://example.github.io/site",   # opcional (para sitemap)
  "deploy": true                                    # opcional; requer token GitHub
}
"""

from __future__ import annotations

import base64
import html
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

__all__ = [
    "SEOSiteBuildError",
    "SiteSection",
    "build_seo_site",
    "deploy_to_github_pages",
    "run_seo_deploy",
]

_SLUG_PATTERN = re.compile(r"[^a-z0-9]+")


class SEOSiteBuildError(Exception):
    """Falha na construção/deploys do site SEO."""


@dataclass
class SiteSection:
    """Seção de conteúdo do site SEO."""

    heading: str
    body: str

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SiteSection":
        if not isinstance(data, dict):
            raise SEOSiteBuildError(f"Seção inválida (esperado objeto JSON): {data!r}")
        heading = str(data.get("heading", "")).strip()
        body = str(data.get("body", "")).strip()
        if not heading or not body:
            raise SEOSiteBuildError("Cada seção precisa de 'heading' e 'body' não vazios.")
        return cls(heading=heading, body=body)


def _slugify(text: str) -> str:
    return _SLUG_PATTERN.sub("-", text.lower()).strip("-") or "page"


def _render_index(payload: Dict[str, Any], sections: List[SiteSection]) -> str:
    business = html.escape(str(payload.get("business", "AI Automaton Corp")))
    tagline = html.escape(str(payload.get("tagline", "Automação autônoma de negócios")))
    locale = html.escape(str(payload.get("locale", "pt-MZ")))
    keywords = [html.escape(str(k)) for k in payload.get("keywords", [])]
    base_url = html.escape(str(payload.get("base_url", "")))

    sections_html = "\n".join(
        f'    <section id="{_slugify(section.heading)}">\n'
        f"      <h2>{html.escape(section.heading)}</h2>\n"
        f"      <p>{html.escape(section.body)}</p>\n"
        f"    </section>"
        for section in sections
    )
    keywords_meta = ", ".join(keywords)
    json_ld = {
        "@context": "https://schema.org",
        "@type": "Organization",
        "name": payload.get("business", "AI Automaton Corp"),
        "description": payload.get("tagline", ""),
        "url": payload.get("base_url", ""),
        "address": {"@type": "PostalAddress", "addressCountry": "MZ", "addressLocality": "Maputo"},
    }
    canonical = f'<link rel="canonical" href="{base_url}/">' if base_url else ""

    return f"""<!DOCTYPE html>
<html lang="{locale}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{business} - {tagline}</title>
  <meta name="description" content="{tagline}">
  <meta name="keywords" content="{keywords_meta}">
  <meta property="og:title" content="{business} - {tagline}">
  <meta property="og:description" content="{tagline}">
  <meta property="og:type" content="website">
  <meta property="og:locale" content="{locale.replace('-', '_')}">
  {canonical}
  <script type="application/ld+json">{json.dumps(json_ld, ensure_ascii=False)}</script>
  <style>
    :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
    body {{ margin: 0 auto; max-width: 52rem; padding: 2rem 1.25rem; line-height: 1.65; }}
    header {{ border-bottom: 1px solid currentColor; margin-bottom: 2rem; padding-bottom: 1rem; }}
    section {{ margin-bottom: 2rem; }}
    footer {{ border-top: 1px solid currentColor; margin-top: 3rem; padding-top: 1rem; opacity: 0.75; }}
  </style>
</head>
<body>
  <header>
    <h1>{business}</h1>
    <p>{tagline}</p>
  </header>
  <main>
{sections_html}
  </main>
  <footer>
    <p>{business} - Maputo, Moçambique - Gerado pela Automaton Cloud (US$ 0.00/mês)</p>
  </footer>
</body>
</html>
"""


def _render_sitemap(base_url: str, sections: List[SiteSection]) -> str:
    root = base_url.rstrip("/")
    urls = [f"{root}/"] + [f"{root}/#{_slugify(section.heading)}" for section in sections]
    entries = "\n".join(
        f"  <url><loc>{html.escape(url)}</loc></url>" for url in urls
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{entries}\n"
        "</urlset>\n"
    )


def _render_robots(base_url: str) -> str:
    root = base_url.rstrip("/")
    sitemap_line = f"Sitemap: {root}/sitemap.xml\n" if root else ""
    return f"User-agent: *\nAllow: /\n{sitemap_line}"


def build_seo_site(payload: Dict[str, Any], out_dir: str | Path) -> Dict[str, Any]:
    """Constrói o site estático completo e devolve o manifesto de artefato."""
    if not payload.get("business"):
        raise SEOSiteBuildError("Payload sem 'business' (nome da empresa/site).")
    sections = [SiteSection.from_dict(item) for item in payload.get("sections", [])]
    if not sections:
        raise SEOSiteBuildError("Payload sem 'sections' (lista de seções de conteúdo).")

    site_dir = Path(out_dir) / "site"
    site_dir.mkdir(parents=True, exist_ok=True)
    base_url = str(payload.get("base_url", ""))

    files = {
        "index.html": _render_index(payload, sections),
        "sitemap.xml": _render_sitemap(base_url, sections),
        "robots.txt": _render_robots(base_url),
    }
    for name, content in files.items():
        (site_dir / name).write_text(content, encoding="utf-8")

    manifest = {
        "pipeline": "seo_deploy_pipeline",
        "site_dir": str(site_dir),
        "files": sorted(files.keys()),
        "sections": len(sections),
        "base_url": base_url,
    }
    (Path(out_dir) / "artifact_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return manifest


def deploy_to_github_pages(
    site_dir: str | Path,
    token: Optional[str],
    owner: Optional[str],
    repo: Optional[str],
    branch: str = "gh-pages",
    api_base: str = "https://api.github.com",
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Publica o site no GitHub Pages via Contents API (branch gh-pages)."""
    if not (token and owner and repo):
        return {
            "deployed": False,
            "reason": "Credenciais GitHub ausentes; site mantido como artefato local (offline-first).",
        }

    site = Path(site_dir)
    published: List[str] = []
    for file_path in sorted(site.rglob("*")):
        if not file_path.is_file():
            continue
        relative = file_path.relative_to(site).as_posix()
        content_b64 = base64.b64encode(file_path.read_bytes()).decode("ascii")
        url = f"{api_base}/repos/{owner}/{repo}/contents/{relative}?ref={branch}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        existing_sha: Optional[str] = None
        try:
            request = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                existing_sha = json.loads(response.read().decode("utf-8")).get("sha")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise SEOSiteBuildError(
                    f"Falha ao consultar {relative} no GitHub (HTTP {exc.code})."
                ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SEOSiteBuildError(f"Sem conectividade com o GitHub: {exc}") from exc

        body: Dict[str, Any] = {
            "message": f"automaton-seo: publish {relative}",
            "content": content_b64,
            "branch": branch,
        }
        if existing_sha:
            body["sha"] = existing_sha
        put_url = f"{api_base}/repos/{owner}/{repo}/contents/{relative}"
        try:
            request = urllib.request.Request(
                put_url,
                data=json.dumps(body).encode("utf-8"),
                headers=headers,
                method="PUT",
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                response.read()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SEOSiteBuildError(f"Falha ao publicar {relative}: {exc}") from exc
        published.append(relative)

    return {
        "deployed": True,
        "branch": branch,
        "files": published,
        "pages_url": f"https://{owner}.github.io/{repo}/",
    }


def run_seo_deploy(payload: Dict[str, Any], out_dir: str | Path, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Pipeline completo: build do site + deploy opcional no GitHub Pages."""
    import os

    environment = env if env is not None else dict(os.environ)
    manifest = build_seo_site(payload, out_dir)
    if not payload.get("deploy", False):
        manifest["deploy"] = {"deployed": False, "reason": "deploy=false no payload."}
        return manifest

    result = deploy_to_github_pages(
        site_dir=manifest["site_dir"],
        token=environment.get("AUTOMATON_GITHUB_TOKEN") or environment.get("GITHUB_TOKEN"),
        owner=environment.get("AUTOMATON_GITHUB_OWNER"),
        repo=environment.get("AUTOMATON_GITHUB_REPO"),
    )
    manifest["deploy"] = result
    return manifest

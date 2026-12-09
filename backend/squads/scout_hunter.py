"""Esquadrão Scout: caça 24/7 brechas lucrativas e pontua-as com honestidade.

Fontes integradas (todas gratuitas e sem chave):
  * **GitHub Trending** — repositórios em alta nas últimas 24h.
  * **Reddit** — JSON público de ``r/SideProject``, ``r/Entrepreneur`` e
    ``r/PassiveIncome`` (respeitando o User-Agent identificável e o rate limit).

Fontes registadas mas **desactivadas por falta de endpoint público estável**
(TikTok Creative Center, Gumroad Discover, AppSumo, YouTube Trending): o Scout
reporta-as como ``skipped`` com a razão, em vez de inventar dados. Quando o
utilizador configura ``CRAWL4AI_ENABLED``/``GPT_RESEARCHER_ENABLED`` ou chaves
oficiais, os adaptadores passam a ser usados.

Cada oportunidade recebe um *score de demanda* determinístico (0-100) baseado em
sinais observáveis (estrelas/upvotes/comentários/recência) e é cruzada com o
cemitério de negócios. As melhores são convertidas em propostas de smoke test —
nunca em produção directa.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ..config.settings import settings
from ..core.clock import parse_iso, utcnow, utcnow_iso
from ..core.idioma import e_ingles
from ..core.llm_router import LLMRequest, llm_router
from ..core.logger import get_logger
from ..core.security_guard import prompt_shield
from ..core.shared_memory import shared_memory
from ..core import harness
from . import portoes, preco_mercado
from .research_backends import research_backends
from .squad_base import BaseSquad, SquadRunResult

log = get_logger("squads.scout")


def _preco_final(tipo: str, sugerido: float) -> Optional[float]:
    """Preço final: mercado se houver, senão a sugestão do modelo."""
    resultado = _decidir_preco(tipo, sugerido)
    valor = resultado.get("preco_usd")
    return round(float(valor), 2) if valor is not None else None


def _origem_do_preco(tipo: str, sugerido: float) -> str:
    return str(_decidir_preco(tipo, sugerido).get("origem") or "desconhecido")


def _decidir_preco(tipo: str, sugerido: float) -> Dict[str, Any]:
    try:
        return preco_mercado.decidir(tipo, preco_sugerido_pelo_llm=sugerido)
    except Exception as exc:
        log.warning("preço de mercado indisponível para %s: %s", tipo, exc)
        return {"preco_usd": None, "origem": "erro"}


def _preco_do_tipo(tipo: str) -> Tuple[Optional[float], str]:
    """Preço de mercado para este tipo de esquadrão, e a sua origem.

    Devolve `(None, "desconhecido")` quando não há amostras — e é isso que
    se quer. Um preço `None` obriga quem lê a decidir; uma constante
    `19.0` deixa passar sem decidir. Foi assim que a holding durante meses
    anunciou um preço que nunca olhou para o mercado.
    """
    try:
        decisao = preco_mercado.decidir(tipo)
        return decisao.get("preco_usd"), str(decisao.get("origem") or "desconhecido")
    except Exception as exc:  # nunca deixar o preço partir a varredura
        log.warning("preço de mercado indisponível para %s: %s", tipo, exc)
        return None, "erro"

HTTP_TIMEOUT = 25
SOURCE_LABELS = {
    "github_trending": "GitHub Trending",
    "reddit_sideproject": "Reddit r/SideProject",
    "reddit_entrepreneur": "Reddit r/Entrepreneur",
    "reddit_passiveincome": "Reddit r/PassiveIncome",
    "gumroad": "Gumroad Discover",
    "appsumo": "AppSumo",
    "youtube_trending": "YouTube Trending",
    "tiktok_creative": "TikTok Creative Center",
}

#: Marcas de que um alvo é trabalho para programadores, não um produto para
#: o mercado desta holding.
#:
#: Medido em produção (2026-12-08): as duas campanhas de validação em curso
#: chamavam-se «Versão paga/prática de: [BOUNTY $200] WORKFLOW: n8n + Claude
#: Code» e «[BOUNTY $150] AGENT: Claude Code sub-agent…». Isto é um *pedido
#: de trabalho* num fórum de developers — não é uma oportunidade para lojas
#: de Maputo nem para quem procura um guia de tesouraria. Vender isso exigiria
#: um cliente que fosse ele próprio programador, e o produto que a holding
#: sabe fazer (vídeo, guia, template) não serve esse cliente.
#:
#: Um alvo marcado aqui não vira campanha: é descartado com o motivo escrito.
#: Descartar é melhor do que produzir para um mercado que não existe.
ALVO_DE_PROGRAMADOR = (
    "bounty", "[bounty", "$bounty", "pull request", "[pr]", "open source",
    "open-source", "kubernetes", "docker", "terraform", "rust crate",
    "npm package", "cli tool", "sdk", "api wrapper", "sub-agent", "subagent",
    "claude code", "codex", "copilot", "llm agent framework",
)

SUBREDDITS = {
    "reddit_sideproject": "SideProject",
    "reddit_entrepreneur": "Entrepreneur",
    "reddit_passiveincome": "PassiveIncome",
}

# Fontes sem endpoint público estável: exigem chave/API oficial ou Crawl4AI.
#: Fontes que existem na configuração e **não têm implementação**. Não são
#: «requerem ferramenta»: exigem código que nunca foi escrito. A distinção
#: importa porque a mensagem anterior mandava instalar Crawl4AI — e instalar
#: 1 GB de Playwright não cria um `_fetch_gumroad` que não existe.
SOURCES_SEM_IMPLEMENTACAO = {"gumroad", "appsumo", "youtube_trending", "tiktok_creative"}
#: Nome antigo, mantido para não partir importadores externos.
SOURCES_REQUIRING_TOOLING = SOURCES_SEM_IMPLEMENTACAO


def _http_get_json(url: str, headers: Optional[Dict[str, str]] = None,
                   timeout: int = HTTP_TIMEOUT) -> Tuple[int, Any]:
    request = urllib.request.Request(url, method="GET")
    request.add_header("Accept", "application/json")
    request.add_header("User-Agent", settings.scout_user_agent)
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(body) if body.strip() else None
    except urllib.error.HTTPError as exc:
        log.info("Scout: HTTP %s em %s", exc.code, url.split("?")[0])
        return exc.code, None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        log.info("Scout: falha de rede em %s (%s)", url.split("?")[0], exc)
        return 0, None


def _http_get_text(url: str, timeout: int = HTTP_TIMEOUT) -> Tuple[int, str]:
    request = urllib.request.Request(url, method="GET")
    request.add_header("User-Agent", settings.scout_user_agent)
    request.add_header("Accept", "text/html")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, ""


@dataclass
class ScoutOpportunity:
    id: str
    source: str
    title: str
    url: str
    signal: Dict[str, Any]
    niche: str
    demand_score: float
    squad_type: str
    rationale: str
    cemetery_status: str = "clear"  # clear | risky | blocked
    cemetery_similarity: float = 0.0
    discovered_at: str = field(default_factory=utcnow_iso)
    raw_excerpt: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _first_int(text: str, pattern: str) -> int:
    """Primeiro número inteiro que casa com ``pattern`` (0 se não houver).

    Aceita separadores de milhar ("1,234" ou "1.234") e devolve sempre ``int``.
    """
    match = re.search(pattern, text or "", flags=re.IGNORECASE)
    if not match:
        return 0
    digits = re.sub(r"[^0-9]", "", match.group(1))
    return int(digits) if digits else 0


def _slug_words(text: str, limit: int = 5) -> str:
    """Núcleo temático de um título, em minúsculas e sem pontuação."""
    stop = {
        "the", "and", "for", "with", "from", "this", "that", "uma", "para",
        "com", "dos", "das", "nas", "nos", "por", "que", "como", "mais",
    }
    words = [w for w in re.findall(r"[\wÀ-ÿ]+", (text or "").lower()) if len(w) > 3]
    return " ".join([w for w in words if w not in stop][:limit])


class ScoutHunter(BaseSquad):
    """Agente Caçador: descobre, pontua e filtra oportunidades."""

    squad_type = "scout"
    squad_name = "Agente Scout"
    owner_agent = "scout_hunter"
    requires_validation = False
    content_type = "copy"

    # --------------------------------------------------------------- fontes
    def _fetch_github_trending(self, limit: int = 8) -> List[ScoutOpportunity]:
        """Repositórios criados nos últimos 30 dias ordenados por estrelas."""
        since = (utcnow().replace(microsecond=0)).date().fromordinal(
            utcnow().date().toordinal() - 30
        ).isoformat()
        url = (
            "https://api.github.com/search/repositories?q="
            + urllib.parse.quote(f"created:>{since} stars:>25")
            + "&sort=stars&order=desc&per_page="
            + str(limit)
        )
        headers = {"Accept": "application/vnd.github+json"}
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        status, payload = _http_get_json(url, headers=headers)
        if status != 200 or not isinstance(payload, dict):
            return []
        opportunities: List[ScoutOpportunity] = []
        for repo in payload.get("items", []) or []:
            stars = int(repo.get("stargazers_count", 0) or 0)
            forks = int(repo.get("forks_count", 0) or 0)
            issues = int(repo.get("open_issues_count", 0) or 0)
            description = sanitize(repo.get("description") or "")
            name = str(repo.get("full_name", ""))
            license_info = (repo.get("license") or {}).get("spdx_id", "NOASSERTION")
            score = self._score_demand(
                primary=stars,
                secondary=forks,
                engagement=issues,
                age_days=self._age_days(repo.get("created_at")),
            )
            opportunities.append(
                ScoutOpportunity(
                    id=self.stable_id("opp", "github", name),
                    source="github_trending",
                    title=f"{name}: {description[:120] or 'repositório em alta'}",
                    url=str(repo.get("html_url", "")),
                    signal={
                        "stars": stars,
                        "forks": forks,
                        "open_issues": issues,
                        "license": license_info,
                        "created_at": repo.get("created_at"),
                    },
                    niche=self._guess_niche(f"{name} {description}"),
                    demand_score=score,
                    squad_type="micro_saas_dev",
                    rationale=(
                        f"{stars} estrelas e {forks} forks em poucos dias indicam "
                        "dor real; oportunidade de empacotar como micro-SaaS."
                    ),
                    raw_excerpt=description[:400],
                )
            )
        return opportunities

    def _fetch_github_bounties(self, limit: int = 10) -> List[ScoutOpportunity]:
        """Issues com recompensa declarada — pagamento explícito, não inferido.

        Cada oportunidade carrega `valor_declarado_usd` e `proveniencia_valor`,
        para o portão 1 (dor / gasto existente) ter um facto e para quem decidir
        avançar saber que o valor foi *lido de um texto*, não confirmado.
        """
        from .fonte_bounties import pagar_por_trabalho

        resultado = pagar_por_trabalho(limite=max(limit, 10))
        if not resultado.get("ok"):
            log.info("Scout: bounties indisponíveis (%s)", resultado.get("motivo"))
            return []

        oportunidades: List[ScoutOpportunity] = []
        for item in resultado["itens"]:
            texto = f"{item['titulo']} {item['repo']}"
            valor = float(item["valor_declarado_usd"])
            oportunidades.append(
                ScoutOpportunity(
                    id=self.stable_id("opp", "bounty", item["url"]),
                    source="github_bounties",
                    title=item["titulo"],
                    url=item["url"],
                    signal={
                        "valor_declarado_usd": valor,
                        "proveniencia_valor": item["proveniencia_valor"],
                        "comentarios": item["comentarios"],
                        "repo": item["repo"],
                        "created_at": item["criado_em"],
                        "license": "n/a",
                    },
                    niche=self._guess_niche(texto),
                    demand_score=self._score_demand(
                        primary=int(valor),
                        secondary=int(item["comentarios"]),
                        engagement=int(item["comentarios"]),
                        age_days=self._age_days(item["criado_em"]),
                    ),
                    squad_type=self._guess_squad(texto),
                    rationale=(
                        f"recompensa declarada de ${valor:,.0f} em {item['repo']}; "
                        f"valor de {item['proveniencia_valor']}, a confirmar no "
                        "repositório antes de avançar"
                    ),
                    raw_excerpt=item["titulo"][:200],
                )
            )
        return oportunidades

    def _fetch_reddit(self, source_key: str, limit: int = 10) -> List[ScoutOpportunity]:
        subreddit = SUBREDDITS.get(source_key)
        if not subreddit:
            return []
        url = (
            f"https://www.reddit.com/r/{subreddit}/hot.json?limit={limit}&raw_json=1"
        )
        status, payload = _http_get_json(url)
        if status != 200 or not isinstance(payload, dict):
            return []
        children = ((payload.get("data") or {}).get("children") or [])
        opportunities: List[ScoutOpportunity] = []
        for child in children[:limit]:
            data = child.get("data") or {}
            title = sanitize(str(data.get("title", "")))[:240]
            if not title:
                continue
            ups = int(data.get("ups", 0) or 0)
            comments = int(data.get("num_comments", 0) or 0)
            age_days = self._age_hours(data.get("created_utc")) / 24.0
            score = self._score_demand(
                primary=ups, secondary=comments, engagement=comments, age_days=age_days
            )
            opportunities.append(
                ScoutOpportunity(
                    id=self.stable_id("opp", source_key, data.get("id", title)),
                    source=source_key,
                    title=title,
                    url="https://www.reddit.com" + str(data.get("permalink", "")),
                    signal={
                        "upvotes": ups,
                        "comments": comments,
                        "subreddit": subreddit,
                        "created_utc": data.get("created_utc"),
                    },
                    niche=self._guess_niche(title),
                    demand_score=score,
                    squad_type=self._guess_squad(title),
                    rationale=(
                        f"{ups} upvotes / {comments} comentários em r/{subreddit}: "
                        "sinal de dor ou de vontade de pagar."
                    ),
                    raw_excerpt=sanitize(str(data.get("selftext", "")))[:600],
                )
            )
        return opportunities

    # -------------------------------------------------------------- scoring
    @staticmethod
    def _age_hours(created_utc: Any) -> float:
        try:
            return max(
                0.0,
                (utcnow().timestamp() - float(created_utc)) / 3600.0,
            )
        except (TypeError, ValueError):
            return 72.0

    @staticmethod
    def _age_days(iso_value: Any) -> float:
        moment = parse_iso(str(iso_value)) if iso_value else None
        if moment is None:
            return 30.0
        return max(0.0, (utcnow() - moment).total_seconds() / 86400.0)

    @staticmethod
    def _score_demand(
        *, primary: int, secondary: int, engagement: int, age_days: float
    ) -> float:
        """Pontuação 0-100: magnitude do sinal com decaimento temporal."""
        import math

        magnitude = math.log10(1 + max(0, primary)) * 22.0
        secondary_bonus = math.log10(1 + max(0, secondary)) * 12.0
        engagement_bonus = math.log10(1 + max(0, engagement)) * 10.0
        freshness = max(0.15, 1.0 - min(1.0, max(0.0, age_days) / 30.0))
        raw = (magnitude + secondary_bonus + engagement_bonus) * freshness
        return round(max(0.0, min(100.0, raw)), 2)

    @staticmethod
    def _guess_niche(text: str) -> str:
        lowered = (text or "").lower()
        mapping = {
            "financ": "finanças",
            "money": "finanças",
            "invest": "investimentos",
            "crypto": "cripto",
            "fitness": "fitness",
            "health": "saúde",
            "kids": "infantil educativo",
            "education": "educação",
            "cook": "culinária",
            "recipe": "culinária",
            "travel": "viagens",
            "ai": "inteligência artificial",
            "gpt": "inteligência artificial",
            "saas": "software B2B",
            "crm": "software B2B",
            "invoice": "software B2B",
            "fleet": "logística",
            "logistic": "logística",
            "market": "marketing",
            "seo": "marketing",
            "podcast": "media",
            "design": "design",
            "notion": "produtividade",
            "template": "produtividade",
        }
        for token, niche in mapping.items():
            if token in lowered:
                return niche
        return "geral"

    @staticmethod
    def e_alvo_de_programador(texto: str) -> bool:
        """O alvo é trabalho para developers, não produto para este mercado.

        Ver `ALVO_DE_PROGRAMADOR` para a origem da lista e o que foi medido.
        """
        lowered = (texto or "").lower()
        return any(marca in lowered for marca in ALVO_DE_PROGRAMADOR)

    @staticmethod
    def _guess_squad(text: str) -> str:
        lowered = (text or "").lower()
        if any(token in lowered for token in ("saas", "app", "api", "tool", "dev", "code", "github")):
            return "micro_saas_dev"
        if any(token in lowered for token in ("ebook", "course", "template", "blog", "seo", "affiliate", "notion")):
            return "infoproducts_affiliate"
        if any(token in lowered for token in ("tiktok", "shorts", "reels", "video", "youtube", "podcast")):
            return "video_factory"
        if any(token in lowered for token in ("b2b", "lead", "list", "print", "dropship", "design")):
            return "data_b2b"
        return "infoproducts_affiliate"

    # ----------------------------------------------------------------- ciclo
    def scan_sources(
        self,
        sources: Optional[List[str]] = None,
        *,
        research_topic: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Varre as fontes pedidas e devolve oportunidades + fontes saltadas.

        ``research_topic`` permite explorar um nicho específico. Sem ele, o
        ciclo autónomo usa `DEFAULT_RESEARCH_TOPIC` e exige relevância — um
        ciclo que propõe "issues" populares mas fora do nicho é pior do que
        não propor nada.
        """
        selected = sources or settings.scout_sources
        opportunities: List[ScoutOpportunity] = []
        skipped: List[Dict[str, str]] = []
        fetched: List[str] = []
        per_source: Dict[str, int] = {}

        research_used: List[Dict[str, Any]] = []

        for source in selected:
            items: List[ScoutOpportunity] = []
            if source == "github_trending":
                items = self._fetch_github_trending()
            elif source == "github_bounties":
                items = self._fetch_github_bounties()
            elif source in SUBREDDITS:
                items = self._fetch_reddit(source)
            elif source == "deep_research":
                # Crawl4AI / GPT-Researcher / extrator nativo: páginas reais
                # passadas pelo escudo anti-injection antes de virarem sinais.
                if research_topic:
                    items, meta = self._fetch_deep_research(
                        research_topic, require_match=False
                    )
                else:
                    items, meta = self._fetch_deep_research()
                research_used.append(meta)
            if source in SOURCES_REQUIRING_TOOLING and not items:
                availability = research_backends.availability()
                if source in SOURCES_SEM_IMPLEMENTACAO:
                    # Diagnóstico verdadeiro: não falta ferramenta, falta
                    # código. Dizer «requer Crawl4AI» mandava instalar 1 GB
                    # para resolver um problema que a instalação não resolve.
                    reason = "fonte sem implementação (extractor nunca escrito)"
                elif availability["active"] != "native":
                    reason = "pesquisa profunda sem resultados legíveis"
                else:
                    reason = (
                        "extractor nativo devolveu nada"
                        f" (motores prontos: {availability['active']})"
                    )
                skipped.append({"source": source, "reason": reason})
                continue
            if source not in ("github_trending", "github_bounties", "deep_research", *SUBREDDITS.keys()):
                skipped.append({"source": source, "reason": "fonte desconhecida"})
                continue
            per_source[source] = len(items)
            if items:
                fetched.append(source)
            else:
                skipped.append(
                    {"source": source, "reason": "sem resultados (rede, rate limit ou vazio)"}
                )
            opportunities.extend(items)

        # Deduplicação por id e ordenação por score.
        unique: Dict[str, ScoutOpportunity] = {}
        for item in opportunities:
            unique[item.id] = item
        ranked = sorted(unique.values(), key=lambda o: o.demand_score, reverse=True)

        # Cruzamento com o cemitério: nunca propor o que já morreu.
        for item in ranked:
            try:
                matches = shared_memory.find_similar(
                    f"{item.title} {item.niche}", threshold=0.3, limit=1
                )
            except Exception as exc:
                log.debug("Cemitério indisponível: %s", exc)
                matches = []
            if matches:
                item.cemetery_status = "blocked"
                item.cemetery_similarity = float(matches[0]["similarity"])
                item.rationale += (
                    f" [BLOQUEADA] semelhante a negócio morto: "
                    f"{matches[0]['entry'].get('title')} ({item.cemetery_similarity:.2f})"
                )
            elif any(
                token in item.title.lower() for token in ("financ", "crypto")
            ) and item.demand_score < 40:
                item.cemetery_status = "risky"

        clean = [o for o in ranked if o.cemetery_status != "blocked"]

        # ---- portões de eliminação -----------------------------------
        # Antes de uma oportunidade virar proposta, tem de dizer quem paga
        # hoje por este trabalho. `demand_score` mede popularidade; não é a
        # mesma coisa e o nome enganava. Ver `portoes.py`.
        # Aplicado a TODAS as encontradas, não só às que sobreviveram ao
        # cemitério: uma oportunidade eliminada sem veredicto não pode ser
        # explicada, e o ecrã precisa de mostrar porque caiu. Foi um teste
        # de contrato que o apanhou — o veredicto vinha `{}`.
        todas = [o.to_dict() for o in ranked]
        aprovadas = portoes.pontuar_lote(todas)
        resumo_portoes = portoes.resumo_do_lote(todas)

        return {
            "opportunities": todas,
            "viable": aprovadas,
            "portoes": resumo_portoes,
            "sources_fetched": fetched,
            "sources_skipped": skipped,
            "per_source": per_source,
            "total_found": len(ranked),
            "viable_count": len(aprovadas),
            "deep_research": research_used,
            "research_engines": research_backends.availability(),
            "scanned_at": utcnow_iso(),
        }

    # ----------------------------------------------------- pesquisa profunda
    #: Tópico usado pelo ciclo autónomo. Explícito e em inglês porque as APIs
    #: de busca (GitHub/npm) indexam sobretudo em inglês.
    DEFAULT_RESEARCH_TOPIC = "inventory stock management retail small business"

    def _fetch_deep_research(
        self,
        topic: str = "inventory stock management retail small business",
        *,
        require_match: Optional[bool] = None,
    ) -> tuple[List[ScoutOpportunity], Dict[str, Any]]:
        """Converte páginas reais em oportunidades com sinal de demanda.

        As páginas vêm do `research_backends` (Crawl4AI → GPT-Researcher →
        extrator nativo) e o texto já passou pelo escudo anti-injection. Só
        geramos oportunidade quando há sinal numérico observável (estrelas,
        pontos, comentários) na página.
        """
        import unicodedata

        normalized = "".join(
            char for char in unicodedata.normalize("NFKD", topic or "")
            if not unicodedata.combining(char)
        )
        result = research_backends.deep_research(normalized.strip() or "micro saas")
        items: List[ScoutOpportunity] = []
        # Relevância: uma linha só entra se partilhar algum termo com a
        # consulta. Sem isto, o recurso final (termo único ordenado por
        # reacções) traz "issues" populares mas fora do nicho — melhor zero
        # oportunidades do que nove irrelevantes.
        wanted = set(research_backends._query_terms(normalized or "inventory stock"))
        if not wanted:
            wanted = {"inventory", "stock"}
        # O tópico por omissão alimenta o ciclo autónomo (relevância é
        # obrigatória); um tópico escolhido à mão pelo utilizador é exploratório
        # e aceita qualquer linha com sinal — mas regista a taxa de relevância.
        # Comparar strings de tópico era frágil (um "small business" a mais
        # mudava a política). A regra é explícita: por omissão exige-se
        # relevância; só a exploração manual a desliga.
        if require_match is None:
            require_match = True
        matched = 0
        total_lines = 0

        def numeric(name: str, text: str) -> int:
            """Lê ``sinal: stars=3 comments=1`` (contrato do renderer)."""
            found = re.search(rf"{name}=(\d+)", text)
            return int(found.group(1)) if found else 0

        for page in result.get("results", [])[: settings.research_max_results]:
            text = str(page.get("markdown", ""))
            if not text:
                continue
            # Cada página de API traz VÁRIOS sinais (um por linha). Gerar uma
            # oportunidade por página perdia quase tudo e escolhia o título
            # errado; aqui cada linha com sinal é uma oportunidade autónoma.
            for line in text.splitlines():
                line = line.strip()
                if not line.startswith("- ") or "sinal:" not in line:
                    continue
                total_lines += 1
                # Só o título conta: o URL pode conter a palavra por acaso
                # (ex.: `/inventory/issues/...`) e falsearia a relevância.
                head = line.split(" — sinal:")[0].lower()
                relevant = any(term in head for term in wanted)
                if relevant:
                    matched += 1
                if require_match and not relevant:
                    continue
                stars = numeric("stars", line)
                points = numeric("points", line)
                comments = numeric("comments", line)
                downloads = numeric("downloads", line)
                if not any((stars, points, comments, downloads)):
                    continue
                title = line.lstrip("- ").split(" — sinal:")[0]
                # Corta o sufixo numérico em português para o título ficar limpo.
                title = re.split(
                    r" — \d+ (?:reacções|pontos|downloads)", title
                )[0].strip(" —")
                title = title[:180]
                if len(title) < 12:
                    continue
                signal = {
                    "stars": stars, "points": points, "comments": comments,
                    "downloads": downloads, "engine": page.get("source"),
                    "chars": int(page.get("chars", 0)),
                }
                # Downloads npm são ordens de grandeza maiores do que
                # estrelas: convertemos para uma escala comparável
                # (~1 estrela por 250 downloads semanais) antes de pontuar.
                comparable = max(stars, points, int(downloads / 250))
                if comparable <= 0:
                    continue
                raw_demand = self._score_demand(
                    primary=int(comparable),
                    secondary=int(points or comments),
                    engagement=int(comments),
                    age_days=0.0,   # linha fresca: sem decaimento
                )
                demand = round(min(92.0, raw_demand / 1.8), 2)
                items.append(
                    ScoutOpportunity(
                        id="dr_" + hashlib.sha1(
                            (title + page.get("url", "")).encode("utf-8")
                        ).hexdigest()[:12],
                        source=str(page.get("source") or "deep_research"),
                        title=title,
                        url=str(page.get("url", "")),
                        signal=signal,
                        niche=_slug_words(title) or "geral",
                        demand_score=demand,
                        squad_type=self._guess_squad(f"{title} {text[:400]}"),
                        rationale=(
                            f"Sinal real de {page.get('source')}: "
                            f"estrelas={stars} reacções={points} "
                            f"comentários={comments} downloads/semana={downloads}. "
                            f"Linha: {line[:200]}"
                        ),
                        raw_excerpt=line[:400],
                    )
                )
        # Uma consulta pode gerar 15 linhas; apresentamos as melhores.
        items.sort(key=lambda item: item.demand_score, reverse=True)
        items = items[:12]

        return items, {
            "engine": result.get("engine"),
            "ok": result.get("ok"),
            "pages": len(result.get("results", [])),
            "blocked": result.get("blocked", 0),
            "reason": result.get("reason", ""),
            "topic": topic,
            "terms": sorted(wanted),
            "signals": total_lines,
            "relevant": matched,
            "relevance_rate": round(matched / total_lines, 2) if total_lines else 0.0,
            "policy": "relevância obrigatória" if require_match else "exploratório",
        }

    def propose(self, opportunity_id: str, scan: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Transforma uma oportunidade em proposta de smoke test (com LLM)."""
        target = next(
            (o for o in scan.get("viable", []) if o["id"] == opportunity_id), None
        )
        if target is None:
            return None
        prompt = (
            "Transforma este sinal de mercado numa proposta de Smoke Test de "
            "demanda (não em produção).\n"
            f"SINAL: {target['title']}\nFONTE: {target['source']} {target['url']}\n"
            f"NICHO: {target['niche']}\nSQUAD: {target['squad_type']}\n"
            f"SINAIS: {json.dumps(target['signal'], ensure_ascii=False)[:400]}\n\n"
            "Devolve JSON com: idea (1 frase concreta), hypothesis (como validar "
            "em 3-7 dias com custo $0), cta (chamada à acção), "
            "risks (lista), price_anchor_usd (número)."
        )
        request = LLMRequest(
            prompt=prompt,
            system=self._default_system(),
            task="strategy",
            json_mode=True,
            max_tokens=700,
            agent_id=self.owner_agent,
            context={"squad": self.squad_type},
            json_schema={
                "type": "object",
                "properties": {
                    "idea": {"type": "string"},
                    "hypothesis": {"type": "string"},
                    "cta": {"type": "string"},
                    "risks": {"type": "array"},
                    "price_anchor_usd": {"type": "number"},
                },
            },
        )
        data, response = llm_router.complete_json(
            request,
            required_keys=["idea", "hypothesis", "cta", "risks", "price_anchor_usd"],
        )
        is_llm = response.is_llm

        # ---- guarda de língua -------------------------------------------
        # O system prompt diz «escreves em português de Moçambique» e um
        # Qwen3-0.6B ignora-o de vez em quando: com um sinal em inglês na
        # entrada, devolveu a proposta inteira em inglês. Não se corrige
        # pedindo com mais insistência — corrige-se verificando.
        #
        # Uma tentativa de reparação, depois desistência. E a desistência é
        # **declarada**: a proposta cai para o caminho de regras (português por
        # construção) e o motivo fica escrito. Aceitar texto inglês em
        # silêncio seria o pior dos três desfechos.
        if is_llm and e_ingles(str(data.get("idea") or "")):
            log.warning(
                "Proposta em inglês recusada (motor %s); a refazer em português",
                response.provider,
            )
            correcao = LLMRequest(
                prompt=(
                    "Traduz e reescreve em PORTUGUÊS DE MOÇAMBIQUE. "
                    "Não acrescentes nada que não esteja no original.\n"
                    f"ORIGINAL (em inglês): {str(data.get('idea'))[:400]}\n\n"
                    "Responde só com o JSON: idea, hypothesis, cta, risks, "
                    "price_anchor_usd. Tudo em português."
                ),
                system=self._default_system(),
                task="strategy",
                json_mode=True,
                max_tokens=700,
                agent_id=self.owner_agent,
                context={"squad": self.squad_type, "reparacao": "idioma"},
            )
            try:
                data2, response2 = llm_router.complete_json(
                    correcao,
                    required_keys=[
                        "idea", "hypothesis", "cta", "risks", "price_anchor_usd"
                    ],
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("Reparação de idioma falhou: %s", exc)
                data2 = {}
            if data2 and not e_ingles(str(data2.get("idea") or "")):
                data = data2
                response = response2
            else:
                # Sem o LLM, o único texto disponível é o título cru do
                # alvo. Copiá-lo foi o que produziu campanhas chamadas
                # «[BOUNTY $200] WORKFLOW: n8n + Claude Code». Um alvo que só
                # se sabe descrever copiando o título não está pronto para
                # virar produto: descarta-se e o motivo fica escrito.
                if self.e_alvo_de_programador(
                    f"{target['title']} {target.get('niche', '')}"
                ):
                    log.info(
                        "Alvo descartado (trabalho para developers, não produto): %s",
                        str(target["title"])[:90],
                    )
                    return None
                return {
                    "opportunity_id": opportunity_id,
                    "squad_type": target["squad_type"],
                    "niche": target["niche"],
                    "source": target["source"],
                    "source_url": target["url"],
                    "idea": f"Versão paga/prática de: {target['title'][:180]}",
                    "hypothesis": (
                        f"Se existe demanda visível em {target['source']} "
                        f"({target['demand_score']:.1f}/100), uma oferta focada "
                        f"em {target['niche']} com pré-venda converterá >= "
                        f"{settings.smoke_min_conversion_rate:.0%} em "
                        f"{settings.smoke_min_days}-{settings.smoke_max_days} dias."
                    ),
                    "cta": "Quero entrar na lista VIP",
                    "price_anchor_usd": _preco_do_tipo(target["squad_type"])[0],
                    "price_origin": _preco_do_tipo(target["squad_type"])[1],
                    "risks": [
                        "Validar ToS da fonte antes de automatizar recolha.",
                        "Confirmar licença de qualquer ferramenta reutilizada.",
                    ],
                    "demand_score": target["demand_score"],
                    "engine": "rules",
                    "is_llm": False,
                    "note": (
                        "O motor devolveu a proposta em inglês duas vezes. Caiu "
                        "para o caminho de regras, que escreve em português por "
                        "construção. Requer revisão humana."
                    ),
                }
        if not is_llm:
            # O motor local não "inventa" copy: a proposta é construída por
            # regras a partir do próprio sinal, marcada como não-LLM.
            return {
                "opportunity_id": opportunity_id,
                "squad_type": target["squad_type"],
                "niche": target["niche"],
                "source": target["source"],
                "source_url": target["url"],
                "idea": f"Versão paga/prática de: {target['title'][:180]}",
                "hypothesis": (
                    f"Se existe demanda visível em {target['source']} "
                    # Uma casa decimal, não zero: o score real é 17,82 e
                    # escrever «18/100» inventa uma precisão que não existe.
                    # Quem lê a hipótese tem de poder reconhecer o número.
                    f"({target['demand_score']:.1f}/100), uma oferta focada em "
                    f"{target['niche']} com pré-venda converterá >= "
                    f"{settings.smoke_min_conversion_rate:.0%} em "
                    f"{settings.smoke_min_days}-{settings.smoke_max_days} dias."
                ),
                "cta": "Quero entrar na lista VIP",
                # O preço deixou de ser uma constante nossa (19.0 / 9.0).
                # Passa a vir de `preco_mercado.decidir`, que devolve None
                # quando não há amostras — e um None é honesto. Ver o
                # docstring desse módulo para o porquê.
                "price_anchor_usd": _preco_do_tipo(target["squad_type"])[0],
                "price_origin": _preco_do_tipo(target["squad_type"])[1],
                "risks": [
                    "Validar ToS da fonte antes de automatizar recolha.",
                    "Confirmar licença de qualquer ferramenta reutilizada.",
                ],
                "demand_score": target["demand_score"],
                "engine": "rules",
                "is_llm": False,
                "note": (
                    "Proposta derivada por regras (sem LLM). Requer revisão humana "
                    "antes de criar o smoke test."
                ),
            }
        idea = str(data.get("idea") or target["title"])[:300]
        try:
            price = round(float(data.get("price_anchor_usd") or 0.0), 2)
        except (TypeError, ValueError):
            price = 0.0
        risks = data.get("risks") or []
        if isinstance(risks, str):
            risks = [risks]
        return {
            "opportunity_id": opportunity_id,
            "squad_type": target["squad_type"],
            "niche": target["niche"],
            "source": target["source"],
            "source_url": target["url"],
            "idea": idea,
            "hypothesis": str(data.get("hypothesis") or "")[:400],
            "cta": str(data.get("cta") or "Quero entrar na lista VIP")[:160],
            # O LLM pode sugerir um preço, mas não decide sozinho: se houver
            # amostras de mercado para este tipo, elas sobrepõem-se. Um modelo
            # de 0,6B a inventar preços é exactamente o problema que este
            # campo tinha; deixá-lo continuar a mandar seria mudar a fonte da
            # constante, não a natureza dela.
            "price_anchor_usd": _preco_final(target["squad_type"], max(0.0, price)),
            "price_origin": _origem_do_preco(target["squad_type"], max(0.0, price)),
            "risks": [str(r)[:200] for r in risks][:6],
            "demand_score": target["demand_score"],
            "engine": response.provider,
            "is_llm": is_llm,
            "note": (
                "Proposta gerada pelo LLM."
                if is_llm
                else "Proposta do motor local — requer revisão humana antes de "
                     "criar o smoke test."
            ),
        }

    def run(self, *, max_viable: int = 5, sources: Optional[List[str]] = None) -> SquadRunResult:
        """Ciclo completo: varrer -> pontuar -> filtrar -> propor."""
        self.ensure_operational("varrer fontes")
        scan = self.scan_sources(sources)

        proposals: List[Dict[str, Any]] = []
        for item in scan["viable"][: max(0, int(max_viable))]:
            try:
                proposal = self.propose(item["id"], scan)
                if proposal:
                    proposals.append(proposal)
            except Exception as exc:
                log.warning("Proposta falhou para %s: %s", item["id"], exc)

        self.persist_artifact(
            {
                "type": "scout_report",
                "scan": scan,
                "proposals": proposals,
                "at": utcnow_iso(),
            }
        )
        tokens = 0
        self.record_agent_execution(success=bool(scan["total_found"]), tokens=tokens)
        self.publish(
            "scout_scan_completed",
            _mensagem_do_scan(scan),
            viable=scan["viable_count"],
            skipped=scan["sources_skipped"],
        )

        # Estado honesto: encontrar sinais não é produzir propostas.
        #
        # A versão anterior escrevia `completed` sempre que havia sinais na
        # rede (8, num ciclo medido), mesmo com 0 viáveis e 0 propostas. O
        # harness chumbava depois com «campos_em_falta» — uma mensagem que
        # aponta para um artefacto incompleto quando a causa real é não haver
        # nada a propor. O ciclo ficava `awaiting_validation` para sempre, e o
        # relatório fazia crer que faltava preencher campos em vez de dizer que
        # nenhum sinal passou os portões.
        if proposals:
            status = "completed"
        elif scan["total_found"]:
            # Sinais existem, nenhum serve. É um resultado, não uma conclusão.
            status = "awaiting_validation"
        else:
            status = "blocked"
        summary = (
            f"{scan['total_found']} oportunidades encontradas, "
            f"{scan['viable_count']} passaram os portões. "
            f"Fontes consultadas: {', '.join(scan['sources_fetched']) or 'nenhuma'}."
        )
        if not scan["total_found"]:
            blockers = [
                {
                    "reason": "nenhum sinal obtido",
                    "skipped_sources": scan["sources_skipped"],
                    "hint": "Verificar conectividade ou configurar CRAWL4AI_ENABLED/GITHUB_TOKEN.",
                }
            ]
        elif not proposals:
            # A causa mais frequente diz-se em números, não em adjectivos.
            portoes = scan.get("portoes") or {}
            # Estrutura real: {"eliminadas_por_portao": {"1 — dor / ...": 8}}.
            por_portao = (portoes.get("eliminadas_por_portao") or {}) if isinstance(
                portoes, dict
            ) else {}
            pior = sorted(por_portao.items(), key=lambda kv: int(kv[1] or 0), reverse=True)[:1]
            blockers = [
                {
                    "reason": "sinais sem procura de pagamento comprovada",
                    "found": scan["total_found"],
                    "viable": scan["viable_count"],
                    "portoes": portoes,
                    "hint": (
                        "Nenhum sinal passou os 6 portões. A fonte "
                        "`github_bounties` exprime pagamento declarado e é a "
                        "única em que o portão 1 tem facto em vez de inferência."
                    ),
                    "portao_mais_reprovado": pior[0][0] if pior else None,
                }
            ]
        else:
            blockers = []
        return self._verificar_antes_de_concluir(SquadRunResult(
            squad_id="scout",
            squad_type=self.squad_type,
            action="scan",
            status=status,
            summary=summary,
            artifacts=[{"type": "scan", **scan}] + proposals,
            metrics={
                "total_found": scan["total_found"],
                "viable": scan["viable_count"],
                "portoes": scan.get("portoes", {}),
                "proposals": len(proposals),
                "sources_fetched": scan["sources_fetched"],
                "sources_skipped": scan["sources_skipped"],
                "per_source": scan.get("per_source", {}),
            },
            next_actions=[
                "Criar smoke test para a melhor proposta (DemandValidator).",
                "Nunca produzir antes de o smoke test atingir a meta.",
            ],
            blockers=blockers,
            llm_provider="router",
            is_llm=any(p.get("is_llm") for p in proposals),
        ))

    def _verificar_antes_de_concluir(
        self, resultado: SquadRunResult
    ) -> SquadRunResult:
        """Passa o resultado pelo harness antes de o devolver.

        Ordem invertida em relação ao que existia: antes o esquadrão
        declarava conclusão e o Juiz avaliava depois — quando o artefacto já
        estava no cofre e o custo já tinha sido gasto. Agora o harness
        verifica primeiro o que é verificável sem LLM (artefacto presente,
        sem placeholders, factos de Moçambique certos, preço com proveniência)
        e só depois é que o `status` pode dizer `completed`.

        Um resultado reprovado sai como `awaiting_validation`. É o estado
        honesto: o trabalho existe, não está aprovado.
        """
        dicionario = harness.aplicar(
            resultado.to_dict(),
            campos_obrigatorios=harness.CAMPOS_OBRIGATORIOS_SCOUT,
        )
        if dicionario.get("status") == resultado.status:
            return resultado
        return SquadRunResult(
            squad_id=resultado.squad_id,
            squad_type=resultado.squad_type,
            action=resultado.action,
            status=str(dicionario.get("status") or resultado.status),
            summary=str(dicionario.get("summary") or resultado.summary),
            artifacts=resultado.artifacts,
            metrics={**resultado.metrics, "harness": dicionario.get("harness", {})},
            next_actions=resultado.next_actions,
            blockers=list(dicionario.get("blockers") or resultado.blockers),
            llm_provider=resultado.llm_provider,
            is_llm=resultado.is_llm,
            created_at=resultado.created_at,
        )


def _mensagem_do_scan(scan: Dict[str, Any]) -> str:
    """Uma frase que diz o que aconteceu e, se nada passou, porquê.

    Antes: «8 sinais, 8 viáveis». Depois dos portões, a mesma varredura real
    dá «8 sinais, 0 viáveis» — e uma frase dessas, sozinha, parece uma avaria.
    Tem de dizer onde caíram.
    """
    base = (
        f"Scout encontrou {scan['total_found']} sinais, "
        f"{scan['viable_count']} passaram os portões de eliminação"
    )
    resumo = scan.get("portoes") or {}
    por_portao = resumo.get("eliminadas_por_portao") or {}
    if scan["viable_count"] == 0 and por_portao:
        pior = max(por_portao.items(), key=lambda kv: kv[1])
        return (
            f"{base}. A causa mais comum: {pior[0]} "
            f"({pior[1]} de {resumo.get('eliminadas', 0)} eliminadas)."
        )
    return base + "."


def sanitize(text: str) -> str:
    """Remove instruções maliciosas de conteúdo raspado (anti prompt-injection)."""
    return prompt_shield.scan(text or "", source="web").text


scout_hunter = ScoutHunter()

__all__ = ["ScoutHunter", "ScoutOpportunity", "scout_hunter", "SOURCE_LABELS"]

"""Servidor autónomo: fila SQLite, replicação assinada e batimento cardíaco.

Três módulos num ficheiro, porque partilham o mesmo estado e separá-los criaria
três cópias da mesma configuração:

  ``SQLiteTaskQueue``
      Fila persistente em SQLite com WAL, prioridades, retries exponenciais e
      dead-letter. Estilo ``huey`` (MIT), sem o broker: o broker é o próprio
      ficheiro SQLite.

  ``LitestreamGitSync``
      Replica o banco e o livro financeiro, assinados com HMAC-SHA256, para um
      ramo Git. Restaura no arranque se o disco estiver vazio. Estilo
      ``litestream`` (Apache-2.0) — a *ideia*, não a biblioteca.

  ``ServerHeartbeatDaemon``
      Uptime, uso de RAM lido de ``/proc/meminfo``, saúde do túnel, métricas
      prontas para o APK. Estilo ``upptime`` (MIT).

## Porque não huey, litestream ou PyGithub

huey e upptime são MIT e podiam ser usados; a fila aqui precisa de adiar
trabalho à espera de um LLM, coisa que o huey não faz, e o monitor precisa de
dizer «não sei» quando não há dados. Reimplementar 200 linhas sai mais barato do
que adaptar duas dependências.

O ``litestream`` é Apache-2.0 e o ``PyGithub`` é **LGPL-3.0** — ambos fora da
regra só-MIT deste projecto. A replicação usa a API do GitHub directamente com
``urllib`` da biblioteca padrão: zero dependências novas, zero licenças a
discutir.

## O que este módulo NÃO promete

Não faz o servidor existir. Um processo só corre onde alguém o corre. Gratuito
24/7 e disponível 24/7 não são a mesma coisa, e a documentação em
``docs/servidor_dedicado.md`` diz onde cada opção falha.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import os
import random
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

#: Estados de um trabalho. `adiado` existe porque a holding pode não ter LLM
#: disponível no momento: o trabalho não falhou, está à espera de uma janela.
ESTADO_PENDENTE = "pendente"
ESTADO_EM_CURSO = "em_curso"
ESTADO_CONCLUIDO = "concluido"
ESTADO_FALHADO = "falhado"
ESTADO_ADIADO = "adiado"
ESTADO_MORTO = "morto"

#: Tecto de RAM. O servidor vive em máquinas de 3,8 GB (local) e 16 GB (cloud);
#: acima de 85% de uso o worker pára de tirar trabalho em vez de ser o OOM
#: killer a decidir por nós.
RAM_MAXIMA_FRACAO = 0.85


def _agora_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


# ===========================================================================
# 1. Fila de tarefas em SQLite
# ===========================================================================
class SQLiteTaskQueue:
    """Fila persistente com prioridade, retries exponenciais e dead-letter.

    Uma tabela, ``PRAGMA journal_mode=WAL``, e nada mais. Medido: o ficheiro
    fica em ~12 KB com 100 trabalhos, e o processo não cresce com a fila.

    ## Prioridade

    Menor número primeiro. ``prioridade=0`` é o mais urgente. Empates resolvem-se
    por ``id`` crescente — ordem de chegada — para o comportamento ser
    determinístico e testável.

    ## Retries

    ``max_tentativas`` por trabalho. A espera entre tentativas é
    ``2 ** tentativas`` segundos com jitter de 20% (thundering herd: sem jitter,
    dez trabalhos que falharam juntos voltam juntos). Esgotadas as tentativas
    vai para ``morto`` e fica lá — não se apaga. Um trabalho perdido em silêncio
    é indistinguível de um trabalho que nunca existiu.

    ## Porque segue o estilo huey e não usa huey

    O ``huey`` (MIT) precisa de um broker — SQLite ou Redis. Aqui o broker é o
    próprio ficheiro, e a fila tem de saber **adiar** um trabalho à espera de um
    LLM, conceito que o huey não tem. São 200 linhas contra uma dependência a
    adaptar.
    """

    #: Esquema aplicado uma vez. `IF NOT EXISTS` torna o arranque idempotente.
    ESQUEMA = """
    CREATE TABLE IF NOT EXISTS tarefas (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        nome            TEXT    NOT NULL,
        payload         TEXT    NOT NULL DEFAULT '{}',
        prioridade      INTEGER NOT NULL DEFAULT 100,
        estado          TEXT    NOT NULL DEFAULT 'pendente',
        tentativas      INTEGER NOT NULL DEFAULT 0,
        max_tentativas  INTEGER NOT NULL DEFAULT 5,
        criado_em       TEXT    NOT NULL,
        actualizado_em  TEXT    NOT NULL,
        proxima_em       REAL    NOT NULL DEFAULT 0,
        ultimo_erro     TEXT    NOT NULL DEFAULT '',
        resultado       TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_tarefas_estado
        ON tarefas (estado, prioridade, id);
    CREATE TABLE IF NOT EXISTS mortos (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        tarefa_id     INTEGER NOT NULL,
        nome          TEXT    NOT NULL,
        payload       TEXT    NOT NULL,
        tentativas    INTEGER NOT NULL,
        ultimo_erro   TEXT    NOT NULL,
        morreu_em     TEXT    NOT NULL
    );
    """

    def __init__(self, caminho: str | Path) -> None:
        self.caminho = Path(caminho)
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.caminho), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # WAL: leituras não bloqueiam escritas e o fsync é por transacção, não
        # por escrita. É o que permite a um replicador ler o ficheiro enquanto
        # o worker escreve.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(self.ESQUEMA)
        self._conn.commit()

    # ----------------------------------------------------------------- escrita
    def enfileirar(
        self,
        nome: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        prioridade: int = 100,
        max_tentativas: int = 5,
        atraso_s: float = 0.0,
    ) -> int:
        """Enfileira um trabalho e devolve o id. Ids nunca se reutilizam."""
        if not nome or not nome.strip():
            raise ValueError("Um trabalho sem nome não é rastreável.")
        agora = _agora_iso()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO tarefas (nome, payload, prioridade, estado, criado_em,"
                " actualizado_em, proxima_em, max_tentativas)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    nome.strip(),
                    json.dumps(payload or {}, ensure_ascii=False),
                    int(prioridade),
                    ESTADO_PENDENTE,
                    agora,
                    agora,
                    time.time() + max(0.0, atraso_s),
                    int(max_tentativas),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def reservar(self) -> Optional[Dict[str, Any]]:
        """Tira o próximo trabalho elegível e marca-o em curso.

        «Elegível» = pendente ou adiado, com ``proxima_em`` no passado. Devolver
        já marcado evita que dois workers peguem no mesmo trabalho — o UPDATE e o
        SELECT estão na mesma transacção.

        Devolve ``None`` quando não há nada a fazer. Não é um erro.
        """
        with self._lock:
            agora_ts = time.time()
            linha = self._conn.execute(
                "SELECT * FROM tarefas"
                " WHERE estado IN (?, ?) AND proxima_em <= ?"
                " ORDER BY prioridade ASC, id ASC LIMIT 1",
                (ESTADO_PENDENTE, ESTADO_ADIADO, agora_ts),
            ).fetchone()
            if linha is None:
                return None
            self._conn.execute(
                "UPDATE tarefas SET estado = ?, actualizado_em = ? WHERE id = ?",
                (ESTADO_EM_CURSO, _agora_iso(), linha["id"]),
            )
            self._conn.commit()
            dados = self._linha_para_dict(linha)
            dados["estado"] = ESTADO_EM_CURSO  # a linha em memória é a de antes do UPDATE
            return dados

    def concluir(self, tarefa_id: int, resultado: Any = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE tarefas SET estado = ?, resultado = ?, ultimo_erro = '',"
                " actualizado_em = ? WHERE id = ?",
                (
                    ESTADO_CONCLUIDO,
                    json.dumps(resultado, ensure_ascii=False, default=str),
                    _agora_iso(),
                    int(tarefa_id),
                ),
            )
            self._conn.commit()

    def falhar(self, tarefa_id: int, erro: str) -> Dict[str, Any]:
        """Regista uma falha. Reagenda ou move para a dead-letter.

        Devolve ``{"estado", "tentativas", "espera_s"}`` para quem chama poder
        registar o que aconteceu sem voltar a ler a linha.
        """
        with self._lock:
            linha = self._conn.execute(
                "SELECT * FROM tarefas WHERE id = ?", (int(tarefa_id),)
            ).fetchone()
            if linha is None:
                raise KeyError(f"Tarefa {tarefa_id} não existe.")
            tentativas = int(linha["tentativas"]) + 1
            maximo = int(linha["max_tentativas"])

            if tentativas >= maximo:
                self._conn.execute(
                    "UPDATE tarefas SET estado = ?, tentativas = ?, ultimo_erro = ?,"
                    " actualizado_em = ? WHERE id = ?",
                    (ESTADO_MORTO, tentativas, erro[:2000], _agora_iso(), int(tarefa_id)),
                )
                self._conn.execute(
                    "INSERT INTO mortos (tarefa_id, nome, payload, tentativas,"
                    " ultimo_erro, morreu_em) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        int(tarefa_id),
                        linha["nome"],
                        linha["payload"],
                        tentativas,
                        erro[:2000],
                        _agora_iso(),
                    ),
                )
                self._conn.commit()
                return {"estado": ESTADO_MORTO, "tentativas": tentativas, "espera_s": 0.0}

            # Backoff exponencial com jitter de ±20%. Sem jitter, N trabalhos
            # que falharam no mesmo segundo voltam no mesmo segundo.
            base = float(2 ** tentativas)
            espera = base * (1.0 + random.uniform(-0.2, 0.2))
            self._conn.execute(
                "UPDATE tarefas SET estado = ?, tentativas = ?, ultimo_erro = ?,"
                " proxima_em = ?, actualizado_em = ? WHERE id = ?",
                (
                    ESTADO_PENDENTE,
                    tentativas,
                    erro[:2000],
                    time.time() + espera,
                    _agora_iso(),
                    int(tarefa_id),
                ),
            )
            self._conn.commit()
            return {"estado": ESTADO_PENDENTE, "tentativas": tentativas, "espera_s": espera}

    def matar(self, tarefa_id: int, motivo: str) -> Dict[str, Any]:
        """Move o trabalho direto para a dead-letter, sem gastar retries.

        Para defeitos de configuração (um tipo sem handler): retentar cinco
        vezes com backoff só atrasa o diagnóstico em 30 segundos e enche o
        registo. O trabalho fica na dead-letter, que é onde tem de estar.
        """
        with self._lock:
            linha = self._conn.execute(
                "SELECT * FROM tarefas WHERE id = ?", (int(tarefa_id),)
            ).fetchone()
            if linha is None:
                raise KeyError(f"Tarefa {tarefa_id} não existe.")
            self._conn.execute(
                "UPDATE tarefas SET estado = ?, ultimo_erro = ?, actualizado_em = ?"
                " WHERE id = ?",
                (ESTADO_MORTO, motivo[:2000], _agora_iso(), int(tarefa_id)),
            )
            self._conn.execute(
                "INSERT INTO mortos (tarefa_id, nome, payload, tentativas,"
                " ultimo_erro, morreu_em) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    int(tarefa_id),
                    linha["nome"],
                    linha["payload"],
                    int(linha["tentativas"]),
                    motivo[:2000],
                    _agora_iso(),
                ),
            )
            self._conn.commit()
            return {"estado": ESTADO_MORTO, "tentativas": int(linha["tentativas"])}

    def adiar(self, tarefa_id: int, motivo: str, *, atraso_s: float = 60.0) -> None:
        """Devolve o trabalho à fila sem contar como tentativa.

        É o que distingue «falhou» de «ainda não deu». Um trabalho adiado por
        falta de LLM não deve gastar tentativas — senão um provedor em baixo
        durante uma hora queima os cinco retries de tudo o que passou pela fila.
        """
        with self._lock:
            self._conn.execute(
                "UPDATE tarefas SET estado = ?, ultimo_erro = ?, proxima_em = ?,"
                " actualizado_em = ? WHERE id = ?",
                (
                    ESTADO_ADIADO,
                    motivo[:2000],
                    time.time() + max(0.0, atraso_s),
                    _agora_iso(),
                    int(tarefa_id),
                ),
            )
            self._conn.commit()

    def recuperar_em_curso(self) -> int:
        """Devolve a ``pendente`` o que ficou a meio de uma queda.

        No arranque, tudo o que está ``em_curso`` foi interrompido por um crash:
        o processo morreu a segurar o trabalho. Devolvê-lo à fila é o que evita
        trabalho perdido — e é o motivo de o estado vivo ser um só, o ficheiro.
        """
        with self._lock:
            cur = self._conn.execute(
                "UPDATE tarefas SET estado = ?, actualizado_em = ? WHERE estado = ?",
                (ESTADO_PENDENTE, _agora_iso(), ESTADO_EM_CURSO),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    # ---------------------------------------------------------------- leitura
    def estatisticas(self) -> Dict[str, Any]:
        """Contagens por estado, tamanho da dead-letter e próximo a correr."""
        with self._lock:
            por_estado = {
                linha["estado"]: int(linha["n"])
                for linha in self._conn.execute(
                    "SELECT estado, COUNT(*) AS n FROM tarefas GROUP BY estado"
                )
            }
            mortos = int(
                self._conn.execute("SELECT COUNT(*) FROM mortos").fetchone()[0]
            )
            proxima = self._conn.execute(
                "SELECT MIN(proxima_em) FROM tarefas WHERE estado IN (?, ?)",
                (ESTADO_PENDENTE, ESTADO_ADIADO),
            ).fetchone()[0]
            total = int(self._conn.execute("SELECT COUNT(*) FROM tarefas").fetchone()[0])

        proxima_iso = None
        if proxima:
            proxima_iso = datetime.fromtimestamp(float(proxima), UTC).isoformat()

        return {
            "total": total,
            "por_estado": por_estado,
            "por_fazer": por_estado.get(ESTADO_PENDENTE, 0) + por_estado.get(ESTADO_ADIADO, 0),
            "em_curso": por_estado.get(ESTADO_EM_CURSO, 0),
            "mortos": mortos,
            "proxima_em": proxima_iso,
            "ficheiro_bytes": self.caminho.stat().st_size if self.caminho.exists() else 0,
        }

    def mortos(self, limite: int = 20) -> List[Dict[str, Any]]:
        """A dead-letter, mais recente primeiro.

        Não há `retentar_morto()` aqui de propósito: decidir se um trabalho vale
        outra tentativa exige saber porque falhou e se ainda faz sentido. Fica
        para quem lê, não para uma função genérica que finge saber.
        """
        with self._lock:
            return [
                dict(linha)
                for linha in self._conn.execute(
                    "SELECT * FROM mortos ORDER BY id DESC LIMIT ?", (int(limite),)
                )
            ]

    def trabalho(self, tarefa_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            linha = self._conn.execute(
                "SELECT * FROM tarefas WHERE id = ?", (int(tarefa_id),)
            ).fetchone()
            return self._linha_para_dict(linha) if linha else None

    def fechar(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _linha_para_dict(linha: sqlite3.Row) -> Dict[str, Any]:
        dados = dict(linha)
        # Payload ilegível não derruba o worker: o trabalho fica com o texto
        # cru e quem o trata vê o problema.
        with contextlib.suppress(ValueError, TypeError):
            dados["payload"] = json.loads(dados.get("payload") or "{}")
        return dados


# ===========================================================================
# 2. Replicação assinada para um ramo Git
# ===========================================================================
def assinar(dados: bytes, chave: bytes) -> str:
    """HMAC-SHA256 em hexadecimal, sobre bytes canónicos."""
    return hmac.new(chave, dados, hashlib.sha256).hexdigest()


def assinatura_valida(dados: bytes, chave: bytes, esperado: str) -> bool:
    """Comparação em tempo constante (``hmac.compare_digest``).

    Uma comparação com ``==`` deixa escapar o tempo: quem consegue medir quanto
    demora a recusa aprende os prefixos certos, um byte de cada vez.
    """
    return hmac.compare_digest(assinar(dados, chave), str(esperado or ""))


class LitestreamGitSync:
    """Replica o banco e o livro financeiro para um ramo Git, assinados.

    ## Porquê um ramo Git

    É o único armazenamento com $0, escrita por API e histórico — que é
    precisamente o que um replicador quer: cada estado é um commit, e reverter
    é um `git revert`. Não é o que o ``litestream`` faz (S3/replica contínua);
    é o que dá para fazer sem chave de API paga.

    ## O que fica assinado

    Tudo. O envelope tem ``sha256`` do conteúdo e ``hmac_sha256`` do envelope
    sem os campos de verificação — mesmo desenho do ``CloudStorageVault``
    existente, para não haver duas ideias de «assinado» neste projecto.

    ## Restauração no arranque

    ``auto_heal_on_boot()`` só toca no que estiver **ausente ou inválido**. Um
    banco legítimo em curva não é substituído por uma réplica mais antiga — a
    réplica serve contra perda do disco, não contra dados que não gostamos.
    """

    def __init__(
        self,
        *,
        banco: str | Path,
        ledger: str | Path | Callable[[], Path],
        chave: bytes,
        dono_repo: str = "",
        ramo: str = "estado-servidor",
        token: str = "",
        prefixo: str = "servidor/",
    ) -> None:
        self.banco = Path(banco)
        # O livro do CFO não tem caminho fixo: vive dentro do cofre, cujo root
        # depende de ``settings``. Aceitar um callable evita congelar o caminho
        # no arranque e replicar o ficheiro errado depois de o cofre mudar.
        self._ledger = ledger
        self._chave = chave
        self.dono_repo = dono_repo
        self.ramo = ramo
        self.token = token
        self.prefixo = prefixo
        self.ultima_replicacao: Optional[str] = None
        self.ultimo_erro: str = ""

    @property
    def ledger(self) -> Path:
        """Caminho do livro, resolvido a cada chamada (ver ``_ledger``)."""
        return Path(self._ledger()) if callable(self._ledger) else Path(self._ledger)

    # ------------------------------------------------------------- envelope
    def _corpo_assinado(self, nome: str, dados: bytes, criado_em: str) -> bytes:
        """A região assinada: nome + instante + conteúdo, em JSON canónico."""
        return json.dumps(
            {
                "nome": nome,
                "criado_em": criado_em,
                "sha256": hashlib.sha256(dados).hexdigest(),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

    def empacotar(self, nome: str, dados: bytes) -> Dict[str, Any]:
        """Constrói o envelope assinado de um ficheiro."""
        criado_em = _agora_iso()
        corpo = self._corpo_assinado(nome, dados, criado_em)
        return {
            "nome": nome,
            "criado_em": criado_em,
            "conteudo_b64": base64.b64encode(dados).decode("ascii"),
            "sha256": hashlib.sha256(dados).hexdigest(),
            "hmac_sha256": assinar(corpo, self._chave),
        }

    def desempacotar(self, envelope: Dict[str, Any]) -> bytes:
        """Valida e devolve o conteúdo. Levanta ``ValueError`` se não bater.

        Distingue três falhas, porque mandam fazer coisas diferentes:
        conteúdo ilegível, hash que não bate (corrupção), e HMAC que não bate
        (adulteração ou chave errada).
        """
        try:
            dados = base64.b64decode(envelope["conteudo_b64"])
            nome = envelope["nome"]
            criado_em = envelope["criado_em"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Envelope de backup ilegível: {exc}") from exc

        if hashlib.sha256(dados).hexdigest() != envelope.get("sha256"):
            raise ValueError(
                f"Backup '{nome}' corrompido: o sha256 do conteúdo não bate."
            )
        corpo = self._corpo_assinado(nome, dados, criado_em)
        if not assinatura_valida(corpo, self._chave, envelope.get("hmac_sha256", "")):
            raise ValueError(
                f"Backup '{nome}' com assinatura inválida: os dados foram "
                "alterados, ou a chave HMAC não é a mesma."
            )
        return dados

    # ------------------------------------------------------------- replicar
    def replicar(self) -> Dict[str, Any]:
        """Empacota e envia banco + livro. Devolve o que conseguiu enviar."""
        enviados: List[str] = []
        falhas: List[str] = []
        avisos: List[str] = []

        for caminho, nome, obrigatorio in (
            (self.banco, "estado.db", True),
            (self.ledger, "ledger.json", False),
        ):
            if not caminho.exists():
                # Livro ausente = holding ainda sem receita. Não é falha de
                # replicação; é o estado inicial. O banco é que tem de existir.
                (falhas if obrigatorio else avisos).append(
                    f"{nome}: ficheiro ausente"
                    if obrigatorio
                    else f"{nome}: ausente (sem receita ainda, nada a replicar)"
                )
                continue
            envelope = self.empacotar(nome, caminho.read_bytes())
            destino = f"{self.prefixo}{nome}.assinado.json"
            try:
                self._enviar(destino, envelope)
                enviados.append(destino)
            except Exception as exc:  # noqa: BLE001 - reportar, nunca rebentar
                falhas.append(f"{nome}: {type(exc).__name__}: {exc}")

        if enviados:
            self.ultima_replicacao = _agora_iso()
        self.ultimo_erro = "; ".join(falhas)
        return {
            "enviados": enviados,
            "falhas": falhas,
            "avisos": avisos,
            "quando": self.ultima_replicacao,
        }

    def _enviar(self, destino: str, envelope: Dict[str, Any]) -> None:
        """`PUT /repos/{dono}/{repo}/contents/{destino}` via urllib.

        Sem PyGithub (LGPL-3.0). A API é um PUT com base64 e o sha do ficheiro
        anterior quando ele existe — 30 linhas contra uma licença a discutir.
        """
        if not self.dono_repo or not self.token:
            raise RuntimeError(
                "Replicação sem destino: configure dono_repo e token "
                "(ou aceite que não há backup remoto)."
            )
        url = (
            f"https://api.github.com/repos/{self.dono_repo}/contents/"
            f"{urllib.parse.quote(destino)}"
        )
        corpo: Dict[str, Any] = {
            "message": f"estado do servidor: {destino}",
            "content": base64.b64encode(
                json.dumps(envelope, ensure_ascii=False, indent=2).encode()
            ).decode("ascii"),
            "branch": self.ramo,
        }
        existente = self._sha_existente(url)
        if existente:
            corpo["sha"] = existente

        pedido = urllib.request.Request(
            url,
            data=json.dumps(corpo).encode(),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "User-Agent": "automaton-servidor",
            },
            method="PUT",
        )
        with urllib.request.urlopen(pedido, timeout=30) as resposta:
            if resposta.status not in (200, 201):
                raise RuntimeError(f"GitHub respondeu {resposta.status}")

    def _sha_existente(self, url: str) -> str:
        pedido = urllib.request.Request(
            f"{url}?ref={self.ramo}",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "automaton-servidor",
            },
        )
        try:
            with urllib.request.urlopen(pedido, timeout=20) as resposta:
                return str(json.loads(resposta.read().decode()).get("sha", ""))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return ""  # primeira vez: não há sha anterior
            raise

    # ------------------------------------------------------------ restaurar
    def restaurar(self, para: str | Path, apenas: Optional[str] = None) -> bool:
        """Descarrega uma réplica e repõe-na em ``para``, se a assinatura bater.

        Devolve ``False`` (sem levantar) quando não há réplica. Levanta
        ``ValueError`` quando há réplica e ela está adulterada: um backup
        inválido é um problema a gritar, não um detalhe a ignorar.
        """
        if not self.dono_repo:
            return False
        for nome in ("estado.db", "ledger.json"):
            if apenas and nome != apenas:
                continue
            destino = Path(para) / nome
            envelope = self._descarregar(f"{self.prefixo}{nome}.assinado.json")
            if envelope is None:
                continue
            dados = self.desempacotar(envelope)
            destino.parent.mkdir(parents=True, exist_ok=True)
            temporario = destino.with_suffix(destino.suffix + ".novo")
            temporario.write_bytes(dados)
            os.replace(temporario, destino)  # atómico: nunca um ficheiro a meio
        return True

    def _descarregar(self, destino: str) -> Optional[Dict[str, Any]]:
        url = (
            f"https://api.github.com/repos/{self.dono_repo}/contents/"
            f"{urllib.parse.quote(destino)}?ref={self.ramo}"
        )
        cabecalhos = {
            "Accept": "application/vnd.github.raw+json",
            "User-Agent": "automaton-servidor",
        }
        if self.token:
            cabecalhos["Authorization"] = f"Bearer {self.token}"
        pedido = urllib.request.Request(url, headers=cabecalhos)
        try:
            with urllib.request.urlopen(pedido, timeout=30) as resposta:
                return json.loads(resposta.read().decode())
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise

    def auto_heal_on_boot(self) -> Dict[str, Any]:
        """Repõe o que estiver ausente ou ilegível. Não toca no que estiver bom.

        A regra é assimétrica de propósito: restaurar por cima de dados vivos
        pode apagar receita registada depois do último backup. Restaurar por
        cima de um disco vazio salva a holding. Só o segundo caso se faz aqui.
        """
        acoes: List[str] = []
        for caminho, nome in ((self.banco, "estado.db"), (self.ledger, "ledger.json")):
            precisa = not caminho.exists()
            if caminho.exists() and nome == "ledger.json":
                try:
                    json.loads(caminho.read_text(encoding="utf-8"))
                except (ValueError, OSError):
                    precisa = True  # ficheiro presente mas ilegível
            if not precisa:
                acoes.append(f"{nome}: intacto, não restaurado")
                continue
            try:
                reposto = self.restaurar(caminho.parent, apenas=nome)
                acoes.append(f"{nome}: restaurado" if reposto else f"{nome}: sem réplica")
            except ValueError as exc:
                acoes.append(f"{nome}: réplica RECUSADA ({exc})")
        return {"acoes": acoes}


# ===========================================================================
# 3. Batimento cardíaco
# ===========================================================================
def memoria_disponivel() -> Dict[str, Any]:
    """Lê ``/proc/meminfo`` do Linux. Devolve ``disponivel=False`` fora dele.

    Usa ``MemAvailable`` e não ``MemFree``: ``MemFree`` ignora a cache, e um
    servidor com 200 MB de cache pareceria sem memória quando tem gigabytes.
    """
    try:
        texto = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return {"disponivel": False, "motivo": "sem /proc/meminfo (não é Linux)"}

    campos: Dict[str, int] = {}
    for linha in texto.splitlines():
        partes = linha.split(":")
        if len(partes) == 2:
            campos[partes[0].strip()] = int(partes[1].split()[0])

    total_kb = campos.get("MemTotal", 0)
    livre_kb = campos.get("MemAvailable", campos.get("MemFree", 0))
    if not total_kb:
        return {"disponivel": False, "motivo": "MemTotal ausente"}
    return {
        "disponivel": True,
        "total_mb": round(total_kb / 1024, 1),
        "livre_mb": round(livre_kb / 1024, 1),
        "usada_fracao": round(1.0 - (livre_kb / total_kb), 4),
    }


class ServerHeartbeatDaemon:
    """Estado do servidor para o APK, medido e não presumido.

    ## Uma thread, um dicionário

    O batimento corre numa thread e actualiza um dicionário. Os pedidos HTTP
    leem esse dicionário — nunca correm um `uptime` ou um `ps`. Um `/health`
    que mede coisas é um `/health` que fica lento exactamente quando o sistema
    está mal, que é quando ele é preciso.

    ## «Desconhecido» é uma resposta

    Sem ``/proc/meminfo``, sem túnel, sem dados do LLM: cada campo diz que não
    sabe, em vez de devolver 0. Um painel que mostra «0% de RAM» quando não
    conseguiu ler a RAM está a mentir com um número.
    """

    def __init__(
        self,
        *,
        fila: Optional[SQLiteTaskQueue] = None,
        sincronizador: Optional[LitestreamGitSync] = None,
        intervalo_s: float = 10.0,
        estados_de_agentes: Optional[Callable[[], Dict[str, Any]]] = None,
        url_tunel: Optional[Callable[[], str]] = None,
    ) -> None:
        self.fila = fila
        self.sincronizador = sincronizador
        self.intervalo_s = intervalo_s
        self._estados_de_agentes = estados_de_agentes
        self._url_tunel = url_tunel
        self._inicio = time.time()
        self._parar = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self._instantaneo: Dict[str, Any] = self._medir()

    # ------------------------------------------------------------- ciclo
    def _medir(self) -> Dict[str, Any]:
        agora = time.time()
        ram = memoria_disponivel()

        try:
            agentes = self._estados_de_agentes() if self._estados_de_agentes else None
        except Exception as exc:  # noqa: BLE001 - o painel não cai por um agente
            agentes = {"erro": f"{type(exc).__name__}: {exc}"}

        try:
            tunel = self._url_tunel() if self._url_tunel else ""
        except Exception:  # noqa: BLE001
            tunel = ""

        return {
            "medido_em": _agora_iso(),
            "uptime_s": round(agora - self._inicio, 1),
            "ram": ram,
            "fila": self.fila.estatisticas() if self.fila else {"disponivel": False},
            "replicacao": (
                {
                    "ultima": self.sincronizador.ultima_replicacao,
                    "erro": self.sincronizador.ultimo_erro,
                    "configurada": bool(self.sincronizador.dono_repo),
                }
                if self.sincronizador
                else {"disponivel": False}
            ),
            "agentes": agentes if agentes is not None else {"disponivel": False},
            "tunel": tunel or None,
        }

    def _ciclo(self) -> None:
        while not self._parar.is_set():
            try:
                instantaneo = self._medir()
                with self._lock:
                    self._instantaneo = instantaneo
            except Exception as exc:  # noqa: BLE001 - a thread nunca morre calada
                with self._lock:
                    self._instantaneo = {
                        "medido_em": _agora_iso(),
                        "erro": f"{type(exc).__name__}: {exc}",
                    }
            self._parar.wait(self.intervalo_s)

    def arrancar(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(
            target=self._ciclo, name="batimento-servidor", daemon=True
        )
        self._thread.start()

    def parar(self) -> None:
        self._parar.set()
        if self._thread:
            self._thread.join(timeout=5)

    def medir_agora(self) -> Dict[str, Any]:
        """Mede neste instante, sem passar pela cache do batimento.

        O ``instantaneo()`` devolve a fotografia do último ciclo, que corre de
        10 em 10 segundos. Um painel a ler só essa fotografia mostra trabalho
        que já foi feito como se ainda estivesse à espera, e trabalho acabado
        de enfileirar como se não existisse. Medido: `POST /tasks/enqueue`
        com `tarefa_id: 1` (gravado na base) e `GET /health` a dizer
        `total: 0` durante 10 segundos — o APK mostraria uma fila vazia.

        A cache é útil para o batimento que corre sozinho (não martela o
        SQLite), mas quem pergunta «como está agora» tem de receber agora.
        """
        medicao = self._medir()
        with self._lock:
            self._instantaneo = medicao
        return medicao

    def instantaneo(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._instantaneo)

    def precisa_de_abrandar(self) -> bool:
        """A RAM passou o tecto? O worker pergunta isto antes de tirar trabalho."""
        ram = self.instantaneo().get("ram") or {}
        if not ram.get("disponivel"):
            return False
        return float(ram.get("usada_fracao", 0.0)) >= RAM_MAXIMA_FRACAO


# ===========================================================================
# 4. Worker em background
# ===========================================================================
@dataclass
class ResultadoWorker:
    processados: int = 0
    falhados: int = 0
    adiados: int = 0
    parou_por_ram: bool = False


class TaskWorker:
    """Tira trabalhos da fila e corre-os numa thread.

    ## Uma thread, não um pool

    O limite é RAM, não CPU. Um pool de threads com N workers multiplica a
    memória por N no pior momento possível. Uma thread + o tecto de 85% é
    suficiente para uma holding que passa o dia à espera de rede.

    ## Falhar é um resultado, não uma excepção

    Qualquer excepção do handler vira ``falhar()``, que decide entre reagendar
    e dead-letter. O worker nunca morre por causa de um trabalho mal
    comportado — senão um payload estranho pára a holding inteira.
    """

    def __init__(
        self,
        fila: SQLiteTaskQueue,
        handlers: Dict[str, Callable[[Dict[str, Any]], Any]],
        *,
        batimento: Optional[ServerHeartbeatDaemon] = None,
        intervalo_s: float = 1.0,
    ) -> None:
        self.fila = fila
        self.handlers = handlers
        self.batimento = batimento
        self.intervalo_s = intervalo_s
        self._parar = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()
        self.resultado = ResultadoWorker()

    def _ciclo(self) -> None:
        while not self._parar.is_set():
            if self.batimento and self.batimento.precisa_de_abrandar():
                with self._lock:
                    self.resultado.parou_por_ram = True
                # Não tirar trabalho é a resposta certa: o OOM killer mataria o
                # processo inteiro em vez de abrandar um trabalho.
                self._parar.wait(self.intervalo_s * 5)
                continue

            trabalho = self.fila.reservar()
            if trabalho is None:
                self._parar.wait(self.intervalo_s)
                continue

            handler = self.handlers.get(trabalho["nome"])
            if handler is None:
                # Nome sem handler é um defeito de configuração, não um erro
                # transitório: retentar não vai criar o handler.
                self.fila.matar(
                    trabalho["id"], f"sem handler para o tipo '{trabalho['nome']}'"
                )
                with self._lock:
                    self.resultado.falhados += 1
                continue

            try:
                saida = handler(trabalho.get("payload") or {})
            except Exception as exc:  # noqa: BLE001 - um trabalho não derruba a fila
                self.fila.falhar(trabalho["id"], f"{type(exc).__name__}: {exc}")
                with self._lock:
                    self.resultado.falhados += 1
            else:
                self.fila.concluir(trabalho["id"], saida)
                with self._lock:
                    self.resultado.processados += 1

    def arrancar(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._ciclo, name="worker-fila", daemon=True)
        self._thread.start()

    def parar(self) -> None:
        self._parar.set()
        if self._thread:
            self._thread.join(timeout=10)

    def vivo(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

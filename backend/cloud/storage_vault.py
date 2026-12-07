"""Módulo 2 - Cofre de Armazenamento & Persistência Anti-Reset (CloudStorageVault).

Garante perda zero de dados contra reset de container com um driver multi-backend
de custo zero:

1. **Cloudflare R2 / S3 Compatible** - 10 GB grátis, zero taxa de egress;
2. **GitHub State Branch / Releases Backup** - snapshots do estado no repositório;
3. **Local Content-Addressable Vault** - storage/cloud_vault/ com SHA-256.

Proteção do Cofre Financeiro (ledger.json):
* sync_financial_ledger  -> snapshot assinado com HMAC-SHA256 (Dono, Cofre,
  Reinvestimento + histórico de saques M-Pesa/e-Mola/PayPal/Wise);
* restore_financial_ledger -> restauração atômica com detecção de fraude:
  qualquer adulteração de 1 byte invalida o HMAC e o vault usa a cópia íntegra
  do próximo backend, registrando a tentativa de fraude.

Offline-first: qualquer backend indisponível degrada para o próximo sem
exceção não tratada; a escrita local é sempre atômica (tmp + os.replace).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

__all__ = [
    "StorageBackend",
    "BackendUnavailableError",
    "LocalCASVault",
    "GitHubStateBranchBackend",
    "R2Backend",
    "LedgerIntegrityError",
    "CloudStorageVault",
    "SyncReport",
    "RestoreReport",
    "canonical_json_bytes",
]

LEDGER_SNAPSHOT_PREFIX = "ledger/snapshot-"
LEDGER_LATEST_KEY = "ledger/latest"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_json_bytes(data: Any) -> bytes:
    """Serialização canônica determinística (base dos hashes e do HMAC)."""
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


class BackendUnavailableError(Exception):
    """Backend de armazenamento indisponível (rede/credenciais/dependência)."""


class StorageBackend(ABC):
    """Interface comum dos drivers de armazenamento ($0.00/mês)."""

    name: str = "abstract"

    @abstractmethod
    def is_available(self) -> bool:
        """Indica se o backend pode ser usado agora (credenciais/deps/rede)."""

    @abstractmethod
    def put(self, key: str, data: bytes) -> str:
        """Armazena o objeto e retorna o digest SHA-256 do conteúdo."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Recupera o objeto; levanta KeyError se não existir."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Verifica a existência do objeto."""

    @abstractmethod
    def list_keys(self, prefix: str = "") -> List[str]:
        """Lista chaves com o prefixo informado (ordem estável)."""


class LocalCASVault(StorageBackend):
    """Vault local content-addressable com verificação de integridade SHA-256.

    Layout: storage/cloud_vault/objects/<ab>/<sha256> + index.json (manifesto).
    Cada objeto é nomeado pelo hash do próprio conteúdo; qualquer adulteração
    é detectada por get() (recomputa o SHA-256 antes de devolver os bytes).
    """

    name = "local-cas"

    def __init__(self, root: str | Path, name: str = "local-cas") -> None:
        self.name = name
        self.root = Path(root)
        self.objects_dir = self.root / "objects"
        self.index_path = self.root / "index.json"
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            self._write_index({"keys": {}, "updated_at": _utc_now()})

    def is_available(self) -> bool:
        return self.root.exists() and os.access(self.root, os.W_OK)

    def _read_index(self) -> Dict[str, Any]:
        with open(self.index_path, "rb") as handle:
            return json.loads(handle.read().decode("utf-8"))

    def _write_index(self, index: Dict[str, Any]) -> None:
        index["updated_at"] = _utc_now()
        payload = json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        self._atomic_write(self.index_path, payload)

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def _object_path(self, digest: str) -> Path:
        return self.objects_dir / digest[:2] / digest

    def put(self, key: str, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        object_path = self._object_path(digest)
        if not object_path.exists():
            self._atomic_write(object_path, data)
        index = self._read_index()
        index["keys"][key] = {
            "sha256": digest,
            "size": len(data),
            "stored_at": _utc_now(),
        }
        self._write_index(index)
        return digest

    def get(self, key: str) -> bytes:
        index = self._read_index()
        entry = index["keys"].get(key)
        if entry is None:
            raise KeyError(f"Chave ausente no vault local: {key}")
        object_path = self._object_path(entry["sha256"])
        if not object_path.exists():
            raise KeyError(f"Objeto CAS ausente para {key}: {entry['sha256']}")
        data = object_path.read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        if actual != entry["sha256"]:
            raise LedgerIntegrityError(
                f"Objeto adulterado no vault local (chave {key}): "
                f"SHA-256 esperado {entry['sha256']}, encontrado {actual}."
            )
        return data

    def exists(self, key: str) -> bool:
        index = self._read_index()
        return key in index["keys"]

    def list_keys(self, prefix: str = "") -> List[str]:
        index = self._read_index()
        return sorted(k for k in index["keys"] if k.startswith(prefix))

    def snapshot_keys(self) -> List[str]:
        """Chaves de snapshot do ledger, mais recentes primeiro."""
        keys = [k for k in self.list_keys(LEDGER_SNAPSHOT_PREFIX)]
        return sorted(keys, reverse=True) + ([LEDGER_LATEST_KEY] if self.exists(LEDGER_LATEST_KEY) else [])


class GitHubStateBranchBackend(StorageBackend):
    """Backup via GitHub Contents API no branch de estado (custo zero).

    Usa POST/PUT /repos/{owner}/{repo}/contents/{path} no branch configurado.
    Sem token ou sem rede, is_available() é False e o vault degrada para o
    próximo backend - comportamento offline-first, nunca exceção não tratada.
    """

    name = "github-state-branch"

    def __init__(
        self,
        token: Optional[str],
        owner: Optional[str],
        repo: Optional[str],
        branch: str = "automaton-state",
        api_base: str = "https://api.github.com",
        timeout: float = 15.0,
        opener: Optional[Any] = None,
    ) -> None:
        self._token = token
        self._owner = owner
        self._repo = repo
        self._branch = branch
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def is_available(self) -> bool:
        return bool(self._token and self._owner and self._repo)

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _contents_url(self, key: str) -> str:
        safe_path = key.lstrip("/")
        return f"{self._api_base}/repos/{self._owner}/{self._repo}/contents/{safe_path}"

    def _get_remote_sha(self, key: str) -> Optional[str]:
        request = urllib.request.Request(
            f"{self._contents_url(key)}?ref={self._branch}",
            headers=self._headers(),
            method="GET",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return payload.get("sha")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise BackendUnavailableError(
                f"GitHub Contents API indisponível (HTTP {exc.code})."
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise BackendUnavailableError(f"Sem conectividade com o GitHub: {exc}") from exc

    def put(self, key: str, data: bytes) -> str:
        if not self.is_available():
            raise BackendUnavailableError("Backend GitHub não configurado (token/owner/repo).")
        digest = hashlib.sha256(data).hexdigest()
        existing_sha = self._get_remote_sha(key)
        body: Dict[str, Any] = {
            "message": f"automaton-state: snapshot {key} ({digest[:12]})",
            "content": base64.b64encode(data).decode("ascii"),
            "branch": self._branch,
        }
        if existing_sha:
            body["sha"] = existing_sha
        request = urllib.request.Request(
            self._contents_url(key),
            data=json.dumps(body).encode("utf-8"),
            headers=self._headers(),
            method="PUT",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise BackendUnavailableError(
                f"Falha ao gravar no GitHub (HTTP {exc.code}): {detail}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise BackendUnavailableError(f"Sem conectividade com o GitHub: {exc}") from exc
        return digest

    def get(self, key: str) -> bytes:
        if not self.is_available():
            raise BackendUnavailableError("Backend GitHub não configurado (token/owner/repo).")
        request = urllib.request.Request(
            f"{self._contents_url(key)}?ref={self._branch}",
            headers=self._headers(),
            method="GET",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise KeyError(f"Chave ausente no GitHub state branch: {key}") from exc
            raise BackendUnavailableError(
                f"GitHub Contents API indisponível (HTTP {exc.code})."
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise BackendUnavailableError(f"Sem conectividade com o GitHub: {exc}") from exc
        content_b64 = payload.get("content", "")
        data = base64.b64decode(content_b64)
        # Integridade autêntica do ledger é validada pelo HMAC-SHA256 do envelope;
        # aqui garantimos apenas que o transporte não truncou o conteúdo base64.
        expected_size = payload.get("size")
        if isinstance(expected_size, int) and expected_size != len(data):
            raise LedgerIntegrityError(
                f"Objeto GitHub truncado para {key}: esperado {expected_size} bytes, "
                f"recebido {len(data)}."
            )
        return data

    def exists(self, key: str) -> bool:
        return self._get_remote_sha(key) is not None

    def list_keys(self, prefix: str = "") -> List[str]:
        if not self.is_available():
            raise BackendUnavailableError("Backend GitHub não configurado (token/owner/repo).")
        request = urllib.request.Request(
            f"{self._api_base}/repos/{self._owner}/{self._repo}/contents/?ref={self._branch}",
            headers=self._headers(),
            method="GET",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return []
            raise BackendUnavailableError(
                f"GitHub Contents API indisponível (HTTP {exc.code})."
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise BackendUnavailableError(f"Sem conectividade com o GitHub: {exc}") from exc
        names = [item.get("path", item.get("name", "")) for item in payload if isinstance(item, dict)]
        return sorted(name for name in names if name.startswith(prefix))


class R2Backend(StorageBackend):
    """Cloudflare R2 / S3 Compatible - 10 GB grátis, zero taxa de egress.

    Requer boto3 (pip install boto3) e credenciais R2. Sem elas, o vault
    degrada para os demais backends (offline-first).
    """

    name = "cloudflare-r2"

    def __init__(
        self,
        account_id: Optional[str],
        access_key_id: Optional[str],
        secret_access_key: Optional[str],
        bucket: Optional[str],
        prefix: str = "automaton-cloud",
    ) -> None:
        self._account_id = account_id
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._bucket = bucket
        self._prefix = prefix.strip("/")
        self._client: Any = None
        self._init_error: Optional[str] = None
        self._build_client()

    def _build_client(self) -> None:
        if not (self._account_id and self._access_key_id and self._secret_access_key and self._bucket):
            self._init_error = "Credenciais R2 incompletas (AUTOMATON_R2_*)."
            return
        try:
            import boto3  # type: ignore
        except ImportError:
            self._init_error = "boto3 não instalado; backend R2 indisponível."
            return
        endpoint = f"https://{self._account_id}.r2.cloudflarestorage.com"
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=self._access_key_id,
            aws_secret_access_key=self._secret_access_key,
            region_name="auto",
        )

    def is_available(self) -> bool:
        return self._client is not None

    def _object_key(self, key: str) -> str:
        return f"{self._prefix}/{key.lstrip('/')}"

    def put(self, key: str, data: bytes) -> str:
        if not self.is_available():
            raise BackendUnavailableError(self._init_error or "Backend R2 indisponível.")
        digest = hashlib.sha256(data).hexdigest()
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=self._object_key(key),
                Body=data,
                Metadata={"sha256": digest},
            )
        except Exception as exc:  # noqa: BLE001 - normaliza erros boto3/botocore
            raise BackendUnavailableError(f"Falha ao gravar no R2: {exc}") from exc
        return digest

    def get(self, key: str) -> bytes:
        if not self.is_available():
            raise BackendUnavailableError(self._init_error or "Backend R2 indisponível.")
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=self._object_key(key))
            data = response["Body"].read()
        except self._client.exceptions.NoSuchKey as exc:  # type: ignore[attr-defined]
            raise KeyError(f"Chave ausente no R2: {key}") from exc
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if "NoSuchKey" in message or "404" in message:
                raise KeyError(f"Chave ausente no R2: {key}") from exc
            raise BackendUnavailableError(f"Falha ao ler do R2: {exc}") from exc
        return data

    def exists(self, key: str) -> bool:
        if not self.is_available():
            raise BackendUnavailableError(self._init_error or "Backend R2 indisponível.")
        try:
            self._client.head_object(Bucket=self._bucket, Key=self._object_key(key))
            return True
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            if "404" in message or "NoSuchKey" in message or "Not Found" in message:
                return False
            raise BackendUnavailableError(f"Falha ao consultar o R2: {exc}") from exc

    def list_keys(self, prefix: str = "") -> List[str]:
        if not self.is_available():
            raise BackendUnavailableError(self._init_error or "Backend R2 indisponível.")
        full_prefix = self._object_key(prefix)
        keys: List[str] = []
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self._bucket, Prefix=full_prefix):
                for item in page.get("Contents", []):
                    raw_key = item["Key"]
                    if raw_key.startswith(self._prefix + "/"):
                        keys.append(raw_key[len(self._prefix) + 1 :])
        except Exception as exc:  # noqa: BLE001
            raise BackendUnavailableError(f"Falha ao listar o R2: {exc}") from exc
        return sorted(keys)


class LedgerIntegrityError(Exception):
    """Snapshot do ledger adulterado ou corrompido (HMAC-SHA256/SHA-256 inválido)."""

    def __init__(self, message: str, tampered_sources: Optional[List[Dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.tampered_sources = tampered_sources or []


@dataclass
class SyncReport:
    """Resultado do backup atômico do cofre financeiro."""

    snapshot_id: str
    sha256: str
    hmac_sha256: str
    written_to: List[str]
    failed: List[Dict[str, str]]
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "sha256": self.sha256,
            "hmac_sha256": self.hmac_sha256,
            "written_to": list(self.written_to),
            "failed": list(self.failed),
            "created_at": self.created_at,
        }


@dataclass
class RestoreReport:
    """Resultado da restauração atômica do cofre financeiro."""

    snapshot_id: str
    sha256: str
    restored_from: str
    tampered_sources: List[Dict[str, Any]]
    restored_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "sha256": self.sha256,
            "restored_from": self.restored_from,
            "tampered_sources": list(self.tampered_sources),
            "restored_at": self.restored_at,
        }


class CloudStorageVault:
    """Cofre multi-backend com assinatura HMAC-SHA256 e restauração anti-fraude."""

    def __init__(
        self,
        backends: List[StorageBackend],
        secret_key: Optional[bytes] = None,
        ledger_path: str | Path = "ledger.json",
        root_dir: str | Path = ".",
    ) -> None:
        if not backends:
            raise ValueError("O CloudStorageVault precisa de pelo menos um backend.")
        self.backends = list(backends)
        self.ledger_path = Path(ledger_path)
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        # A chave é criada **preguiçosamente**, na primeira assinatura.
        #
        # Estava a ser criada aqui, no construtor, e o efeito era este: construir
        # um cofre — mesmo para descobrir que o ledger não existe — escrevia um
        # `.hmac_key` de 32 bytes no directório de trabalho. Com o valor por
        # omissão `root_dir="."`, isso punha uma chave de assinatura na raiz do
        # repositório. Já esteve prestes a ser commitada uma vez; voltou a
        # aparecer através do `worker_entry`, cujo `run_ledger_backup` usa
        # `Path(payload.get("root_dir", "."))`.
        #
        # Uma chave passa a existir quando é necessária, não quando alguém olha
        # para o objecto.
        self._secret_key_explicita = secret_key
        self._secret_key: Optional[bytes] = secret_key
        self.last_sync: Optional[SyncReport] = None
        self.last_restore: Optional[RestoreReport] = None

    # ------------------------------------------------------------------
    # Chave HMAC
    # ------------------------------------------------------------------
    def _key_file(self) -> Path:
        return self.root_dir / "storage" / "cloud_vault" / ".hmac_key"

    @property
    def _chave(self) -> bytes:
        """A chave HMAC, criada na primeira utilização (nunca no construtor)."""
        if self._secret_key is None:
            self._secret_key = self._secret_key_explicita or self._load_or_create_key()
        return self._secret_key

    def _load_or_create_key(self) -> bytes:
        key_file = self._key_file()
        if key_file.exists():
            return key_file.read_bytes()
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_bytes(32)
        key_file.write_bytes(key)
        os.chmod(key_file, 0o600)
        return key

    # ------------------------------------------------------------------
    # Fábrica padrão (R2 -> GitHub -> Local CAS)
    # ------------------------------------------------------------------
    @classmethod
    def build_default(
        cls,
        root_dir: str | Path,
        ledger_path: Optional[str | Path] = None,
        secret_key: Optional[bytes] = None,
    ) -> "CloudStorageVault":
        root = Path(root_dir)
        env = os.environ
        backends: List[StorageBackend] = [
            R2Backend(
                account_id=env.get("AUTOMATON_R2_ACCOUNT_ID"),
                access_key_id=env.get("AUTOMATON_R2_ACCESS_KEY_ID"),
                secret_access_key=env.get("AUTOMATON_R2_SECRET_ACCESS_KEY"),
                bucket=env.get("AUTOMATON_R2_BUCKET"),
            ),
            GitHubStateBranchBackend(
                token=env.get("AUTOMATON_GITHUB_TOKEN") or env.get("GITHUB_TOKEN"),
                owner=env.get("AUTOMATON_GITHUB_OWNER"),
                repo=env.get("AUTOMATON_GITHUB_REPO"),
            ),
            LocalCASVault(root / "storage" / "cloud_vault"),
        ]
        return cls(
            backends=backends,
            secret_key=secret_key,
            ledger_path=ledger_path or (root / "ledger.json"),
            root_dir=root,
        )

    # ------------------------------------------------------------------
    # Assinatura / verificação HMAC-SHA256
    # ------------------------------------------------------------------
    def _hmac(self, data: bytes) -> str:
        return hmac.new(self._chave, data, hashlib.sha256).hexdigest()

    def sign_snapshot(self, ledger: Dict[str, Any]) -> Dict[str, Any]:
        """Constrói o envelope do snapshot: ledger canônico + SHA-256 + HMAC.

        O HMAC-SHA256 cobre o envelope completo (versão, timestamp e ledger), de modo
        que adulteração de QUALQUER byte do arquivo seja detectada na verificação.
        """
        envelope: Dict[str, Any] = {
            "version": 1,
            "created_at": _utc_now(),
            "ledger": ledger,
        }
        signed = self._signed_payload(envelope)
        envelope["sha256"] = hashlib.sha256(signed).hexdigest()
        envelope["hmac_sha256"] = self._hmac(signed)
        return envelope

    @staticmethod
    def _signed_payload(envelope: Dict[str, Any]) -> bytes:
        """Região assinada do envelope (tudo exceto os campos de verificação)."""
        return canonical_json_bytes(
            {
                "created_at": envelope.get("created_at"),
                "ledger": envelope.get("ledger"),
                "version": envelope.get("version"),
            }
        )

    def verify_snapshot(self, envelope: Dict[str, Any]) -> bool:
        """Verifica SHA-256 e HMAC-SHA256 do envelope de snapshot."""
        ledger = envelope.get("ledger")
        if not isinstance(ledger, dict):
            return False
        signed = self._signed_payload(envelope)
        digest = hashlib.sha256(signed).hexdigest()
        if envelope.get("sha256") != digest:
            return False
        return hmac.compare_digest(str(envelope.get("hmac_sha256", "")), self._hmac(signed))

    # ------------------------------------------------------------------
    # Cofre financeiro: backup
    # ------------------------------------------------------------------
    def sync_financial_ledger(self, ledger_path: Optional[str | Path] = None) -> SyncReport:
        """Gera snapshot assinado do ledger.json e grava em cada backend configurado."""
        path = Path(ledger_path) if ledger_path else self.ledger_path
        if not path.exists():
            raise FileNotFoundError(
                f"Cofre financeiro inexistente: {path}. Crie o ledger.json antes do backup."
            )
        with open(path, "rb") as handle:
            raw = handle.read()
        try:
            ledger = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise LedgerIntegrityError(f"ledger.json corrompido e não pode ser serializado: {exc}") from exc

        envelope = self.sign_snapshot(ledger)
        envelope_bytes = canonical_json_bytes(envelope)
        snapshot_id = f"snapshot-{envelope['created_at'].replace(':', '').replace('+', '-').replace('.', '-')}-{envelope['sha256'][:12]}"
        snapshot_key = f"{LEDGER_SNAPSHOT_PREFIX}{snapshot_id}"

        written: List[str] = []
        failures: List[Dict[str, str]] = []
        for backend in self.backends:
            try:
                backend.put(snapshot_key, envelope_bytes)
                backend.put(LEDGER_LATEST_KEY, envelope_bytes)
                written.append(backend.name)
            except (BackendUnavailableError, OSError) as exc:
                failures.append({"backend": backend.name, "error": str(exc)})

        if not written:
            raise BackendUnavailableError(
                f"Nenhum backend aceitou o snapshot: {failures}"
            )

        report = SyncReport(
            snapshot_id=snapshot_id,
            sha256=envelope["sha256"],
            hmac_sha256=envelope["hmac_sha256"],
            written_to=written,
            failed=failures,
        )
        self.last_sync = report
        self._persist_status()
        return report

    # ------------------------------------------------------------------
    # Cofre financeiro: restauração com detecção de fraude
    # ------------------------------------------------------------------
    def restore_financial_ledger(self, ledger_path: Optional[str | Path] = None) -> RestoreReport:
        """Restaura o ledger.json a partir do snapshot íntegro mais recente.

        Cada cópia é verificada com HMAC-SHA256. Cópias adulteradas são
        registradas em tampered_sources e NUNCA restauradas; a primeira cópia
        íntegra encontrada vence e a restauração é atômica (tmp + os.replace).
        """
        path = Path(ledger_path) if ledger_path else self.ledger_path
        tampered: List[Dict[str, Any]] = []
        last_error: Optional[str] = None

        for backend in self.backends:
            for key in self._snapshot_keys_of(backend):
                try:
                    raw = backend.get(key)
                except LedgerIntegrityError as exc:
                    tampered.append({"backend": backend.name, "key": key, "reason": str(exc)})
                    continue
                except (KeyError, BackendUnavailableError) as exc:
                    last_error = str(exc)
                    continue
                try:
                    envelope = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError) as exc:
                    tampered.append(
                        {
                            "backend": backend.name,
                            "key": key,
                            "reason": f"snapshot não é JSON válido: {exc}",
                        }
                    )
                    continue
                if not self.verify_snapshot(envelope):
                    tampered.append(
                        {
                            "backend": backend.name,
                            "key": key,
                            "reason": "HMAC-SHA256/SHA-256 mismatch: snapshot adulterado (fraude detectada)",
                        }
                    )
                    continue

                restored_bytes = json.dumps(
                    envelope["ledger"], ensure_ascii=False, indent=2, sort_keys=True
                ).encode("utf-8")
                LocalCASVault._atomic_write(path, restored_bytes)
                report = RestoreReport(
                    snapshot_id=key,
                    sha256=envelope["sha256"],
                    restored_from=backend.name,
                    tampered_sources=tampered,
                )
                self.last_restore = report
                self._persist_status()
                return report

        raise LedgerIntegrityError(
            f"Nenhum snapshot íntegro disponível para restauração. "
            f"Fontes adulteradas: {len(tampered)}. Último erro de acesso: {last_error}",
            tampered_sources=tampered,
        )

    @staticmethod
    def _snapshot_keys_of(backend: StorageBackend) -> List[str]:
        """Ordem de preferência: snapshots decrescentes + ponteiro latest."""
        try:
            keys = backend.list_keys(LEDGER_SNAPSHOT_PREFIX)
        except (BackendUnavailableError, OSError):
            return []
        ordered = sorted((k for k in keys if k.startswith(LEDGER_SNAPSHOT_PREFIX)), reverse=True)
        ordered.append(LEDGER_LATEST_KEY)
        return ordered

    # ------------------------------------------------------------------
    # Status / telemetria
    # ------------------------------------------------------------------
    def _persist_status(self) -> None:
        status_path = self.root_dir / "storage" / "cloud_vault" / "last_sync.json"
        status_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_sync": self.last_sync.to_dict() if self.last_sync else None,
            "last_restore": self.last_restore.to_dict() if self.last_restore else None,
            "backends": [backend.name for backend in self.backends],
        }
        LocalCASVault._atomic_write(status_path, canonical_json_bytes(payload))

    def status(self) -> Dict[str, Any]:
        """Telemetria do cofre para GET /api/v1/cloud/status."""
        return {
            "backends": [
                {"name": backend.name, "available": backend.is_available()}
                for backend in self.backends
            ],
            "last_sync": self.last_sync.to_dict() if self.last_sync else None,
            "last_restore": self.last_restore.to_dict() if self.last_restore else None,
            "ledger_path": str(self.ledger_path),
        }

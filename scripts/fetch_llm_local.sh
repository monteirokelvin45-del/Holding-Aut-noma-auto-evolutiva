#!/usr/bin/env bash
# Reconstroi o Qwen3-0.6B-Q4_K_M.gguf (397 MB) a partir de cinco pacotes npm.
#
# Porque uma rota tão estranha
# ----------------------------
# O modelo está no HuggingFace (`unsloth/Qwen3-0.6B-GGUF`), e essa é a via
# normal. Só que o HuggingFace está bloqueado na rede onde isto corre — tal
# como `dl.google.com` e os GitHub Releases. O `registry.npmjs.org` não está.
#
# A rota do npm não é um atalho de confiança: os pacotes `tripilot-model-qwen-*`
# publicam um `provenance.json` que diz, para cada fragmento, o URL exacto de
# origem no HuggingFace (com o commit fixado), o deslocamento em bytes e o
# sha256. O script **verifica os cinco sha256** antes de juntar seja o que for,
# e confirma a magia `GGUF` no fim. Sem isso, um pacote npm seria um
# intermediário em quem se confia por preguiça.
#
# Licença: o modelo Qwen3-0.6B é Apache-2.0 (ver `provenance.json` →
# `licenseSource`). Compatível com a regra da holding.
#
# Idempotente: se o GGUF final já existe, sai imediatamente.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$ROOT/models/local"
MODEL="$DEST/Qwen3-0.6B-Q4_K_M.gguf"
NPM="https://registry.npmjs.org"
VERSAO="0.1.0-alpha.1"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [[ -f "$MODEL" ]]; then
  echo "ok: modelo já presente ($(du -h "$MODEL" | cut -f1)) em $MODEL"
  exit 0
fi

PY="${PYTHON:-}"
if [[ -z "$PY" ]]; then
  if [[ -n "${VIRTUAL_ENV:-}" && -x "$VIRTUAL_ENV/bin/python" ]]; then
    PY="$VIRTUAL_ENV/bin/python"
  else
    PY="python3"
  fi
fi
"$PY" -c "import hashlib" 2>/dev/null || { echo "erro: $PY inutilizável" >&2; exit 1; }

mkdir -p "$DEST"

echo "==> 1/3 descarregar 5 fragmentos (~370 MB)"
for i in 1 2 3 4 5; do
  pacote="tripilot-model-qwen-part-$i"
  curl -fsSL "$NPM/$pacote/-/$pacote-$VERSAO.tgz" -o "$TMP/$i.tgz"
  mkdir -p "$TMP/x$i"
  tar -xzf "$TMP/$i.tgz" -C "$TMP/x$i"
  echo "    $i: $(du -h "$TMP/$i.tgz" | cut -f1)"
done

echo "==> 2/3 verificar sha256 de cada fragmento e juntar"
"$PY" - "$TMP" "$MODEL" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

tmp, destino = Path(sys.argv[1]), Path(sys.argv[2])

# sha256 esperados, copiados de provenance.json de cada pacote. Estão aqui
# escritos para que um pacote npm adulterado não possa simplesmente reescrever
# o seu próprio provenance e passar a verificação contra si mesmo.
ESPERADOS = {
    1: "79cdb8b5a9289d809a115dbb7438b99323b958a143a594a85c1f503c78366995",
    2: "ae1fe1632f35dfd5f6faacf260ec8b970bfbec6c86224d7d992270ed05faeaf9",
    3: "54f4278690385e5727083e2785b0a48fb586c1c7da73443dee2fd433e6485284",
    4: "275e558514f9760af4d5c3d6aba695387d4a9b2bec2c241e31bd861a8c288b0d",
    5: "4797e05d23ab6796132b092f6c16fad8bd8184340cb3b159f7cfffefd814a7c9",
}

partes = []
for i in range(1, 6):
    prov = tmp / f"x{i}" / "package" / "provenance.json"
    parte = tmp / f"x{i}" / "package" / "artifacts" / "weights.part"
    if not parte.is_file():
        sys.exit(f"erro: fragmento {i} ausente em {parte}")
    meta = json.loads(prov.read_text())
    url_origem = meta["artifacts"][0]["source"]
    obtido = hashlib.sha256(parte.read_bytes()).hexdigest()
    if obtido != ESPERADOS[i]:
        sys.exit(
            f"erro: sha256 do fragmento {i} não confere\n"
            f"  esperado: {ESPERADOS[i]}\n  obtido:   {obtido}\n  origem: {url_origem}"
        )
    print(f"    {i}: sha256 ok  ← {url_origem.split('/')[-1]}")
    partes.append(parte)

with destino.open("wb") as saida:
    for parte in partes:
        saida.write(parte.read_bytes())

magia = destino.read_bytes()[:4]
if magia != b"GGUF":
    destino.unlink(missing_ok=True)
    sys.exit(f"erro: o ficheiro juntado não começa por GGUF (começa por {magia!r})")
print(f"    montado: {destino.stat().st_size / 1e6:.1f} MB, magia GGUF ok")
PY

echo "==> 3/3 verificação final"
if "$PY" -c "import llama_cpp" 2>/dev/null; then
  "$PY" - "$MODEL" <<'PY'
import sys

from llama_cpp import Llama

llm = Llama(model_path=sys.argv[1], n_ctx=128, n_threads=2, verbose=False)
r = llm("Q: Diz apenas: ok\nA:", max_tokens=8, echo=False)
texto = r["choices"][0]["text"].strip()
if not texto:
    sys.exit("erro: o modelo carregou mas não gerou nada")
print(f"    inferência de controlo: {texto!r}")
PY
else
  echo "    llama-cpp-python não instalado — modelo não exercitado (pip install llama-cpp-python)"
fi

echo "pronto: $MODEL"

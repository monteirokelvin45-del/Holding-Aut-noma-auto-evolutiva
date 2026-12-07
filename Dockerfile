# =============================================================================
# Backend da holding — imagem mínima, para alojamento permanente e gratuito.
#
# ## Porque existe
#
# O backend só sabia correr de duas maneiras: no runner do GitHub (que morre
# ao fim de 90-360 minutos) ou num computador do utilizador (que ele não tem).
# Em ambos os casos o endereço muda a cada arranque, e o APK ficava a pedir
# para colar um URL à mão. Isso não é um produto — é uma sessão de depuração.
#
# Uma imagem de contentor corre em qualquer alojamento que aceite Docker, e
# quase todos os que têm nível gratuito aceitam. O endereço passa a ser fixo:
# um nome de domínio que os títulos publicados no repositório podem guardar.
#
# ## Tamanho
#
# `python:3.12-slim` + 6 dependências. Sem torch, sem transformers, sem CUDA:
# o motor GGUF local não cabe num alojamento gratuito e não é necessário lá —
# o router já cai para heurística quando não há modelo, e diz que caiu.
# =============================================================================
FROM python:3.12-slim

# `curl` serve para o healthcheck do contentor: sem ele, o alojamento não
# consegue distinguir «a app arrancou» de «a app está a aceitar ligações».
# `tini` recolhe os processos filhos (o uvicorn deixa workers pendurados num
# SIGTERM sem um init a sério).
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl tini \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8000

WORKDIR /app

# As dependências primeiro, sozinhas: assim uma alteração de código não
# invalida a camada de pip e o rebuild leva segundos em vez de minutos.
COPY requirements-deploy.txt ./
RUN pip install --no-cache-dir -r requirements-deploy.txt

COPY backend ./backend
COPY scripts ./scripts

# O cofre é escrito em tempo de execução. Criá-lo aqui com o dono certo evita
# o erro mais comum destes alojamentos: um volume montado como root onde a
# app, a correr como utilizador normal, não consegue escrever.
RUN mkdir -p /app/vault_data && chown -R 1000:1000 /app/vault_data \
    && useradd -u 1000 -m holding

USER holding

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT}/health" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT}"]

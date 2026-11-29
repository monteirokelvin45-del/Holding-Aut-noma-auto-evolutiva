#!/usr/bin/env python3
"""Arranca o backend para testar o APK num telemóvel verdadeiro.

O problema que isto resolve
---------------------------
Depois de comprar um telefone novo e instalar o APK, aparece o ecrã «Ligar
ao backend» a pedir um endereço. Nesse momento a pergunta é sempre a mesma:
*que endereço escrevo?* A resposta depende do IP do computador na rede de
casa, que muda com DHCP, e o token também tem de bater certo.

Este script faz as três coisas que faltam:

  1. descobre o IP da rede local (o que o telefone consegue alcançar);
  2. escolhe um token (ou usa o que estiver no ambiente);
  3. arranca o backend em `0.0.0.0` e imprime um bloco pronto a copiar:
     endereço, token, e um QR code ASCII para não ter de escrever nada.

Modo `--tunel`
--------------
Se o telefone não estiver na mesma Wi-Fi (dados móveis, outra rede), o IP da
LAN não serve. O `--tunel` tenta `cloudflared` e, ao encontrar, imprime o URL
`https://...trycloudflare.com` — que funciona de qualquer sítio e já é HTTPS,
portanto dispensa a regra de «HTTP só em rede local».

Porque não há valor por omissão inventado: um token fixo no código é um token
que fica em todos os repositórios que copiarem o ficheiro. Se não for dado,
gera-se um aleatório e imprime-se — o utilizador vê-o e pode guardá-lo.

Uso:
    python scripts/servir_para_apk.py
    python scripts/servir_para_apk.py --porta 8000 --token o-meu-token
    python scripts/servir_para_apk.py --tunel
    python scripts/servir_para_apk.py --sem-arrancar   # só descobrir o IP
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# ==========================================================================
# Descoberta de rede
# ==========================================================================
def ip_da_rede() -> str:
    """IP que o telefone consegue alcançar.

    Truque padrão e o único fiável sem dependências: abrir um socket UDP
    para um endereço externo *não envia nada* (UDP não faz handshake), mas
    obriga o kernel a escolher a interface de saída — e é essa a que o
    telefone vê. Se falhar, cai no hostname.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    finally:
        s.close()


def ip_publico_util(ip: str) -> bool:
    """Um endereço só serve se o telefone o puder alcançar.

    `127.0.0.1` e `0.0.0.0` são fatais aqui: o telefone resolve-os para si
    próprio e a app mostra «sem ligação» sem dizer porquê. É o erro mais
    comum de quem segue um tutorial de servidor local.
    """
    if ip in ("0.0.0.0", "", "127.0.0.1", "localhost"):
        return False
    partes = ip.split(".")
    if len(partes) != 4:
        return False
    if ip.startswith("169.254."):
        return False  # link-local: interface sem DHCP
    return True


# ==========================================================================
# QR no terminal
# ==========================================================================
def qr_terminal(texto: str) -> str:
    """QR em blocos, sem dependências.

    Uma biblioteca de QR seria mais uma dependência para uma coisa que se
    usa uma vez. Se o pacote `qrcode` estiver instalado usa-se (imagem
    melhor); se não, imprime-se o texto para copiar. Não se inventa um QR
    falso — isso seria pior do que não ter nenhum.
    """
    try:
        import qrcode  # type: ignore
    except Exception:
        return ""
    qr = qrcode.QRCode(border=1)
    qr.add_data(texto)
    qr.make(fit=True)
    linhas = []
    for linha in qr.get_matrix():
        linhas.append("".join("██" if c else "  " for c in linha))
    return "\n".join(linhas)


# ==========================================================================
# Túnel
# ==========================================================================
def arrancar_tunel(porta: int) -> tuple:
    """Sobe `cloudflared` e devolve (processo, url) — ou (None, motivo).

    Lê o stderr à procura do URL: o cloudflared anuncia
    `https://xxx.trycloudflare.com` nas primeiras linhas e fica a correr.
    """
    if shutil.which("cloudflared") is None:
        return None, (
            "cloudflared não instalado. Instale com:\n"
            "  https://developers.cloudflare.com/cloudflare-one/connections/"
            "connect-networks/downloads/\n"
            "Ou use o modo local (mesma Wi-Fi que o telefone)."
        )
    proc = subprocess.Popen(
        ["cloudflared", "tunnel", "--url", f"http://127.0.0.1:{porta}", "--no-autoupdate"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    limite = time.time() + 45
    while time.time() < limite:
        linha = proc.stderr.readline() if proc.stderr else ""
        if not linha:
            if proc.poll() is not None:
                return None, "cloudflared terminou sem anunciar o túnel"
            time.sleep(0.2)
            continue
        if "trycloudflare.com" in linha:
            for pedaco in linha.split():
                if pedaco.startswith("https://") and "trycloudflare.com" in pedaco:
                    return proc, pedaco.strip()
    proc.terminate()
    return None, "cloudflared não anunciou um URL em 45 s"


# ==========================================================================
# Servidor
# ==========================================================================
def arrancar_backend(porta: int, token: str, url_anunciada: str = "") -> subprocess.Popen:
    ambiente = {
        **os.environ,
        "API_ACCESS_TOKEN": token,
        # PYTHONPATH para que `backend.main` seja importável a partir da raiz
        "PYTHONPATH": str(RAIZ),
        "PORT": str(porta),
    }
    if url_anunciada:
        # O APK recebe ESTE endereço pelo letreiro UDP. Quando há túnel, é o
        # URL público — que funciona mesmo com o telefone em dados móveis.
        ambiente["LETREIRO_URL"] = url_anunciada
    comando = [
        sys.executable,
        "-m",
        "uvicorn",
        "backend.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        str(porta),
    ]
    return subprocess.Popen(comando, cwd=str(RAIZ), env=ambiente)


def esperar_servidor(porta: int, segundos: int = 40) -> bool:
    limite = time.time() + segundos
    while time.time() < limite:
        try:
            with socket.create_connection(("127.0.0.1", porta), timeout=1):
                return True
        except OSError:
            time.sleep(0.4)
    return False


def main() -> int:
    # Sem isto, `python servir_para_apk.py > log` mostra o uvicorn a correr e
    # NENHUM endereço — o bloco fica no buffer de stdout até o processo sair.
    # Apanhado a testar: `grep TOKEN` no log dava 0 ocorrências.
    try:
        sys.stdout.reconfigure(line_buffering=True)  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        pass

    parser = argparse.ArgumentParser(description="Servir o backend para o APK")
    parser.add_argument("--porta", type=int, default=8000)
    parser.add_argument("--token", default=os.environ.get("API_ACCESS_TOKEN", ""))
    parser.add_argument("--tunel", action="store_true", help="usar cloudflared")
    parser.add_argument("--sem-arrancar", action="store_true", help="só mostrar o endereço")
    args = parser.parse_args()

    token = args.token or secrets.token_urlsafe(18)
    ip = ip_da_rede()
    endereco_local = f"http://{ip}:{args.porta}"
    endereco_emulador = f"http://10.0.2.2:{args.porta}"

    print("=" * 66)
    print("  Backend da holding — pronto para o telemóvel")
    print("=" * 66)
    if not ip_publico_util(ip):
        # Não se imprime um endereço inútil como se servisse: foi assim que
        # um `169.254.x.x` (interface sem DHCP) chegaria ao telefone e daria
        # «sem ligação» sem explicação.
        print(f"  ATENÇÃO: o IP descoberto é {ip} — link-local/loopback.")
        print("  O telemóvel NÃO o alcança. Verifique:")
        print("    - está ligado a uma Wi-Fi com DHCP?")
        print("    - o firewall deixa a porta passar?")
        print("  Ou use --tunel (funciona de qualquer rede).")
        print(f"  Endereço de referência: {endereco_local}  (provavelmente inválido)")
    else:
        print(f"  Endereço (telemóvel na mesma Wi-Fi): {endereco_local}")
    print(f"  Endereço (emulador Android):        {endereco_emulador}")
    print(f"  Token:                              {token}")
    print()
    print("  No APK: toque no ícone de ligação e escreva o endereço e o token.")
    print("  A app guarda-os; não é preciso recompilar o APK.")
    print()
    # O caso mais comum não é «falta um túnel»: é o telefone estar em dados
    # móveis. A solução mais simples não precisa de servidor nenhum —
    # o telefone passa a ser a rede.
    if not ip_publico_util(ip):
        print("  TELEMÓVEL EM DADOS MÓVEIS? O túnel não é a única saída:")
        print("    1. ligue o HOTSPOT do telemóvel;")
        print("    2. ligue o computador a esse hotspot;")
        print("    3. volte a correr este script — o IP passa a ser alcançável")
        print("       pelo telemóvel, porque a rede agora é dele.")
        print("  USB tethering também serve, e é mais estável.")
        print()

    if args.sem_arrancar:
        return 0

    # A ordem importa: o backend anuncia o URL no letreiro ao arrancar, por
    # isso o túnel tem de existir primeiro. Ao contrário, o APK receberia o
    # IP da LAN — inútil num telemóvel em dados móveis.
    tunel_proc = None
    url_publico = ""
    if args.tunel:
        print("\n  A abrir túnel (cloudflared)...")
        tunel_proc, resultado = arrancar_tunel(args.porta)
        if tunel_proc is None:
            print(f"  Túnel indisponível: {resultado}")
            if ip_publico_util(ip):
                print("  (o modo local continua: telefone na mesma Wi-Fi)")
            else:
                print("  ERRO: sem túnel E sem rede local, o telemóvel não alcança nada.")
                return 2
        else:
            url_publico = resultado
            print(f"  URL público: {url_publico}")

    backend = arrancar_backend(args.porta, token, url_anunciada=url_publico)
    if not esperar_servidor(args.porta):
        print("\n  ERRO: o backend não respondeu em 40 s.")
        print("  Veja o erro acima. Causa comum: módulo em falta.")
        backend.terminate()
        return 1

    print("\n  Backend a responder. Ctrl+C para parar.")

    # Mostrar o que o APK vai receber pelo letreiro
    if url_publico:
        bloco = qr_terminal(url_publico)
        if bloco:
            print(bloco)
        print("  Escreva este URL no APK (funciona em Wi-Fi ou 4G).")
    else:
        print("  O APK na mesma Wi-Fi descobre o endereço sozinho (letreiro UDP).")

    try:
        while backend.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n  a encerrar...")
    finally:
        backend.terminate()
        if tunel_proc is not None:
            tunel_proc.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""
Ferramenta de linha de comando para achar e gerar cortes de Reels a partir
de videos do YouTube (ou arquivos locais).

Uso tipico (2 passos):

1) Transcrever com timestamps e buscar os melhores trechos:

   python cortar_reels.py analisar "https://www.youtube.com/live/XXXX" --buscar "STF,vaga,demora"

   Gera <titulo>.transcricao.json e <titulo>.transcricao.txt com timestamps
   e imprime os trechos que contem as palavras buscadas.

2) Gerar o corte em formato Reels (1080x1920, 9:16):

   python cortar_reels.py cortar "https://www.youtube.com/live/XXXX" --inicio 1:23:45 --fim 1:24:40 --saida corte_stf.mp4

   Por padrao o video e centralizado sobre um fundo desfocado. Use
   --modo crop para corte central preenchendo a tela toda.

Requisitos: ffmpeg no PATH, yt-dlp e groq instalados (requirements.txt),
GROQ_API_KEY no .env (mesma chave usada pelo app).
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

APP_DIR = Path(__file__).parent
load_dotenv(APP_DIR / ".env", override=True)

_local_ytdlp = APP_DIR / "venv" / "bin" / "yt-dlp"
YTDLP_BIN = str(_local_ytdlp) if _local_ytdlp.exists() else (shutil.which("yt-dlp") or "yt-dlp")

# Duracao de cada pedaco de audio enviado ao Whisper (segundos).
# 10 min a 64kbps mono ~ 4.7 MB, bem abaixo do limite da API.
CHUNK_SECONDS = 600


def falhar(msg):
    print("ERRO: " + msg, file=sys.stderr)
    sys.exit(1)


def hms_para_segundos(txt):
    """Aceita '95', '1:35', '1:02:35' e retorna segundos (float)."""
    partes = str(txt).strip().split(":")
    try:
        partes = [float(p) for p in partes]
    except ValueError:
        falhar("Tempo invalido: %r (use segundos, MM:SS ou HH:MM:SS)" % txt)
    seg = 0.0
    for p in partes:
        seg = seg * 60 + p
    return seg


def segundos_para_hms(seg):
    seg = int(seg)
    h, resto = divmod(seg, 3600)
    m, s = divmod(resto, 60)
    if h:
        return "%d:%02d:%02d" % (h, m, s)
    return "%d:%02d" % (m, s)


def rodar(cmd, timeout=None):
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        falhar("Comando falhou (%s):\n%s" % (cmd[0], result.stderr[-2000:]))
    return result


def baixar_audio(url, destino):
    """Baixa apenas o audio (rapido, mesmo para lives longas)."""
    print("Baixando audio de %s ..." % url)
    saida = os.path.join(destino, "audio.%(ext)s")
    rodar([
        YTDLP_BIN, "-f", "bestaudio/best",
        "-x", "--audio-format", "mp3", "--audio-quality", "64k",
        "-o", saida, "--no-playlist", url,
    ])
    arquivos = list(Path(destino).glob("audio.*"))
    if not arquivos:
        falhar("yt-dlp nao gerou o arquivo de audio.")
    return str(arquivos[0])


def titulo_do_video(url):
    result = rodar([YTDLP_BIN, "--skip-download", "--no-playlist", "--print", "title", url])
    titulo = result.stdout.strip().split("\n")[-1]
    return re.sub(r"[^\w\s-]", "", titulo).strip().replace(" ", "_")[:80] or "video"


def dividir_audio(audio_path, destino):
    """Divide o audio em pedacos de CHUNK_SECONDS para caber no limite da API."""
    padrao = os.path.join(destino, "parte_%04d.mp3")
    rodar([
        "ffmpeg", "-i", audio_path, "-vn", "-f", "segment",
        "-segment_time", str(CHUNK_SECONDS),
        "-ac", "1", "-b:a", "64k", "-y", padrao,
    ])
    return sorted(Path(destino).glob("parte_*.mp3"))


def transcrever_com_timestamps(audio_path, api_key):
    """Transcreve com Whisper (Groq) retornando segmentos com inicio/fim."""
    from groq import Groq
    client = Groq(api_key=api_key)

    segmentos = []
    with tempfile.TemporaryDirectory() as tmp:
        partes = dividir_audio(audio_path, tmp)
        total = len(partes)
        for i, parte in enumerate(partes):
            offset = i * CHUNK_SECONDS
            print("Transcrevendo parte %d/%d (a partir de %s)..."
                  % (i + 1, total, segundos_para_hms(offset)))
            with open(parte, "rb") as f:
                resp = client.audio.transcriptions.create(
                    model="whisper-large-v3",
                    file=f,
                    language="pt",
                    response_format="verbose_json",
                )
            for s in resp.segments:
                segmentos.append({
                    "inicio": round(s["start"] + offset, 2),
                    "fim": round(s["end"] + offset, 2),
                    "texto": s["text"].strip(),
                })
    return segmentos


def salvar_transcricao(segmentos, base):
    json_path = base + ".transcricao.json"
    txt_path = base + ".transcricao.txt"
    Path(json_path).write_text(
        json.dumps(segmentos, ensure_ascii=False, indent=2), encoding="utf-8")
    linhas = ["[%s] %s" % (segundos_para_hms(s["inicio"]), s["texto"]) for s in segmentos]
    Path(txt_path).write_text("\n".join(linhas), encoding="utf-8")
    print("Transcricao salva em:\n  %s\n  %s" % (txt_path, json_path))
    return json_path


def normalizar(texto):
    tabela = str.maketrans("áàãâäéèêëíìîïóòõôöúùûüç", "aaaaaeeeeiiiiooooouuuuc")
    return texto.lower().translate(tabela)


def buscar_trechos(segmentos, palavras, contexto=2):
    """Imprime segmentos que contem qualquer palavra-chave, com contexto."""
    palavras = [normalizar(p.strip()) for p in palavras if p.strip()]
    achados = []
    for i, s in enumerate(segmentos):
        texto = normalizar(s["texto"])
        if any(p in texto for p in palavras):
            achados.append(i)

    if not achados:
        print("Nenhum trecho encontrado com: %s" % ", ".join(palavras))
        return

    # Agrupar indices proximos num mesmo bloco
    blocos = []
    for i in achados:
        ini, fim = max(0, i - contexto), min(len(segmentos) - 1, i + contexto)
        if blocos and ini <= blocos[-1][1] + 1:
            blocos[-1][1] = fim
        else:
            blocos.append([ini, fim])

    print("\n===== %d trecho(s) candidato(s) a corte =====" % len(blocos))
    for ini, fim in blocos:
        t0 = segmentos[ini]["inicio"]
        t1 = segmentos[fim]["fim"]
        print("\n--- %s ate %s (duracao ~%ds) ---"
              % (segundos_para_hms(t0), segundos_para_hms(t1), int(t1 - t0)))
        for s in segmentos[ini:fim + 1]:
            print("[%s] %s" % (segundos_para_hms(s["inicio"]), s["texto"]))
    print("\nPara gerar um corte:")
    print('  python cortar_reels.py cortar "<url>" --inicio MM:SS --fim MM:SS --saida corte.mp4')


def baixar_trecho_video(url, inicio, fim, destino):
    """Baixa apenas o intervalo necessario do video (com folga de 5s)."""
    print("Baixando trecho do video (%s a %s)..."
          % (segundos_para_hms(inicio), segundos_para_hms(fim)))
    folga_ini = max(0, inicio - 5)
    saida = os.path.join(destino, "trecho.%(ext)s")
    rodar([
        YTDLP_BIN,
        "-f", "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "--merge-output-format", "mp4",
        "--download-sections", "*%d-%d" % (folga_ini, fim + 5),
        "--force-keyframes-at-cuts",
        "-o", saida, "--no-playlist", url,
    ])
    arquivos = list(Path(destino).glob("trecho.*"))
    if not arquivos:
        falhar("yt-dlp nao gerou o arquivo do trecho.")
    # O corte fino (inicio/fim exatos) e feito no ffmpeg em cima deste arquivo,
    # cujo tempo 0 corresponde a folga_ini no video original.
    return str(arquivos[0]), folga_ini


def gerar_reel(entrada, inicio, fim, saida, modo="blur"):
    """Converte o trecho para 1080x1920 (9:16), pronto para Reels."""
    dur = fim - inicio
    if dur <= 0:
        falhar("--fim precisa ser maior que --inicio.")
    if dur > 180:
        print("AVISO: corte com %ds; Reels aceita no maximo 3 minutos." % int(dur))

    if modo == "crop":
        filtro = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
                  "crop=1080:1920,setsar=1[v]")
    else:  # blur: video inteiro centralizado sobre fundo desfocado
        filtro = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
                  "crop=1080:1920,boxblur=20:5[bg];"
                  "[0:v]scale=1080:-2[fg];"
                  "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]")

    rodar([
        "ffmpeg", "-ss", "%.2f" % inicio, "-t", "%.2f" % dur,
        "-i", entrada,
        "-filter_complex", filtro, "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", "-y", saida,
    ])
    print("Corte gerado: %s (%.0fs, 1080x1920)" % (saida, dur))


def cmd_analisar(args):
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        falhar("GROQ_API_KEY nao configurada (defina no .env).")

    with tempfile.TemporaryDirectory() as tmp:
        if args.arquivo:
            audio = args.arquivo
            base = str(Path(args.arquivo).with_suffix(""))
        else:
            base = titulo_do_video(args.url)
            audio = baixar_audio(args.url, tmp)
        segmentos = transcrever_com_timestamps(audio, api_key)

    salvar_transcricao(segmentos, base)
    if args.buscar:
        buscar_trechos(segmentos, args.buscar.split(","))


def cmd_cortar(args):
    inicio = hms_para_segundos(args.inicio)
    fim = hms_para_segundos(args.fim)

    with tempfile.TemporaryDirectory() as tmp:
        if args.arquivo:
            gerar_reel(args.arquivo, inicio, fim, args.saida, args.modo)
        else:
            trecho, offset = baixar_trecho_video(args.url, inicio, fim, tmp)
            gerar_reel(trecho, inicio - offset, fim - offset, args.saida, args.modo)


def cmd_buscar(args):
    segmentos = json.loads(Path(args.transcricao).read_text(encoding="utf-8"))
    buscar_trechos(segmentos, args.buscar.split(","))


def main():
    parser = argparse.ArgumentParser(
        description="Acha e gera cortes de Reels a partir de videos do YouTube.")
    sub = parser.add_subparsers(dest="comando", required=True)

    p1 = sub.add_parser("analisar", help="Transcreve com timestamps e busca trechos")
    p1.add_argument("url", nargs="?", default="", help="URL do YouTube")
    p1.add_argument("--arquivo", help="Usar arquivo local de audio/video em vez de URL")
    p1.add_argument("--buscar", help="Palavras-chave separadas por virgula (ex: STF,vaga,demora)")
    p1.set_defaults(func=cmd_analisar)

    p2 = sub.add_parser("cortar", help="Gera o corte em formato Reels 9:16")
    p2.add_argument("url", nargs="?", default="", help="URL do YouTube")
    p2.add_argument("--arquivo", help="Usar arquivo local de video em vez de URL")
    p2.add_argument("--inicio", required=True, help="Tempo inicial (HH:MM:SS ou MM:SS)")
    p2.add_argument("--fim", required=True, help="Tempo final (HH:MM:SS ou MM:SS)")
    p2.add_argument("--saida", default="corte_reels.mp4", help="Arquivo de saida")
    p2.add_argument("--modo", choices=["blur", "crop"], default="blur",
                    help="blur = video inteiro com fundo desfocado; crop = corte central cheio")
    p2.set_defaults(func=cmd_cortar)

    p3 = sub.add_parser("buscar", help="Busca palavras em uma transcricao ja gerada")
    p3.add_argument("transcricao", help="Arquivo .transcricao.json gerado pelo 'analisar'")
    p3.add_argument("--buscar", required=True, help="Palavras-chave separadas por virgula")
    p3.set_defaults(func=cmd_buscar)

    args = parser.parse_args()
    if not args.arquivo and hasattr(args, "url") and not args.url and args.comando != "buscar":
        falhar("Informe a URL do video ou --arquivo.")
    args.func(args)


if __name__ == "__main__":
    main()

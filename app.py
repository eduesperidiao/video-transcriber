# -*- coding: utf-8 -*-
import sys
import os
import traceback

os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"
os.environ["LANG"] = "C.UTF-8"
os.environ["LC_ALL"] = "C.UTF-8"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

import streamlit as st
import tempfile
import subprocess
import json
import re
import urllib.request
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

# --- Carregar chaves de API ---
load_dotenv(Path(__file__).parent / ".env", override=True)


def _get_key(name):
    val = ""
    try:
        val = st.secrets.get(name, "")
    except Exception:
        pass
    if not val:
        val = os.getenv(name, "")
    if not val:
        return ""
    if isinstance(val, bytes):
        val = val.decode("utf-8", errors="ignore")
    val = val.strip()
    cleaned = ""
    for ch in val:
        if 32 <= ord(ch) < 127:
            cleaned += ch
    return cleaned


GROQ_KEY = _get_key("GROQ_API_KEY")
ANTHROPIC_KEY = _get_key("ANTHROPIC_API_KEY")

APP_VERSION = "v9"

# --- Configuracao da pagina ---
st.set_page_config(
    page_title="Transforme videos em carrosseis",
    page_icon="\U0001f3ac",
    layout="wide",
)

# --- Constantes ---
APP_DIR = Path(__file__).parent
HISTORY_FILE = APP_DIR / ".history.json"
import shutil
_local_ytdlp = APP_DIR / "venv" / "bin" / "yt-dlp"
YTDLP_BIN = str(_local_ytdlp) if _local_ytdlp.exists() else (shutil.which("yt-dlp") or "yt-dlp")
MAX_HISTORY = 5

# --- CSS customizado ---
st.markdown("""
<style>
    .block-container {
        padding-top: 2rem;
        padding-bottom: 2rem;
        max-width: 900px;
    }
    [data-testid="stSidebar"] { display: none; }
    [data-testid="collapsedControl"] { display: none; }
    .stTabs [data-baseweb="tab-list"] { gap: 8px; }
    .stTabs [data-baseweb="tab"] { padding: 8px 20px; border-radius: 6px 6px 0 0; }
    .stButton > button[kind="primary"] { border-radius: 8px; font-weight: 600; }
    .streamlit-expanderHeader { font-size: 1rem; font-weight: 600; }
    .subtitle { color: #666; font-size: 1.1rem; margin-bottom: 2rem; }
    [data-testid="stFileUploader"] div[data-testid="stFileUploaderDropzone"] div:has(> small) small {
        visibility: hidden; position: relative;
    }
    [data-testid="stFileUploader"] div[data-testid="stFileUploaderDropzone"] div:has(> small) small::after {
        content: "Limite de 200MB por arquivo"; visibility: visible; position: absolute; left: 0;
    }
    [data-testid="stFileUploaderDropzoneInstructions"] div span {
        visibility: hidden; position: relative;
    }
    [data-testid="stFileUploaderDropzoneInstructions"] div span::after {
        content: "Arraste e solte os arquivos aqui"; visibility: visible; position: absolute; left: 0; white-space: nowrap;
    }
    [data-testid="stFileUploaderDropzone"] button p {
        visibility: hidden; position: relative;
    }
    [data-testid="stFileUploaderDropzone"] button p::after {
        content: "Escolher arquivos"; visibility: visible; position: absolute; left: 0; white-space: nowrap;
    }
</style>
""", unsafe_allow_html=True)


# --- Funcoes utilitarias ---

def load_history():
    if HISTORY_FILE.exists():
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return []
    return []


def save_history(entry):
    history = load_history()
    history.insert(0, entry)
    history = history[:MAX_HISTORY]
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=True, indent=2), encoding="utf-8")


def extract_audio(video_path):
    audio_path = video_path.rsplit(".", 1)[0] + ".mp3"
    cmd = [
        "ffmpeg", "-i", video_path,
        "-vn", "-acodec", "libmp3lame", "-q:a", "4",
        "-y", audio_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("Erro ao extrair audio: " + result.stderr)
    return audio_path


def compress_audio(audio_path):
    size_mb = os.path.getsize(audio_path) / (1024 * 1024)
    if size_mb <= 24:
        return audio_path
    compressed_path = audio_path.rsplit(".", 1)[0] + "_compressed.mp3"
    cmd = [
        "ffmpeg", "-i", audio_path,
        "-b:a", "64k", "-y", compressed_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("Erro ao comprimir audio para o limite do Whisper.")
    return compressed_path


def download_video_from_url(url, output_dir):
    cmd = [
        YTDLP_BIN,
        "-f", "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "--merge-output-format", "mp4",
        "-o", os.path.join(output_dir, "%(title)s.%(ext)s"),
        "--print", "filename",
        "--no-simulate",
        url,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError("Erro ao baixar video: " + result.stderr)
    file_path = result.stdout.strip().split("\n")[-1]
    video_name = Path(file_path).stem
    return file_path, video_name


def validate_url(url):
    patterns = ["youtube.com", "youtu.be", "instagram.com", "tiktok.com"]
    return any(p in url.lower() for p in patterns)


def transcribe_audio(audio_path, api_key):
    from groq import Groq
    client = Groq(api_key=api_key)
    with open(audio_path, "rb") as f:
        response = client.audio.transcriptions.create(
            model="whisper-large-v3",
            file=f,
            language="pt",
            response_format="text",
        )
    return response


def parse_generated_content(raw_text):
    sections = {}
    markers = ["TOM", "TITULO", "LEGENDA", "CARROSSEL"]
    for marker in markers:
        pattern = rf"==={marker}===\s*(.*?)(?====\w|$)"
        match = re.search(pattern, raw_text, re.DOTALL)
        if match:
            sections[marker.lower()] = match.group(1).strip()
    if not sections:
        return {"raw": raw_text}
    return sections


def generate_content(transcription, api_key):
    prompt = (
        "Voce e um especialista em criacao de conteudo para redes sociais.\n\n"
        "Com base na transcricao de um video abaixo, faca o seguinte:\n\n"
        "1. Identifique o TOM DE VOZ predominante da transcricao\n"
        "2. Crie um TITULO curto e chamativo para o video (maximo 10 palavras)\n"
        "3. Crie uma LEGENDA para Instagram com hashtags e chamada para acao. Maximo 300 palavras.\n"
        "4. Crie um texto para CARROSSEL de Instagram seguindo estas instrucoes:\n\n"
        "INSTRUCOES DO CARROSSEL:\n"
        "- Linguagem direta, simples e natural. Frases curtas e impactantes.\n"
        "- Slide 1 (gancho): impacto imediato, tensao ou dor clara.\n"
        "- Slides 2 a 6: progressao logica, cada slide aumenta o interesse.\n"
        "- Ultimo slide: fechamento com reflexao e chamada para acao.\n"
        "- Tom confiante, direto e levemente provocador.\n"
        "- Corte tudo que pareca aula, explicacao obvia ou excesso de contexto.\n\n"
        "REGRAS:\n"
        "- NAO use emojis.\n"
        "- Responda em portugues brasileiro, com acentos e cedilhas.\n\n"
        "Transcricao do video:\n---\n"
    )

    full_prompt = prompt + transcription + (
        "\n---\n\n"
        "Responda EXATAMENTE neste formato:\n"
        "===TOM===\n[tom detectado]\n"
        "===TITULO===\n[titulo]\n"
        "===LEGENDA===\n[legenda completa com hashtags e CTA]\n"
        "===CARROSSEL===\n[carrossel completo com cada slide identificado]"
    )

    body = json.dumps({
        "model": "claude-sonnet-4-6",
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": full_prompt}],
    }, ensure_ascii=True)

    clean_key = ""
    for ch in api_key:
        if 32 <= ord(ch) < 127:
            clean_key += ch

    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body.encode("ascii"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": clean_key,
            "anthropic-version": "2023-06-01",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw_bytes = resp.read()
            result = json.loads(raw_bytes.decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise RuntimeError(
                "Chave Anthropic invalida (401). "
                "Tamanho da chave: %d chars, inicio: '%s...'. "
                "Reconfigure em Settings > Secrets no Streamlit Cloud."
                % (len(clean_key), clean_key[:12])
            )
        body_err = e.read().decode("utf-8", errors="ignore") if hasattr(e, "read") else ""
        raise RuntimeError("API Anthropic erro %d: %s" % (e.code, body_err))

    raw_text = result["content"][0]["text"]
    return parse_generated_content(raw_text)


def process_single_video(video_path, video_name, groq_key, anthropic_key, status_container):

    # Extrair audio
    with status_container.status("Extraindo audio...", expanded=True) as status:
        try:
            audio_path = extract_audio(video_path)
            audio_path = compress_audio(audio_path)
            audio_size = os.path.getsize(audio_path) / (1024 * 1024)
            status.update(label="Audio extraido (%.1f MB)" % audio_size, state="complete")
        except Exception as e:
            st.error("Erro ao extrair audio: %s" % str(e))
            return None

    # Transcrever
    with status_container.status("Transcrevendo audio...", expanded=True) as status:
        try:
            transcription = transcribe_audio(audio_path, groq_key)
            word_count = len(transcription.split())
            status.update(label="Transcricao completa (%d palavras)" % word_count, state="complete")
        except Exception as e:
            st.error("Erro na transcricao: %s" % str(e))
            return None

    # Gerar conteudo
    with status_container.status("Gerando conteudo com IA...", expanded=True) as status:
        try:
            content = generate_content(transcription, anthropic_key)
            status.update(label="Conteudo gerado com sucesso!", state="complete")
        except Exception as e:
            tb = traceback.format_exc()
            st.error("Erro ao gerar conteudo: %s\n\nTraceback:\n%s" % (str(e), tb))
            return None

    result = {
        "video_name": video_name,
        "date": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "transcription": transcription,
        "tom": content.get("tom", ""),
        "titulo": content.get("titulo", ""),
        "legenda": content.get("legenda", ""),
        "carrossel": content.get("carrossel", ""),
        "raw": content.get("raw", ""),
    }

    save_history(result)
    return result


def display_result(result, key_prefix=""):
    if result.get("raw") and not result.get("titulo"):
        st.markdown(result["raw"])
        st.code(result["raw"], language=None)
        return

    if result.get("tom"):
        st.markdown("**Tom detectado:** " + result["tom"])

    tab1, tab2, tab3, tab4 = st.tabs([
        "Transcricao", "Titulo", "Legenda", "Carrossel"
    ])

    with tab1:
        st.text_area(
            "Texto transcrito",
            result["transcription"],
            height=250,
            key=key_prefix + "_transcription",
            label_visibility="collapsed",
        )
        st.download_button(
            "Baixar transcricao (.txt)",
            result["transcription"],
            file_name="transcricao.txt",
            mime="text/plain",
            key=key_prefix + "_dl_trans",
        )

    with tab2:
        st.markdown("### " + result["titulo"])
        st.code(result["titulo"], language=None)

    with tab3:
        st.markdown(result["legenda"])
        st.divider()
        st.caption("Copiar legenda:")
        st.code(result["legenda"], language=None)

    with tab4:
        st.markdown(result["carrossel"])
        st.divider()
        st.caption("Copiar carrossel:")
        st.code(result["carrossel"], language=None)


# --- Verificar chaves ---
keys_ok = bool(GROQ_KEY and ANTHROPIC_KEY)

# --- Interface principal ---
st.title("Transforme videos em carrosseis")
st.markdown(
    '<p class="subtitle">Envie videos ou cole links e receba: transcricao, titulo, legenda e texto para carrossel.</p>',
    unsafe_allow_html=True,
)
st.caption("Versao: " + APP_VERSION)

if not keys_ok:
    st.error("As chaves de API nao estao configuradas.")
    if not GROQ_KEY:
        st.warning("GROQ_API_KEY nao encontrada")
    if not ANTHROPIC_KEY:
        st.warning("ANTHROPIC_API_KEY nao encontrada")
    st.info(
        "Configure as chaves em Settings > Secrets no Streamlit Cloud, "
        "ou no arquivo .env para uso local."
    )
    st.stop()

# Diagnostico de chaves
_ant_raw = ""
_ant_source = "nenhuma"
try:
    _ant_raw = st.secrets.get("ANTHROPIC_API_KEY", "")
    if _ant_raw:
        _ant_source = "st.secrets"
except Exception:
    pass
if not _ant_raw:
    _ant_raw = os.getenv("ANTHROPIC_API_KEY", "")
    if _ant_raw:
        _ant_source = "env"

with st.expander("Diagnostico de chaves (debug)"):
    st.text("Fonte da chave Anthropic: " + _ant_source)
    st.text("Tipo: " + str(type(_ant_raw)))
    st.text("Tamanho bruto: %d" % len(str(_ant_raw)))
    st.text("Tamanho limpo: %d" % len(ANTHROPIC_KEY))
    st.text("Primeiros 15 chars brutos: " + repr(str(_ant_raw)[:15]))
    st.text("Primeiros 15 chars limpos: " + repr(ANTHROPIC_KEY[:15]))
    st.text("GROQ tamanho: %d, inicio: %s" % (len(GROQ_KEY), GROQ_KEY[:8]))

# --- Area de entrada ---
st.subheader("Enviar videos")

uploaded_files = st.file_uploader(
    "Envie arquivos de video",
    type=["mp4", "mov", "avi", "mkv", "webm", "m4v"],
    accept_multiple_files=True,
    help="Formatos aceitos: MP4, MOV, AVI, MKV, WebM, M4V",
)

st.markdown("**Ou cole links do YouTube / Instagram / TikTok (um por linha):**")
url_input = st.text_area(
    "Links",
    placeholder="https://www.youtube.com/watch?v=...\nhttps://www.instagram.com/reel/...\nhttps://www.tiktok.com/@usuario/video/...",
    label_visibility="collapsed",
    height=100,
)

# Parsear URLs
urls = []
if url_input.strip():
    for line in url_input.strip().split("\n"):
        line = line.strip()
        if line:
            if validate_url(line):
                urls.append(line)
            else:
                st.warning("Link nao reconhecido (use YouTube, Instagram ou TikTok): " + line)

# Contagem
total_videos = len(uploaded_files) + len(urls)
if total_videos > 0:
    st.info("%d video(s) para processar" % total_videos)

# --- Processar ---
if total_videos > 0:
    if st.button("Transcrever e Gerar Conteudo", type="primary", use_container_width=True):

        results = []

        with tempfile.TemporaryDirectory() as tmp_dir:
            progress = st.progress(0, text="Iniciando processamento...")
            video_index = 0

            for uploaded_file in uploaded_files:
                video_index += 1
                progress.progress(
                    video_index / total_videos,
                    text="Processando video %d de %d: %s" % (video_index, total_videos, uploaded_file.name),
                )

                video_path = os.path.join(tmp_dir, uploaded_file.name)
                with open(video_path, "wb") as f:
                    f.write(uploaded_file.getbuffer())

                status_container = st.container()
                result = process_single_video(
                    video_path, uploaded_file.name,
                    GROQ_KEY, ANTHROPIC_KEY, status_container,
                )
                if result:
                    results.append(result)

            for url in urls:
                video_index += 1
                progress.progress(
                    video_index / total_videos,
                    text="Processando video %d de %d: %s..." % (video_index, total_videos, url[:60]),
                )

                status_container = st.container()
                with status_container.status("Baixando video...", expanded=True) as status:
                    try:
                        video_path, video_name = download_video_from_url(url, tmp_dir)
                        status.update(label="Video baixado: " + video_name, state="complete")
                    except Exception as e:
                        st.error("Erro ao baixar video de %s: %s" % (url, str(e)))
                        continue

                result = process_single_video(
                    video_path, video_name,
                    GROQ_KEY, ANTHROPIC_KEY, status_container,
                )
                if result:
                    results.append(result)

            progress.progress(1.0, text="Processamento concluido!")

        if results:
            st.divider()
            st.subheader("Resultados")

            if len(results) == 1:
                display_result(results[0], key_prefix="r0")
            else:
                for i, result in enumerate(results):
                    with st.expander(result["video_name"] + " - " + result["date"], expanded=(i == 0)):
                        display_result(result, key_prefix="r%d" % i)

            st.session_state["last_results"] = results

# --- Historico ---
st.divider()
st.subheader("Historico")

history = load_history()
if history:
    for i, entry in enumerate(history):
        label = "%s - %s" % (entry.get("date", ""), entry.get("video_name", "Video"))
        with st.expander(label):
            display_result(entry, key_prefix="h%d" % i)
else:
    st.caption("Nenhuma transcricao no historico ainda.")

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

APP_VERSION = "v10"

# --- Configuracao da pagina ---
st.set_page_config(
    page_title="Transcritor de Videos",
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


def process_single_video(video_path, video_name, groq_key, status_container):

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
            tb = traceback.format_exc()
            st.error("Erro na transcricao: %s\n\n%s" % (str(e), tb))
            return None

    result = {
        "video_name": video_name,
        "date": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "transcription": transcription,
        "word_count": len(transcription.split()),
    }

    save_history(result)
    return result


def display_result(result, key_prefix=""):
    st.text_area(
        "Texto transcrito",
        result["transcription"],
        height=300,
        key=key_prefix + "_transcription",
        label_visibility="collapsed",
    )
    col1, col2 = st.columns(2)
    with col1:
        st.download_button(
            "Baixar transcricao (.txt)",
            result["transcription"],
            file_name=result.get("video_name", "transcricao") + ".txt",
            mime="text/plain",
            key=key_prefix + "_dl_txt",
        )
    with col2:
        st.metric("Palavras", result.get("word_count", len(result["transcription"].split())))


# --- Verificar chaves ---
keys_ok = bool(GROQ_KEY)

# --- Interface principal ---
st.title("Transcritor de Videos")
st.markdown(
    '<p class="subtitle">Envie videos ou cole links e receba a transcricao completa.</p>',
    unsafe_allow_html=True,
)

if not keys_ok:
    st.error("A chave GROQ_API_KEY nao esta configurada.")
    st.info(
        "Configure em Settings > Secrets no Streamlit Cloud, "
        "ou no arquivo .env para uso local."
    )
    st.stop()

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
    if st.button("Transcrever", type="primary", use_container_width=True):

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
                    GROQ_KEY, status_container,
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
                    GROQ_KEY, status_container,
                )
                if result:
                    results.append(result)

            progress.progress(1.0, text="Pronto!")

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

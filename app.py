# -*- coding: utf-8 -*-
import sys
import os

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
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

# --- Carregar variaveis de ambiente ---
load_dotenv(Path(__file__).parent / ".env", override=True)

GROQ_KEY = os.getenv("GROQ_API_KEY", "")
ANTHROPIC_KEY = os.getenv("ANTHROPIC_API_KEY", "")

# --- Configuracao da pagina ---
st.set_page_config(
    page_title="Transforme vídeos em carrosséis",
    page_icon="🎬",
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
    /* Layout geral */
    .block-container {
        padding-top: 2rem;
        padding-bottom: 2rem;
        max-width: 900px;
    }

    /* Esconde a sidebar inteira */
    [data-testid="stSidebar"] {
        display: none;
    }
    [data-testid="collapsedControl"] {
        display: none;
    }

    /* Tabs */
    .stTabs [data-baseweb="tab-list"] {
        gap: 8px;
    }
    .stTabs [data-baseweb="tab"] {
        padding: 8px 20px;
        border-radius: 6px 6px 0 0;
    }

    /* Botao primario */
    .stButton > button[kind="primary"] {
        border-radius: 8px;
        font-weight: 600;
    }

    /* Expanders */
    .streamlit-expanderHeader {
        font-size: 1rem;
        font-weight: 600;
    }

    /* Subtitulo */
    .subtitle {
        color: #666;
        font-size: 1.1rem;
        margin-bottom: 2rem;
    }

    /* Traduz textos do file uploader */
    [data-testid="stFileUploader"] div[data-testid="stFileUploaderDropzone"] div:has(> small) small {
        visibility: hidden;
        position: relative;
    }
    [data-testid="stFileUploader"] div[data-testid="stFileUploaderDropzone"] div:has(> small) small::after {
        content: "Limite de 200MB por arquivo";
        visibility: visible;
        position: absolute;
        left: 0;
    }

    /* Traduz "Drag and drop" */
    [data-testid="stFileUploaderDropzoneInstructions"] div span {
        visibility: hidden;
        position: relative;
    }
    [data-testid="stFileUploaderDropzoneInstructions"] div span::after {
        content: "Arraste e solte os arquivos aqui";
        visibility: visible;
        position: absolute;
        left: 0;
        white-space: nowrap;
    }

    /* Traduz "Browse files" */
    [data-testid="stFileUploaderDropzone"] button p {
        visibility: hidden;
        position: relative;
    }
    [data-testid="stFileUploaderDropzone"] button p::after {
        content: "Escolher arquivos";
        visibility: visible;
        position: absolute;
        left: 0;
        white-space: nowrap;
    }

    /* Status API */
    .api-status {
        padding: 8px 16px;
        border-radius: 8px;
        font-size: 0.85rem;
        margin-bottom: 1rem;
    }
    .api-ok {
        background-color: #d4edda;
        color: #155724;
    }
    .api-error {
        background-color: #f8d7da;
        color: #721c24;
    }
</style>
""", unsafe_allow_html=True)


# --- Funcoes utilitarias ---

def load_history() -> list:
    if HISTORY_FILE.exists():
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
    return []


def save_history(entry: dict):
    history = load_history()
    history.insert(0, entry)
    history = history[:MAX_HISTORY]
    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=True, indent=2), encoding="utf-8")


def extract_audio(video_path: str) -> str:
    audio_path = video_path.rsplit(".", 1)[0] + ".mp3"
    cmd = [
        "ffmpeg", "-i", video_path,
        "-vn", "-acodec", "libmp3lame", "-q:a", "4",
        "-y", audio_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Erro ao extrair áudio: {result.stderr}")
    return audio_path


def compress_audio(audio_path: str) -> str:
    """Recomprime áudio se ultrapassar 24MB (limite do Whisper)."""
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
        raise RuntimeError("Erro ao comprimir áudio para o limite do Whisper.")
    return compressed_path


def download_video_from_url(url: str, output_dir: str) -> tuple[str, str]:
    """Baixa vídeo de YouTube ou Instagram. Retorna (caminho_do_arquivo, nome_do_video)."""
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
        raise RuntimeError(f"Erro ao baixar vídeo: {result.stderr}")
    file_path = result.stdout.strip().split("\n")[-1]
    video_name = Path(file_path).stem
    return file_path, video_name


def validate_url(url: str) -> bool:
    patterns = ["youtube.com", "youtu.be", "instagram.com", "tiktok.com"]
    return any(p in url.lower() for p in patterns)


def transcribe_audio(audio_path: str, api_key: str) -> str:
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


def parse_generated_content(raw_text: str) -> dict:
    """Faz parsing da resposta do Claude usando marcadores."""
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


def generate_content(transcription: str, api_key: str) -> dict:
    import urllib.request

    prompt = (
        "Voce e um especialista em criacao de conteudo para redes sociais.\n\n"
        "Com base na transcricao de um video abaixo, faca o seguinte:\n\n"
        "1. Identifique o TOM DE VOZ predominante da transcricao (profissional, casual, educativo, motivacional, tecnico, etc.)\n"
        "2. Crie um TITULO curto e chamativo para o video (maximo 10 palavras)\n"
        "3. Crie uma LEGENDA para Instagram/redes sociais com hashtags e chamada para acao. Maximo 300 palavras.\n"
        "4. Crie um texto para CARROSSEL de Instagram seguindo estas instrucoes rigorosas:\n\n"
        "INSTRUCOES DO CARROSSEL:\n"
        "- Linguagem: direta, simples e natural. Sem linguagem academica, tecnica ou rebuscada. Frases curtas e impactantes. Soe como alguem experiente falando, nao como um robo ensinando.\n"
        "- Slide 1 (gancho): Precisa gerar impacto imediato. Use tensao, contraste ou dor clara. Evite frases genericas ou cliches. O leitor deve pensar 'isso e sobre mim'.\n"
        "- Slides 2 a 6: Desenvolvimento com progressao logica e retencao. Cada slide deve aumentar o interesse. Nao repita ideias. Construa uma linha de raciocinio que leve a uma conclusao clara.\n"
        "- Ultimo slide: Fechamento com reflexao e chamada para acao.\n"
        "- Tom: Confiante, direto e levemente provocador. Sem agradar todo mundo. Sem suavizar demais a mensagem. Pode gerar leve desconforto.\n"
        "- Filtros obrigatorios: Corte qualquer parte que pareca aula. Corte explicacoes obvias. Corte excesso de contexto. Mantenha apenas o que gera impacto ou identificacao.\n"
        "- Objetivo: Prender atencao nos primeiros segundos, gerar identificacao profunda, aumentar percepcao de autoridade, fazer o leitor continuar ate o final.\n\n"
        "REGRAS GERAIS:\n"
        "- NAO use emojis em nenhuma parte do conteudo (nem no titulo, nem na legenda, nem no carrossel).\n"
        "- Adapte todo o conteudo ao tom de voz detectado na transcricao.\n"
        "- Responda em portugues brasileiro, com acentos e cedilhas normalmente.\n\n"
        "Transcricao do video:\n---\n"
        + transcription + "\n"
        "---\n\n"
        "Responda EXATAMENTE neste formato (use os marcadores abaixo):\n"
        "===TOM===\n[tom detectado]\n"
        "===TITULO===\n[titulo]\n"
        "===LEGENDA===\n[legenda completa com hashtags e CTA, sem emojis]\n"
        "===CARROSSEL===\n[carrossel completo com cada slide identificado]"
    )

    body = json.dumps({
        "model": "claude-sonnet-4-6",
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
    }, ensure_ascii=True)

    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=body.encode("ascii"),
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
    )

    with urllib.request.urlopen(req, timeout=120) as resp:
        result = json.loads(resp.read().decode("utf-8"))

    raw_text = result["content"][0]["text"]
    return parse_generated_content(raw_text)


def process_single_video(
    video_path: str,
    video_name: str,
    groq_key: str,
    anthropic_key: str,
    status_container,
) -> dict | None:
    """Processa um único vídeo: extrai áudio, transcreve, gera conteúdo."""

    # Extrair áudio
    with status_container.status("Extraindo áudio...", expanded=True) as status:
        try:
            audio_path = extract_audio(video_path)
            audio_path = compress_audio(audio_path)
            audio_size = os.path.getsize(audio_path) / (1024 * 1024)
            status.update(label=f"Áudio extraído ({audio_size:.1f} MB)", state="complete")
        except Exception as e:
            st.error(f"Erro ao extrair áudio: {e}")
            return None

    # Transcrever
    with status_container.status("Transcrevendo áudio...", expanded=True) as status:
        try:
            transcription = transcribe_audio(audio_path, groq_key)
            word_count = len(transcription.split())
            status.update(label=f"Transcrição completa ({word_count} palavras)", state="complete")
        except Exception as e:
            st.error(f"Erro na transcrição: {e}")
            return None

    # Gerar conteúdo
    with status_container.status("Gerando conteúdo com IA...", expanded=True) as status:
        try:
            content = generate_content(transcription, anthropic_key)
            status.update(label="Conteúdo gerado com sucesso!", state="complete")
        except Exception as e:
            st.error(f"Erro ao gerar conteúdo: {e}")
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


def display_result(result: dict, key_prefix: str = ""):
    """Exibe o resultado de um vídeo processado em abas."""
    if result.get("raw") and not result.get("titulo"):
        st.markdown(result["raw"])
        st.code(result["raw"], language=None)
        return

    if result.get("tom"):
        st.markdown(f"**Tom detectado:** {result['tom']}")

    tab1, tab2, tab3, tab4 = st.tabs([
        "Transcrição", "Título", "Legenda", "Carrossel"
    ])

    with tab1:
        st.text_area(
            "Texto transcrito",
            result["transcription"],
            height=250,
            key=f"{key_prefix}_transcription",
            label_visibility="collapsed",
        )
        st.download_button(
            "Baixar transcrição (.txt)",
            result["transcription"],
            file_name="transcricao.txt",
            mime="text/plain",
            key=f"{key_prefix}_dl_trans",
        )

    with tab2:
        st.markdown(f"### {result['titulo']}")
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
keys_ok = bool(GROQ_KEY and GROQ_KEY != "SUA_CHAVE_GROQ_AQUI"
               and ANTHROPIC_KEY and ANTHROPIC_KEY != "SUA_CHAVE_ANTHROPIC_AQUI")

# --- Interface principal ---
st.title("Transforme vídeos em carrosséis")
st.markdown(
    '<p class="subtitle">Envie vídeos ou cole links e receba: transcrição, título, legenda e texto para carrossel.</p>',
    unsafe_allow_html=True,
)

if not keys_ok:
    st.error(
        "As chaves de API não estão configuradas. "
        "Edite o arquivo `.env` na pasta do projeto com suas chaves da Groq e Anthropic."
    )
    st.stop()

# --- Área de entrada ---
st.subheader("Enviar vídeos")

uploaded_files = st.file_uploader(
    "Envie arquivos de vídeo",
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
                st.warning(f"Link não reconhecido (use YouTube, Instagram ou TikTok): {line}")

# Contagem
total_videos = len(uploaded_files) + len(urls)
if total_videos > 0:
    st.info(f"{total_videos} vídeo(s) para processar")

# --- Processar ---
if total_videos > 0:
    if st.button("Transcrever e Gerar Conteúdo", type="primary", use_container_width=True):

        results = []

        with tempfile.TemporaryDirectory() as tmp_dir:
            progress = st.progress(0, text="Iniciando processamento...")
            video_index = 0

            # Processar arquivos enviados
            for uploaded_file in uploaded_files:
                video_index += 1
                progress.progress(
                    video_index / total_videos,
                    text=f"Processando vídeo {video_index} de {total_videos}: {uploaded_file.name}",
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

            # Processar URLs
            for url in urls:
                video_index += 1
                progress.progress(
                    video_index / total_videos,
                    text=f"Processando vídeo {video_index} de {total_videos}: {url[:60]}...",
                )

                status_container = st.container()
                with status_container.status("Baixando vídeo...", expanded=True) as status:
                    try:
                        video_path, video_name = download_video_from_url(url, tmp_dir)
                        status.update(label=f"Vídeo baixado: {video_name}", state="complete")
                    except Exception as e:
                        st.error(f"Erro ao baixar vídeo de {url}: {e}")
                        continue

                result = process_single_video(
                    video_path, video_name,
                    GROQ_KEY, ANTHROPIC_KEY, status_container,
                )
                if result:
                    results.append(result)

            progress.progress(1.0, text="Processamento concluído!")

        # Exibir resultados
        if results:
            st.divider()
            st.subheader("Resultados")

            if len(results) == 1:
                display_result(results[0], key_prefix="r0")
            else:
                for i, result in enumerate(results):
                    with st.expander(f"{result['video_name']} — {result['date']}", expanded=(i == 0)):
                        display_result(result, key_prefix=f"r{i}")

            st.session_state["last_results"] = results

# --- Histórico ---
st.divider()
st.subheader("Histórico")

history = load_history()
if history:
    for i, entry in enumerate(history):
        label = f"{entry.get('date', '')} — {entry.get('video_name', 'Vídeo')}"
        with st.expander(label):
            display_result(entry, key_prefix=f"h{i}")
else:
    st.caption("Nenhuma transcrição no histórico ainda.")

"""Optional headless Streamlit page for RySRT's Japanese subtitle translation."""
from pathlib import Path
import os
import threading
import shutil
import tempfile
import streamlit as st

from ja_en import CT2Translator, MODEL_DIR, run_media, translate_srt

st.set_page_config(page_title="RySRT | Japanese → English", layout="centered")
st.title("Japanese → English subtitles")
st.caption("TinyASR + CTranslate2 INT8 · CPU · Local processing after model setup")
max_threads = max(1, min(16, int(os.getenv("RYSRT_MAX_THREADS", "4")), os.cpu_count() or 1))
threads = st.sidebar.slider("CPU threads", 1, max(2, max_threads), max_threads, disabled=max_threads == 1)
beam = st.sidebar.selectbox("Translation beam", [1, 2, 3, 4], index=2)

@st.cache_resource
def job_lock():
    return threading.Lock()
st.sidebar.caption("Prepare the models from your terminal before processing: bash install-aio.sh")
mode = st.radio("Input", ["Video / audio", "Existing Japanese SRT"], horizontal=True)
media = mode == "Video / audio"
source = st.file_uploader("Select input", type=["mp4","mkv","mov","avi","webm","mp3","wav","m4a","aac","flac","ogg"] if media else ["srt"])
if st.button("Generate English subtitles", type="primary", disabled=source is None):
    st.session_state.pop("ja_en_outputs", None)
    bar = st.progress(0.0, text="Preparing input…")
    lock = job_lock()
    if not lock.acquire(blocking=False):
        st.warning("Another job is running. Try again when it finishes.")
        st.stop()
    try:
        with tempfile.TemporaryDirectory(prefix="rysrt-web-") as folder:
            filename = Path(source.name).name
            path = Path(folder) / filename
            with path.open("wb") as file:
                source.seek(0)
                shutil.copyfileobj(source, file, 1024 * 1024)
            if media:
                ja, en, _ = run_media(path, threads=threads, translation_beam=beam, progress=lambda stage, amount: bar.progress(
                    max(0.0, min(1.0, amount * .6 if stage == "Recognizing Japanese" else .6 + amount * .4)), text=stage))
                outputs = {p.name: p.read_bytes() for p in (ja, en)}
            else:
                translated = translate_srt(path.read_text(encoding="utf-8-sig"), CT2Translator(MODEL_DIR, threads, beam),
                                           progress=lambda amount: bar.progress(amount, text="Translating…"))
                outputs = {path.stem.removesuffix(".ja") + ".en.srt": translated.encode("utf-8")}
        st.session_state.ja_en_outputs = outputs
        bar.progress(1.0, text="Complete")
    except Exception as exc:
        st.error(str(exc))
    finally:
        lock.release()
for name, data in st.session_state.get("ja_en_outputs", {}).items():
    st.download_button("Download " + name, data, file_name=name, mime="application/x-subrip")

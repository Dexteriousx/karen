"""Сервер клонированного голоса Карен (XTTS-v2, учебный некоммерческий проект).

Говорит голосом из образцов в папке voices/<язык>/*.wav:
  voices/ru/karen_reference_long.wav                       — русский
  voices/en/cbkitchen01dbb.wav, cbkitchen01dah.wav,
           cbkitchen01d3b.wav                              — английский
Русский по умолчанию говорит тембром английских образцов (оригинальная Карен): KAREN_CLONE_REF_MAP="ru:en";
своим образцом karen_reference_long.wav — KAREN_CLONE_REF_MAP="".
Казахского XTTS не знает — его озвучивает прежний голос (edge-tts) в karen_tts.py.

Модель тяжёлая (~2 ГБ, CPU/GPU), поэтому это отдельный сервис: запускается на мощном компьютере,
а сайт (Render), робот и Karen2.py ходят к нему по KAREN_CLONE_URL.

Запуск:
  python3 -m venv ~/karen-clone-env
  ~/karen-clone-env/bin/pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
  ~/karen-clone-env/bin/pip install coqui-tts fastapi "uvicorn[standard]"
  COQUI_TOS_AGREED=1 ~/karen-clone-env/bin/python web/voice_clone_server.py

Переменные: KAREN_CLONE_PORT (5005), KAREN_CLONE_TOKEN (если задан — нужен заголовок X-Karen-Token),
KAREN_VOICES_DIR (по умолчанию ../voices рядом с web/).

API: POST /tts {"text": "...", "lang": "ru"|"en"} -> audio/wav;  GET /health -> {"langs": [...]}
"""
import glob, io, os, threading, wave

os.environ.setdefault("COQUI_TOS_AGREED", "1")   # лицензия XTTS (CPML) — только некоммерческое использование

import numpy as np
import torch
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

HERE = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.environ.get("KAREN_VOICES_DIR", os.path.join(HERE, "..", "voices"))
TOKEN = os.environ.get("KAREN_CLONE_TOKEN", "")
PORT = int(os.environ.get("KAREN_CLONE_PORT", "5005"))
SR = 24000

torch.set_num_threads(max(1, os.cpu_count() or 1))
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

print("Загружаю XTTS-v2 на", DEVICE, "...")
from TTS.api import TTS  # noqa: E402
MODEL = TTS("tts_models/multilingual/multi-dataset/xtts_v2").to(DEVICE).synthesizer.tts_model

# Образцы голоса -> «отпечаток» голоса для каждого языка (считается один раз при старте)
LATENTS = {}
for lang_dir in sorted(glob.glob(os.path.join(VOICES_DIR, "*"))):
    files = sorted(glob.glob(os.path.join(lang_dir, "*.wav")))
    if files:
        lang = os.path.basename(lang_dir)
        LATENTS[lang] = MODEL.get_conditioning_latents(audio_path=files, gpt_cond_len=30, max_ref_length=60)
        print(f"Голос {lang}: {', '.join(os.path.basename(f) for f in files)}")
if not LATENTS:
    raise SystemExit(f"Нет образцов голоса в {VOICES_DIR}/<язык>/*.wav")

# Язык -> чьими образцами он говорит. По умолчанию "ru:en": русский тембром оригинальной Карен из
# английских образцов (cbkitchen) — на слух лучше русского образца. Пусто — каждый язык своими образцами.
for pair in os.environ.get("KAREN_CLONE_REF_MAP", "ru:en").split(","):
    lang, _, ref = pair.strip().partition(":")
    if lang and ref in LATENTS:
        LATENTS[lang] = LATENTS[ref]
        print(f"Голос {lang}: образцы {ref}")

_lock = threading.Lock()   # модель одна — фразы по очереди
app = FastAPI(title="Karen voice clone")


class TtsIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    lang: str = "ru"


def to_wav(samples):
    pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm)
    return buf.getvalue()


def synth(text, lang):
    gpt_latent, speaker = LATENTS[lang]
    with _lock, torch.inference_mode():
        out = MODEL.inference(text, lang, gpt_latent, speaker, temperature=0.7, enable_text_splitting=True)
    return to_wav(out["wav"])


@app.get("/health")
def health():
    return {"ok": True, "langs": sorted(LATENTS), "device": DEVICE}


@app.post("/tts")
def tts(body: TtsIn, request: Request):
    if TOKEN and request.headers.get("X-Karen-Token") != TOKEN:
        raise HTTPException(401, "bad token")
    if body.lang not in LATENTS:
        raise HTTPException(404, f"нет образцов голоса для языка {body.lang}")
    return Response(synth(body.text, body.lang), media_type="audio/wav")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)

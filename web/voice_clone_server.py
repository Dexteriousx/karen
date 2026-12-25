"""Сервер клонированного голоса Карен (XTTS-v2, учебный некоммерческий проект).

Говорит голосом из образцов в папке voices/<язык>/*.wav:
  voices/en/cbkitchen01dbb.wav, cbkitchen01dah.wav, cbkitchen01d3b.wav — оригинальная Карен.
Русский говорит тем же тембром (KAREN_CLONE_REF_MAP="ru:en" по умолчанию).
Казахского XTTS не знает — его озвучивает прежний голос (edge-tts) в karen_tts.py.

Модель тяжёлая (~2 ГБ, CPU/GPU), поэтому это отдельный сервис: запускается на мощном компьютере,
а сайт (Render), робот и Karen2.py ходят к нему по KAREN_CLONE_URL.

Запуск:
  python3 -m venv ~/karen-clone-env
  ~/karen-clone-env/bin/pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
  ~/karen-clone-env/bin/pip install coqui-tts fastapi "uvicorn[standard]" faster-whisper edge-tts
  COQUI_TOS_AGREED=1 ~/karen-clone-env/bin/python web/voice_clone_server.py

Переменные: KAREN_CLONE_PORT (5005), KAREN_CLONE_TOKEN (если задан — нужен заголовок X-Karen-Token),
KAREN_VOICES_DIR (по умолчанию ../voices рядом с web/), KAREN_CLONE_TRIM=0 — не обрезать «бормотание».

Чистка звука: XTTS, дочитав текст, иногда «бормочет» лишний слог («тони», «тоддя») — особенно по-русски
тембром английских образцов. Поэтому каждая фраза распознаётся (faster-whisper), буквы текста сопоставляются
с распознанными, и всё после последней буквы текста отрезается; затем лёгкое шумоподавление (ffmpeg).
На 10 фразах Карен лишних слов в конце стало 1 вместо 5 (замер faster-whisper small).
Нужен пакет: pip install faster-whisper.

API: POST /tts {"text": "...", "lang": "ru"|"en"} -> audio/wav;  GET /health -> {"langs": [...]}
"""
import difflib, glob, io, os, re, shutil, subprocess, threading, time, wave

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

torch.set_num_threads(max(1, (os.cpu_count() or 2) // 2))   # по ядрам, а не потокам: так быстрее
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

# Видеокарта есть, но не завелась (после сна ноутбука: «CUDA unknown error»). На процессоре фраза считается
# 30-60 с, и Карен отвечает через 2-3 минуты — лучше не работать вовсе: Карен ждёт (запасного
# писклявого голоса нет), а karen-voice-start.sh пробует снова. Считать на процессоре нарочно: KAREN_CLONE_CPU=1.
NO_GPU = 4   # код выхода: видеокарта не завелась
if DEVICE == "cpu" and shutil.which("nvidia-smi") and os.environ.get("KAREN_CLONE_CPU") != "1":
    print("Видеокарта не завелась — на процессоре голос слишком медленный, не запускаюсь", flush=True)
    raise SystemExit(NO_GPU)

# Образцы — обычные WAV: читаем через soundfile, а не torchcodec (его сборка для Pi/ARM требует CUDA и не грузится)
import soundfile as sf  # noqa: E402
import torchaudio  # noqa: E402


def _load_wav(path, *args, **kwargs):
    data, sr = sf.read(path, dtype="float32", always_2d=True)
    return torch.from_numpy(data.T.copy()), sr


torchaudio.load = _load_wav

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

# Настройки генерации: «спокойнее» стандартных — меньше лишних звуков (на 10 фразах 9 лишних слов против 14)
GEN = dict(temperature=0.3, repetition_penalty=12.0, top_k=20, top_p=0.7)

ASR = None
if os.environ.get("KAREN_CLONE_TRIM", "1") != "0":
    try:
        from faster_whisper import WhisperModel
        ASR = WhisperModel("base", device=DEVICE, compute_type="float16" if DEVICE == "cuda" else "int8")
        print("Обрезка «бормотания»: включена")
    except Exception as e:
        print("Обрезка «бормотания» выключена (нет faster-whisper?):", e)

_lock = threading.Lock()   # модель одна — фразы по очереди

# Казахский. XTTS его не знает, а читать казахский через русские буквы — русский акцент. Поэтому фразу
# озвучивает настоящий казахский голос (edge-tts, произношение правильное), а OpenVoice v2 перекрашивает
# тембр в Карен по тем же английским образцам. Перекраска не полная (KAREN_KK_STRENGTH, по умолчанию 0.6):
# сильнее — больше похоже на Карен, но слова смазываются (на 100 % разборчивость падала с 0.99 до ~0.65).
# Выключить: KAREN_KK=0 — тогда казахский говорит прежним голосом (karen_tts.py).
KK_VOICE = os.environ.get("KAREN_KK_VOICE", "kk-KZ-AigulNeural")
KK_STRENGTH = float(os.environ.get("KAREN_KK_STRENGTH", "0.6"))
KK_VC = None
if os.environ.get("KAREN_KK", "1") != "0" and "en" in LATENTS:
    try:
        from TTS.api import TTS as _TTS
        _ov = _TTS("voice_conversion_models/multilingual/multi-dataset/openvoice_v2").to(DEVICE)
        KK_VC = _ov.voice_converter.vc_model
        KK_VC.tau = 0.0   # без случайного шума — слова чётче
        KK_SR = _ov.voice_converter.output_sample_rate
        KK_TGT = KK_VC._extract_target_se(sorted(glob.glob(os.path.join(VOICES_DIR, "en", "*.wav"))))
        print(f"Казахский: edge-tts {KK_VOICE} + OpenVoice, перекраска {KK_STRENGTH:.0%}")
    except Exception as e:
        print("Казахский голосом Карен выключен (нет OpenVoice?):", e)


def synth_kk(text):
    import asyncio, edge_tts
    from scipy.signal import resample_poly

    async def get():
        return b"".join([c["data"] async for c in edge_tts.Communicate(text, KK_VOICE).stream() if c["type"] == "audio"])
    t0 = time.time()
    mp3 = asyncio.run(get())
    t1 = time.time()
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1", "-ar", str(KK_SR), "pipe:1"],
                       input=mp3, capture_output=True, check=True)
    src = torch.from_numpy(np.frombuffer(r.stdout, dtype=np.float32).copy())
    with _lock, torch.inference_mode():
        src_se, spec = KK_VC.extract_se(src)
        tgt = src_se + KK_STRENGTH * (KK_TGT - src_se)
        out = KK_VC.inference(spec, {"g_src": src_se, "g_tgt": tgt})["model_outputs"][0, 0].float().cpu().numpy()
    print(f"[kk] {len(text)} симв -> {len(out) / KK_SR:.1f} с звука за {time.time() - t0:.1f} с "
          f"(edge-tts {t1 - t0:.1f}, перекраска {time.time() - t1:.1f})", flush=True)
    return to_wav(resample_poly(out, SR, KK_SR))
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


def _letters(t):
    return re.sub(r"[^a-zа-я0-9]", "", t.lower().replace("ё", "е"))


def text_end(words, text):
    """words: [(слово, начало, конец)] из распознавания -> секунда, где кончается текст (None — не нашли).
    Сопоставляем по буквам, а не словам: «бормотание» часто прилипает к последнему слову («я» -> «ядони»)."""
    chars, times = [], []
    for w, a, b in words:
        lw = _letters(w)
        for i, ch in enumerate(lw):   # время внутри слова — равномерно по буквам
            chars.append(ch)
            times.append(a + (b - a) * (i + 1) / len(lw))
    target = _letters(text)
    if not chars or not target:
        return None
    blocks = [b for b in difflib.SequenceMatcher(None, target, "".join(chars), autojunk=False).get_matching_blocks()
              if b.size]
    if not blocks or sum(b.size for b in blocks) < 0.5 * len(target):
        return None   # распознали что-то совсем другое — не трогаем
    last = blocks[-1]
    end = last.b + last.size - 1 + (len(target) - (last.a + last.size))   # + не совпавший хвост текста
    return times[min(end, len(chars) - 1)]


def trim_tail(wav, text, lang):
    from scipy.signal import resample_poly
    segs, _ = ASR.transcribe(resample_poly(wav, 2, 3), language=lang, word_timestamps=True, beam_size=1,
                             condition_on_previous_text=False)
    end = text_end([(w.word, w.start, w.end) for s in segs for w in s.words], text)
    if end is None:
        return wav
    out = wav[:min(len(wav), int((end + 0.12) * SR))].copy()
    fade = min(len(out), int(0.05 * SR))
    out[-fade:] *= np.linspace(1, 0, fade)
    return out


def denoise(wav):
    pcm = (np.clip(wav, -1, 1) * 32767).astype("<i2").tobytes()
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", "pipe:0",
                        "-af", "highpass=f=70,afftdn=nf=-30", "-f", "s16le", "pipe:1"], input=pcm, capture_output=True)
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32767 if r.returncode == 0 and r.stdout else wav


# Произношение по-русски. Русский говорит тембром английских образцов (ru:en), и модель тянет английскую
# манеру: «Карен» звучит как «Кариен» (мягкое «ре»). Пишем так, как надо произносить; образцы не трогаем.
RU_SPELL = [
    (re.compile(r"(?<![А-Яа-яЁё])Карен(?=(?:а|у|ом|е|ы)?(?![А-Яа-яЁё]))"), "Карэн"),   # Карен, Карену... (не «Каренина»)
    (re.compile(r"(?<![А-Яа-яЁё])КАРЕН"), "КАРЭН"),
    (re.compile(r"(?<![A-Za-z])Karen(?![A-Za-z])"), "Карэн"),      # латиница внутри русской фразы
]


# Свой словарь: web/ru_pronunciation.txt (строки «как пишется = как произносить»), перечитывается при изменении
RU_DICT_FILE = os.environ.get("KAREN_RU_DICT", os.path.join(HERE, "ru_pronunciation.txt"))
_ru_dict = {"mtime": None, "rules": []}


def _ru_rules():
    try:
        mtime = os.path.getmtime(RU_DICT_FILE)
    except OSError:
        return []
    if mtime != _ru_dict["mtime"]:
        rules, n = [], 0
        with open(RU_DICT_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                src, sep, dst = line.partition("=")
                src, dst = src.strip(), dst.strip()
                if not sep or not src or not dst:
                    continue
                n += 1
                for a, b in {(src, dst), (src[0].upper() + src[1:], dst[0].upper() + dst[1:]),
                             (src[0].lower() + src[1:], dst[0].lower() + dst[1:])}:
                    rules.append((re.compile(r"(?<!\w)" + re.escape(a) + r"(?!\w)"), b))
        _ru_dict.update(mtime=mtime, rules=rules)
        print(f"Словарь произношения: записей {n}", flush=True)
    return _ru_dict["rules"]


def ru_spell(text):
    for pat, rep in RU_SPELL + _ru_rules():
        text = pat.sub(rep, text)
    return text


def synth(text, lang):
    if lang == "ru":
        text = ru_spell(text)
    gpt_latent, speaker = LATENTS[lang]
    t0 = time.time()
    with _lock, torch.inference_mode():
        t1 = time.time()
        out = MODEL.inference(text, lang, gpt_latent, speaker, enable_text_splitting=len(text) > 150, **GEN)
        wav = np.asarray(out["wav"], dtype=np.float32)
        t2 = time.time()
        if ASR is not None:
            try:
                wav = trim_tail(wav, text, lang)
            except Exception as e:
                print("Не получилось обрезать «бормотание»:", e)
    t3 = time.time()
    data = to_wav(denoise(wav))
    # замер: где теряется время (очередь — ждали другую фразу; голос — XTTS; обрезка — Whisper)
    print(f"[{lang}] {len(text)} симв -> {len(wav) / SR:.1f} с звука за {time.time() - t0:.1f} с "
          f"(очередь {t1 - t0:.1f}, голос {t2 - t1:.1f}, обрезка {t3 - t2:.1f}, чистка {time.time() - t3:.1f})", flush=True)
    return data


@app.get("/health")
def health():
    return {"ok": True, "langs": sorted(set(LATENTS) | ({"kk"} if KK_VC else set())), "device": DEVICE}


CUDA_BROKEN = 3   # код выхода: karen-voice-start.sh перезапускает сервер


@app.post("/tts")
def tts(body: TtsIn, request: Request):
    if TOKEN and request.headers.get("X-Karen-Token") != TOKEN:
        raise HTTPException(401, "bad token")
    if body.lang == "kk" and KK_VC is not None:
        try:
            return Response(synth_kk(body.text), media_type="audio/wav")
        except Exception as e:
            if DEVICE == "cuda" and "CUDA" in str(e):
                print("Видеокарта потеряла модель (сон ноутбука?) — перезапускаю сервер:", e, flush=True)
                threading.Timer(0.2, os._exit, args=(CUDA_BROKEN,)).start()
            print("Казахский голос не получился:", repr(e), flush=True)   # раньше причина была видна только Карен
            raise HTTPException(502, f"казахский голос: {e}") from None
    if body.lang not in LATENTS:
        raise HTTPException(404, f"нет образцов голоса для языка {body.lang}")
    try:
        return Response(synth(body.text, body.lang), media_type="audio/wav")
    except Exception as e:
        # После сна ноутбука видеокарта теряет состояние модели (CUDA «unspecified launch failure», Xid 31),
        # и дальше падает каждая фраза. Чинится только новым процессом — выходим, скрипт запуска поднимет заново.
        if DEVICE == "cuda" and "CUDA" in str(e):
            print("Видеокарта потеряла модель (сон ноутбука?) — перезапускаю сервер:", e, flush=True)
            threading.Timer(0.2, os._exit, args=(CUDA_BROKEN,)).start()
            raise HTTPException(503, "voice server restarting") from None
        raise


def warm_up():
    """Первая фраза после запуска считалась 25 с вместо 1-2 (видеокарта и обрезка «прогреваются») —
    Карен решала, что клон медленный, и 3 минуты говорила запасным голосом. Прогреваем до того,
    как сервер начнёт отвечать (скрипт запуска ждёт /health)."""
    t0 = time.time()
    for lang, text in (("ru", "Карен на связи, всё работает."), ("en", "Karen online.")):
        if lang in LATENTS:
            try:
                synth(text, lang)
            except Exception as e:
                print(f"Прогрев {lang} не удался:", e)
    print(f"Прогрев: {time.time() - t0:.1f} с", flush=True)


def no_power_throttling():
    """Windows 11 притормаживает процессор скрытых фоновых программ (EcoQoS). Сервер из автозапуска
    скрыт — и фраза считалась в 4 раза дольше (20 с против 5, замер 23.12.2026). Отключаем это для себя."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class PPT(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]
        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = wintypes.HANDLE
        state = PPT(1, 0x1, 0x0)   # EXECUTION_SPEED под контролем, 0 = не тормозить
        ok = k.SetProcessInformation(wintypes.HANDLE(k.GetCurrentProcess()), 4, ctypes.byref(state), ctypes.sizeof(state))
        k.SetPriorityClass(wintypes.HANDLE(k.GetCurrentProcess()), 0x8000)   # чуть выше обычного
        print("Энергосбережение Windows для сервера:", "выключено" if ok else "не удалось выключить", flush=True)
    except Exception as e:
        print("Не удалось выключить энергосбережение Windows:", e)


if __name__ == "__main__":
    no_power_throttling()
    if os.environ.get("KAREN_CLONE_WARMUP", "1") != "0":
        warm_up()
    uvicorn.run(app, host="0.0.0.0", port=PORT)

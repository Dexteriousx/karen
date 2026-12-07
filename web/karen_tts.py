"""Голос Карен: edge-tts (Светлана); голоса Gemini TTS включаются через KAREN_TTS=gemini.

Для каждой версии Карен свой голос и манера (язык Gemini узнаёт сам: казахский, русский, английский):
  real       — «Настоящая Карен»: ровный, сухой, саркастичный голос скучающего суперкомпьютера
  assistant  — «Ассистент Карен»: спокойный дружелюбный голос

Переменные окружения:
  GEMINI_API_KEY              тот же ключ, что для ответов
  KAREN_TTS_MODEL             модель голоса (по умолчанию gemini-3.8-flash-lite-tts — быстрая;
                              gemini-3.8-flash-tts — выразительнее, но медленнее)
  KAREN_VOICE_REAL            голос «Настоящей Карен» (по умолчанию Kore — Firm)
  KAREN_VOICE_ASSISTANT       голос «Ассистента» (по умолчанию Sulafat — Warm)
  KAREN_STYLE_REAL / KAREN_STYLE_ASSISTANT   манера речи (по-английски, коротко)
  KAREN_TTS=gemini            голоса Gemini; по умолчанию прежний голос edge-tts (Светлана)
  KAREN_CLONE_URL             адрес voice_clone_server.py (например http://192.168.0.10:5005): тогда
                              «Настоящая Карен» по-русски и по-английски говорит клонированным голосом
                              из voices/ru и voices/en; казахский и Ассистент — прежним голосом
  KAREN_CLONE_TOKEN           секрет сервера клона (если задан там)

Используют: app.py (сайт), robot_hw.py (динамик робота), Karen2.py (голосовая Карен).
"""
import os, re, base64, asyncio

import edge_tts

TTS_MODEL = os.environ.get("KAREN_TTS_MODEL", "gemini-3.8-flash-lite-tts")
USE_GEMINI = os.environ.get("KAREN_TTS", "edge") == "gemini" and bool(os.environ.get("GEMINI_API_KEY"))
VOICES = {
    "real": os.environ.get("KAREN_VOICE_REAL", "Kore"),
    "assistant": os.environ.get("KAREN_VOICE_ASSISTANT", "Sulafat"),
}
STYLES = {
    "real": os.environ.get("KAREN_STYLE_REAL", "deadpan, dry and sarcastic, flat monotone of a bored supercomputer"),
    "assistant": os.environ.get("KAREN_STYLE_ASSISTANT", "calm and friendly"),
}
# «Компьютерный» фильтр (ffmpeg на роботе, Web Audio в браузере): Настоящая Карен — компьютер, ей он к лицу;
# Ассистент говорит чистым голосом. Вид голоса, который возвращает speech(): "fx" — с фильтром, "clean" — без.
FX_MODES = {"real"}

# Клонированный голос (voice_clone_server.py) — только для «Настоящей Карен»
CLONE_URL = os.environ.get("KAREN_CLONE_URL", "").rstrip("/")
CLONE_TOKEN = os.environ.get("KAREN_CLONE_TOKEN", "")
CLONE_MODES = {"real"}
CLONE_LANGS = {"ru", "en"}
CLONE_TIMEOUT = float(os.environ.get("KAREN_CLONE_TIMEOUT", "60"))   # на CPU фраза считается несколько секунд

# запасные голоса edge-tts
EDGE = {"ru": "ru-RU-SvetlanaNeural", "kk": "kk-KZ-AigulNeural", "en": "en-US-JennyNeural"}
EDGE_PITCH = "+65Hz"   # подогнано под голос Карен из cbkitchen01dbb.wav (~260 Гц)
EDGE_RATE = "+5%"

KK_LETTERS = re.compile(r"[әғқңөұүһіӘҒҚҢӨҰҮҺІ]")   # буквы, которых нет в русском
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def lang_of(text, default="ru"):
    """Язык фразы: казахские буквы -> kk, больше латиницы -> en, иначе default (ru или kk)."""
    if KK_LETTERS.search(text):
        return "kk"
    if len(LATIN.findall(text)) > len(CYRILLIC.findall(text)):
        return "en"
    return default if default in ("ru", "kk") else "ru"


async def _gemini_wav(text, mode):
    """Фраза -> WAV (24 кГц, моно, 16 бит) голосом Gemini.
    Клиент — свой на каждую фразу и закрывается здесь же: робот и Karen2.py запускают каждую фразу в новом
    asyncio.run(), а общий клиент привязан к старому event loop («Event loop is closed»)."""
    from google import genai
    style = STYLES.get(mode, "")
    item = {"type": "text", "text": text}
    if style:
        item["annotations"] = [{"type": "speech_metadata", "style": style}]
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"], http_options={"api_version": "v1beta"})
    try:
        it = await asyncio.wait_for(client.aio.interactions.create(
            model=TTS_MODEL,
            input=[{"type": "user_input", "content": [item]}],
            response_format={"type": "audio", "mime_type": "audio/wav"},
            generation_config={"speech_config": [{"voice": VOICES.get(mode, VOICES["real"])}]},
        ), timeout=25)
    finally:
        await client.aio.aclose()
    audio = getattr(it, "output_audio", None)
    data = getattr(audio, "data", None)
    if not data:
        raise RuntimeError("Gemini не вернул звук")
    return base64.b64decode(data) if isinstance(data, str) else bytes(data)


async def _clone_wav(text, lang):
    """Фраза -> WAV клонированным голосом Карен."""
    import json, urllib.request
    headers = {"Content-Type": "application/json"}
    if CLONE_TOKEN:
        headers["X-Karen-Token"] = CLONE_TOKEN
    req = urllib.request.Request(CLONE_URL + "/tts", data=json.dumps({"text": text, "lang": lang}).encode(),
                                 headers=headers, method="POST")

    def get():
        with urllib.request.urlopen(req, timeout=CLONE_TIMEOUT) as r:
            return r.read()
    return await asyncio.to_thread(get)


async def _edge_iter(text, lang):
    for attempt in range(3):   # сервис edge-tts иногда отвечает «No audio received» — пробуем ещё раз
        got = False
        try:
            async for ch in edge_tts.Communicate(text, EDGE[lang], rate=EDGE_RATE, pitch=EDGE_PITCH).stream():
                if ch["type"] == "audio":
                    got = True
                    yield ch["data"]
            return
        except edge_tts.exceptions.NoAudioReceived:
            if got or attempt == 2:
                raise


async def _once(data):
    yield data


async def speech(text, default_lang="ru", mode="real"):
    """Озвучить фразу. Возвращает (вид, поток кусков звука WAV/mp3 — ffplay, ffmpeg и браузер играют оба).
    Вид: "fx" — играть через «компьютерный» фильтр, "clean" — как есть."""
    lang = lang_of(text, default_lang)
    if CLONE_URL and mode in CLONE_MODES and lang in CLONE_LANGS:
        try:   # клон уже звучит как Карен — без фильтра
            return "clean", _once(await _clone_wav(text, lang))
        except Exception as e:
            print("Ошибка клонированного голоса, говорю запасным:", e)
    if USE_GEMINI:
        try:
            wav = await _gemini_wav(text, mode)
            return ("fx" if mode in FX_MODES else "clean"), _once(wav)
        except Exception as e:
            print("Ошибка голоса Gemini, говорю запасным голосом:", e)
    return "fx", _edge_iter(text, lang)


async def speech_bytes(text, default_lang="ru", mode="real"):
    """Как speech(), но целиком: (вид, звук)."""
    kind, it = await speech(text, default_lang, mode)
    return kind, b"".join([b async for b in it])

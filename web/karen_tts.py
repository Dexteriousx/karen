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
  FISH_API_KEY                ключ Fish Audio (fish.audio/app/api-keys): тогда «Настоящая Карен» по-русски
                              и по-английски говорит готовым голосом Карен из библиотеки Fish Audio
  KAREN_FISH_VOICE            id голоса Fish Audio (из адреса fish.audio/m/<id>); по умолчанию
                              Karen Plankton (SpongeBob)
  KAREN_FISH_MODEL            модель Fish Audio (по умолчанию s3-pro-free — бесплатная для тестов; s3-pro — платная)
  KAREN_FISH_LANGS            языки для голоса Fish (по умолчанию ru,en; добавить казахский: ru,en,kk)

Используют: app.py (сайт), robot_hw.py (динамик робота), Karen2.py (голосовая Карен).
"""
import os, re, json, time, base64, asyncio, urllib.request, urllib.error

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
# казахский — тоже через сервер клона: там edge-tts + перекраска тембра в Карен (OpenVoice)
CLONE_LANGS = {l.strip() for l in os.environ.get("KAREN_CLONE_LANGS", "ru,en,kk").split(",") if l.strip()}
CLONE_TIMEOUT = float(os.environ.get("KAREN_CLONE_TIMEOUT", "60"))
# Писклявого запасного голоса нет: если сервер клона задан, Настоящая Карен говорит только каноническим голосом.
# Фразу ждём сколько нужно (от батареи ~10 с); если сервер упал или перезапускается — пробуем снова
# до KAREN_CLONE_GIVE_UP секунд, потом фразу молча пропускаем (текст остаётся в логе).
CLONE_GIVE_UP = float(os.environ.get("KAREN_CLONE_GIVE_UP", "60"))
CLONE_CHECK = float(os.environ.get("KAREN_CLONE_CHECK", "1.5"))   # сколько ждать ответа /health, с

# Готовый голос Карен из библиотеки Fish Audio — только для «Настоящей Карен».
# Голоса Fish говорят на многих языках, поэтому английская Карен может говорить и по-русски.
FISH_KEY = os.environ.get("FISH_API_KEY", "").strip()
FISH_URL = os.environ.get("KAREN_FISH_URL", "https://api.fish.audio").rstrip("/")
FISH_MODEL = os.environ.get("KAREN_FISH_MODEL", "s3-pro-free")
FISH_VOICES = {   # голоса Карен из «Губки Боба» в библиотеке Fish Audio: id -> название
    "05815a01811f423b80f7c6b852f649b1": "Karen Plankton (SpongeBob)",
    "64ae98869320464e99fce5d09a2220b6": "Snarky Karen (SpongeBob)",
}
FISH_ID = re.compile(r"[0-9a-f]{32}")
FISH_MODES = {"real"}
FISH_LANGS = {l.strip() for l in os.environ.get("KAREN_FISH_LANGS", "ru,en").split(",") if l.strip()}
FISH_TIMEOUT = float(os.environ.get("KAREN_FISH_TIMEOUT", "30"))


def fish_voice_id(text):
    """id голоса Fish Audio из id или ссылки fish.audio/m/<id> (иначе пустая строка)."""
    m = FISH_ID.search((text or "").lower())
    return m.group(0) if m else ""


fish_voice = fish_voice_id(os.environ.get("KAREN_FISH_VOICE", "")) or next(iter(FISH_VOICES))

# запасные голоса edge-tts
EDGE = {"ru": "ru-RU-SvetlanaNeural", "kk": "kk-KZ-AigulNeural", "en": "en-US-JennyNeural"}
# Без сдвига высоты: прежний сдвиг +65 Гц давал писклявый голос. Вернуть: KAREN_EDGE_PITCH=+65Hz
EDGE_PITCH = os.environ.get("KAREN_EDGE_PITCH", "+0Hz")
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


_clone_ok_at = 0.0   # когда сервер клона последний раз ответил


def _clone_alive():
    """Жив ли сервер клона: быстрый /health (на роботе сервер — на ноутбуке, который может быть выключен).
    Если сервер отвечал меньше 30 с назад, не проверяем — лишние ~50 мс на каждую фразу не нужны."""
    global _clone_ok_at
    if time.monotonic() - _clone_ok_at < 30:
        return True
    import urllib.request
    try:
        with urllib.request.urlopen(CLONE_URL + "/health", timeout=CLONE_CHECK) as r:
            r.read()
        _clone_ok_at = time.monotonic()
        return True
    except Exception:
        return False


async def _clone_wav_patient(text, lang):
    """Как _clone_wav, но при ошибке пробует снова до CLONE_GIVE_UP секунд, пока сервер жив.
    Сервер не отвечает на /health (ноутбук выключен, сервер перезапускается) — сразу ошибка, без ожидания."""
    global _clone_ok_at
    t0 = time.monotonic()
    while True:
        try:
            if not await asyncio.to_thread(_clone_alive):
                raise ConnectionError(f"сервер голоса {CLONE_URL} недоступен")
            wav = await asyncio.wait_for(_clone_wav(text, lang), max(1.0, CLONE_GIVE_UP - (time.monotonic() - t0)))
            if wav:
                _clone_ok_at = time.monotonic()
                return wav
            raise RuntimeError("пустой ответ")
        except Exception as e:
            _clone_ok_at = 0.0
            left = CLONE_GIVE_UP - (time.monotonic() - t0)
            if isinstance(e, ConnectionError) or left <= 3:
                raise RuntimeError(f"клонированный голос не ответил ({e}) — фразу пропускаю, "
                                   f"писклявым голосом не говорю") from None
            print("Клонированный голос не ответил, пробую ещё раз:", repr(e))
            await asyncio.sleep(3)


async def fish_mp3(text, lang, voice=None):
    """Фраза -> mp3 голосом из библиотеки Fish Audio (voice — id голоса, по умолчанию fish_voice)."""
    body = {"text": text, "reference_id": voice or fish_voice, "format": "mp3", "language": lang}
    req = urllib.request.Request(FISH_URL + "/v1/tts", data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": "Bearer " + FISH_KEY, "Content-Type": "application/json", "model": FISH_MODEL})

    def get():
        try:
            with urllib.request.urlopen(req, timeout=FISH_TIMEOUT) as r:
                return r.read()
        except urllib.error.HTTPError as e:   # 401 — плохой ключ, 402 — нет денег на балансе, 404 — нет такого голоса
            raise RuntimeError(f"Fish Audio {e.code}: {e.read()[:300].decode('utf-8', 'replace')}") from None
    data = await asyncio.to_thread(get)
    if not data:
        raise RuntimeError("Fish Audio не вернул звук")
    return data


def fish_status():
    """Для страницы проверки голоса: включён ли Fish, какой голос, модель и языки (без ключа)."""
    return {"on": bool(FISH_KEY), "voice": fish_voice, "voice_name": FISH_VOICES.get(fish_voice, fish_voice),
            "voices": FISH_VOICES, "model": FISH_MODEL, "langs": sorted(FISH_LANGS)}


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
    if FISH_KEY and mode in FISH_MODES and lang in FISH_LANGS:
        try:   # голос Карен из Fish Audio уже звучит как Карен — без фильтра
            return "clean", _once(await fish_mp3(text, lang))
        except Exception as e:
            print("Ошибка голоса Fish Audio, говорю запасным:", e)
    if CLONE_URL and mode in CLONE_MODES and lang in CLONE_LANGS:
        # клон уже звучит как Карен — без фильтра; запасного голоса нет (см. CLONE_GIVE_UP)
        return "clean", _once(await _clone_wav_patient(text, lang))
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

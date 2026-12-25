"""Голос Карен: клонированный голос (XTTS, voice_clone_server.py) и запасной edge-tts.

  «Настоящая Карен» по-русски и по-английски — клонированным голосом из voices/en (если сервер клона запущен
  и отвечает быстро); казахский, «Ассистент» и всё, когда клон недоступен, — edge-tts с «компьютерным» фильтром.

Переменные окружения:
  KAREN_CLONE_URL             адрес voice_clone_server.py (например http://127.0.0.1:5005); можно несколько через
                              запятую — берётся первый, который отвечает (ноутбук через туннель, ноутбук Амины…)
  KAREN_CLONE_TOKEN           секрет сервера клона (если задан там)
  KAREN_CLONE_MAX_WAIT / KAREN_CLONE_SLOW / KAREN_CLONE_PAUSE   сколько ждать клон, когда он «медленный», и на сколько
                              секунд тогда переходить на запасной голос

Используют: app.py (сайт), robot_hw.py (динамик робота), Karen2.py (голосовая Карен).
"""
import os, re, json, time, asyncio, urllib.request, urllib.error

import edge_tts

# «Компьютерный» фильтр (ffmpeg на роботе, Web Audio в браузере) — для запасного голоса.
# Вид голоса, который возвращает speech(): "fx" — с фильтром, "clean" — без (клон уже звучит как Карен).

# Клонированный голос (voice_clone_server.py) — только для «Настоящей Карен»
CLONE_URLS = [u.strip().rstrip("/") for u in os.environ.get("KAREN_CLONE_URL", "").split(",") if u.strip()]
CLONE_URL = CLONE_URLS[0] if CLONE_URLS else ""
CLONE_TOKEN = os.environ.get("KAREN_CLONE_TOKEN", "")
CLONE_MODES = {"real"}
# казахский — тоже через сервер клона: там edge-tts + перекраска тембра в Карен (OpenVoice)
CLONE_LANGS = {l.strip() for l in os.environ.get("KAREN_CLONE_LANGS", "ru,en,kk").split(",") if l.strip()}
CLONE_TIMEOUT = float(os.environ.get("KAREN_CLONE_TIMEOUT", "60"))
# Дольше этого фразу клона не ждём — говорим запасным голосом. Если сервер клона медлит (например, после сна
# ноутбука считает на процессоре: фраза ~30-60 с, ответ Карен 2-3 минуты), Карен на KAREN_CLONE_PAUSE секунд
# перестаёт к нему ходить и сразу говорит запасным голосом, а потом пробует снова.
# Канонический голос важнее скорости: от батареи фраза считается ~10 с, и Карен не должна из-за этого
# переходить на писклявый запасной голос. Запасной — только если сервер молчит или считает на процессоре.
CLONE_MAX_WAIT = float(os.environ.get("KAREN_CLONE_MAX_WAIT", "30"))
CLONE_SLOW = float(os.environ.get("KAREN_CLONE_SLOW", "25"))      # фраза дольше — сервер «медленный»
CLONE_PAUSE = float(os.environ.get("KAREN_CLONE_PAUSE", "180"))
# Только клонированный голос: запасной edge-tts не звучит никогда (решение 25.12.2026 — «старый голос вообще не нужен»).
# По умолчанию включено, если задан KAREN_CLONE_URL (робот); на сайте без клона голос по-прежнему edge-tts.
CLONE_ONLY = os.environ.get("KAREN_CLONE_ONLY", "1" if CLONE_URLS else "0") == "1"
_clone_off_until = {}   # язык -> до какого времени клон не спрашиваем (казахский ломается отдельно от ru/en)

# запасные голоса edge-tts
EDGE = {"ru": "ru-RU-SvetlanaNeural", "kk": "kk-KZ-AigulNeural", "en": "en-US-JennyNeural"}
# Без сдвига высоты: прежний +65 Гц давал писклявый голос («убери писклявый голос вообще», 25.12.2026).
# Вернуть: KAREN_EDGE_PITCH=+65Hz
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


CLONE_CHECK = float(os.environ.get("KAREN_CLONE_CHECK", "1.5"))   # сколько ждать ответа /health, с
_clone_ok_at = {}   # адрес сервера -> когда он последний раз ответил


def _clone_alive(url):
    """Жив ли сервер голоса: быстрый /health. Выключенный ноутбук в Tailscale не отказывает, а молчит —
    без этой проверки каждая фраза ждала его до KAREN_CLONE_MAX_WAIT (30 с), с повтором — около минуты.
    Ответил меньше 30 с назад — не проверяем (лишние ~50 мс на каждую фразу не нужны)."""
    if time.monotonic() - _clone_ok_at.get(url, 0.0) < 30:
        return True
    try:
        with urllib.request.urlopen(url + "/health", timeout=CLONE_CHECK) as r:
            r.read()
        _clone_ok_at[url] = time.monotonic()
        return True
    except Exception:
        return False


async def _clone_wav(text, lang):
    """Фраза -> WAV клонированным голосом Карен."""
    headers = {"Content-Type": "application/json"}
    if CLONE_TOKEN:
        headers["X-Karen-Token"] = CLONE_TOKEN
    body = json.dumps({"text": text, "lang": lang}).encode()

    def get():
        global CLONE_URL
        err = None
        for url in [CLONE_URL] + [u for u in CLONE_URLS if u != CLONE_URL]:   # сначала тот, что ответил прошлый раз
            if not _clone_alive(url):   # выключен или спит — сразу следующий, не ждём
                err = ConnectionError(f"сервер голоса {url} не отвечает")
                continue
            req = urllib.request.Request(url + "/tts", data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=min(CLONE_TIMEOUT, CLONE_MAX_WAIT)) as r:
                    data = r.read()
                _clone_ok_at[url] = time.monotonic()
                if url != CLONE_URL:
                    print("Клонированный голос:", url)
                    CLONE_URL = url
                return data
            except urllib.error.URLError as e:   # сервер выключен (Connection refused) — сразу следующий
                _clone_ok_at.pop(url, None)
                if isinstance(getattr(e, "reason", None), TimeoutError):
                    raise TimeoutError() from None
                err = e
        raise err
    return await asyncio.wait_for(asyncio.to_thread(get), CLONE_MAX_WAIT)


def clone_on(lang=None):
    now = time.monotonic()
    if lang is None:
        return all(now >= t for t in _clone_off_until.values())
    return now >= _clone_off_until.get(lang, 0.0)


def _clone_pause(why, lang):
    """Пауза только для этого языка: казахский идёт через edge-tts + OpenVoice и иногда падает —
    из-за него русский и английский клон выключаться не должны."""
    _clone_off_until[lang] = time.monotonic() + CLONE_PAUSE
    print(f"Клонированный голос ({lang}) {why} — {CLONE_PAUSE:.0f} с говорю запасным голосом на этом языке")


_edge_pitch_off_until = 0.0   # до этого времени говорим без сдвига высоты (сервис его отвергает)


async def _edge_iter(text, lang):
    """Сервис edge-tts (декабрь 2026) часто отвечает «No audio received» на запросы со сдвигом высоты
    (+65Hz: 0 из 6), а без сдвига — всегда. Поэтому: сначала голос Карен со сдвигом, отказ — сразу без сдвига,
    и 10 минут больше не тратим время на сдвиг. «Компьютерный» фильтр остаётся в любом случае."""
    global _edge_pitch_off_until
    # Сервис отказывает то одному сочетанию скорости и высоты, то другому (без закономерности) — перебираем.
    tries = [(EDGE_RATE, EDGE_PITCH)] if time.monotonic() >= _edge_pitch_off_until else []
    tries += [(EDGE_RATE, "+0Hz"), ("+0%", "+0Hz"), ("+10%", "+0Hz"), (EDGE_RATE, "+20Hz"), ("+0%", "+40Hz")]
    for n, (rate, pitch) in enumerate(tries):
        got = False
        try:
            async for ch in edge_tts.Communicate(text, EDGE[lang], rate=rate, pitch=pitch).stream():
                if ch["type"] == "audio":
                    got = True
                    yield ch["data"]
            return
        except edge_tts.exceptions.NoAudioReceived:
            if got or n == len(tries) - 1:
                raise
            if n == 0 and pitch == EDGE_PITCH:
                _edge_pitch_off_until = time.monotonic() + 600
                print(f"edge-tts не принял высоту {pitch} — 10 минут говорю без сдвига высоты")


async def _once(data):
    yield data


async def speech(text, default_lang="ru", mode="real"):
    """Озвучить фразу. Возвращает (вид, поток кусков звука WAV/mp3 — ffplay, ffmpeg и браузер играют оба).
    Вид: "fx" — играть через «компьютерный» фильтр, "clean" — как есть."""
    lang = lang_of(text, default_lang)
    if CLONE_ONLY and CLONE_URL:
        for attempt in range(2):   # туннель с ноутбука мог переподключаться — одна повторная попытка
            try:
                return "clean", _once(await _clone_wav(text, lang))
            except Exception as e:
                print(f"Клонированный голос не ответил ({type(e).__name__}: {e})")
                if attempt == 0:
                    await asyncio.sleep(3)
        raise RuntimeError("клонированный голос недоступен — фраза без звука (запасной голос выключен)")
    if CLONE_URL and mode in CLONE_MODES and lang in CLONE_LANGS and clone_on(lang):
        t0 = time.monotonic()
        try:   # клон уже звучит как Карен — без фильтра
            wav = await _clone_wav(text, lang)
            took = time.monotonic() - t0
            if took > CLONE_SLOW:
                _clone_pause(f"медленный ({took:.0f} с на фразу)", lang)
            return "clean", _once(wav)
        except (asyncio.TimeoutError, TimeoutError):
            _clone_pause(f"не ответил за {CLONE_MAX_WAIT:.0f} с", lang)
        except Exception as e:
            print("Ошибка клонированного голоса, говорю запасным:", e)
    return "fx", _edge_iter(text, lang)


async def speech_bytes(text, default_lang="ru", mode="real"):
    """Как speech(), но целиком: (вид, звук)."""
    kind, it = await speech(text, default_lang, mode)
    return kind, b"".join([b async for b in it])

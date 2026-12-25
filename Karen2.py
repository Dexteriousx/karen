import os, re, sys, json, array, time, datetime, signal, atexit, asyncio, tempfile, threading, queue, subprocess, audioop, collections
import socket
import concurrent.futures as cf
import speech_recognition as sr
from google import genai
from google.genai import types

# ---------- Кэш DNS ----------
# На хотспоте телефона поиск адреса сайта иногда висит 5 с. Запоминаем адреса: после первого раза
# ответ мгновенный, а устаревший адрес обновляется в фоне, не задерживая Карен.
_getaddrinfo = socket.getaddrinfo
_dns = {}
DNS_TTL = 300

def _dns_refresh(key, args, kw):
    try:
        _dns[key] = (time.time(), _getaddrinfo(*args, **kw))
    except OSError:
        pass   # остаётся старый адрес

def _cached_getaddrinfo(*args, **kw):
    key = (args, tuple(sorted(kw.items())))
    hit = _dns.get(key)
    if hit:
        if time.time() - hit[0] > DNS_TTL:
            _dns[key] = (time.time(), hit[1])   # чтобы не запускать обновление много раз
            threading.Thread(target=_dns_refresh, args=(key, args, kw), daemon=True).start()
        return hit[1]
    res = _getaddrinfo(*args, **kw)
    _dns[key] = (time.time(), res)
    return res

socket.getaddrinfo = _cached_getaddrinfo

# Общие модули из папки web/ репозитория: голос (karen_tts), промты двух версий Карен (karen_prompts)
# и мозг Карен — агент LangChain + Gemini (karen_agent).
# Karen2.py может лежать отдельно (~/Жүктемелер) — тогда берём из ~/karen-github/web.
for _d in (os.environ.get("KAREN_WEB_DIR", ""), os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"),
           os.path.expanduser("~/karen-github/web")):
    if _d and os.path.exists(os.path.join(_d, "karen_tts.py")):
        sys.path.insert(0, _d)
        break
import karen_tts
import karen_prompts
os.environ.setdefault("KAREN_MODEL", "gemini-3.5-flash-lite")   # быстрее, чем gemini-3.8-flash (~0.7 с против ~2 с)
import karen_agent
import karen_link

# ---------- Настройки ----------
MODEL = karen_agent.MODEL   # та же модель — для распознавания речи
# Язык, на котором Карен слушает: "ru" или "kk". Переключается голосом: «қазақша» / «орысша».
# Язык последней фразы: "kk", "ru" или "en". Карен сама узнаёт язык речи и отвечает на нём же.
LANG = os.environ.get("KAREN_LANG", "kk")   # язык приветствия и запасного распознавания
LANG_NAMES = {"kk": "казахский", "ru": "русский", "en": "английский"}
GOOGLE_CODES = {"kk": "kk-KZ", "ru": "ru-RU", "en": "en-US"}
KK_LETTERS = re.compile(r"[әғқңөұүһіӘҒҚҢӨҰҮҺІ]")   # буквы, которых нет в русском
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")

# «Компьютерный» фильтр голоса (ffmpeg) — для голоса вида "fx": Настоящая Карен и запасной edge-tts
# (см. karen_tts.py); Ассистент говорит без него. Выключить совсем: VOICE_FX = ""
VOICE_FX = ("highpass=f=170,lowpass=f=5200,aecho=0.85:0.6:11:0.22,"
            "flanger=delay=1.5:depth=1.2:regen=-20:width=35:speed=0.25,"
            "equalizer=f=1800:t=q:w=1.2:g=2.5,volume=1.1,alimiter=limit=0.9")
# Клонированный голос: динамик робота маленький и тихий — компрессор подтягивает тихие слоги, затем громкость
# и ограничитель, чтобы не хрипело (25.12.2026: «динамики такие тихие»). Выключить: KAREN_CLEAN_FX=""
CLEAN_FX = os.environ.get("KAREN_CLEAN_FX", "acompressor=threshold=-22dB:ratio=3:attack=5:release=90:makeup=8dB,"
                                            "volume=2.2,alimiter=limit=0.97")
# Музыка: то же, чуть мягче — громче без хрипа
MUSIC_FX = os.environ.get("KAREN_MUSIC_FX", "acompressor=threshold=-20dB:ratio=3:attack=10:release=200:makeup=7dB,"
                                            "volume=1.5,alimiter=limit=0.97")

client = genai.Client(
    api_key=os.environ["GEMINI_API_KEY"],
    http_options=types.HttpOptions(timeout=20000),
)

CITY = "Алматы"   # город по умолчанию для погоды и местных вопросов

# Версия Карен: "real" (Настоящая Карен) или "assistant" (Ассистент Карен). Переключается кнопкой на сайте:
# robot_hw.set_mode() пишет файл, а мы перечитываем его перед каждым ответом.
MODE_FILE = os.environ.get("KAREN_MODE_FILE", os.path.expanduser("~/.config/karen-mode"))


def read_mode():
    try:
        with open(MODE_FILE, encoding="utf-8") as f:
            return karen_prompts.norm_mode(f.read().strip())
    except OSError:
        return karen_prompts.norm_mode(os.environ.get("KAREN_MODE", ""))


# Служебные метки: из запроса ([Сейчас: ...], [Язык ответа: ...], [2026-12-19 15:31]) и метки настроения лица
TAG_RE = re.compile(r"\[\s*(?:Сейчас|Язык ответа|Now|Answer language|\d{4}-\d\d-\d\d|\d\d?[.:]\d\d|"
                    r"грусть|удивление|думает|подмигивает|злость|обычное)[^\]]*\]", re.I)


def strip_tags(text):
    return TAG_RE.sub("", text)


class Chat:
    """Разговор с агентом Карен: агент своей версии + память последних реплик."""

    def __init__(self, mode):
        # thinking "minimal" (было "low"): первая фраза на 0.1-0.25 с быстрее; поиск Google — внутри агента
        self.agent = karen_agent.make_agent(mode, CITY, thinking="minimal", face=True)   # ответ с меткой лица
        self.history = []

    def send_message_stream(self, text):
        full = ""
        for piece in karen_agent.stream(self.agent, karen_agent.messages(self.history, text)):
            full += piece
            yield piece
        # в историю — без квадратных скобок: модель копирует свои прошлые ответы, и «[Привет.]» разрастается
        self.history += [("user", text), ("model", re.sub(r"[\[\]]", "", strip_tags(MOOD_RE.sub("", full, count=1))).strip())]


MODE = read_mode()
chat = Chat(MODE)

# Эмоция ответа: Gemini начинает ответ меткой «[злость]», «[грусть]»… — её не произносим, а показываем на лице,
# пока Карен говорит. После ответа — снова «обычное».
MOODS = ("грусть", "удивление", "думает", "подмигивает", "злость", "обычное")
MOOD_RE = re.compile(r"^\s*\[\s*(" + "|".join(MOODS) + r")\s*\]\s*", re.I)
FACE = "обычное"

# ---------- Состояние лица (читает «Лицо Карен.html») ----------
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "состояние.json")
_state_lock = threading.Lock()
thinking = threading.Event()   # True, пока ждём ответ Gemini

def set_state(face, talking=False, exit=False, voice=None):
    state = {"лицо": face, "говорит": talking, "выход": exit}
    if voice:
        state["голос"] = voice   # громкость по времени: волна повторяет голос
    with _state_lock:
        tmp = STATE_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state, f, ensure_ascii=False)
            for attempt in range(5):   # Windows: файл нельзя заменить, пока его читает сервер лица — ждём миг
                try:
                    os.replace(tmp, STATE_FILE)   # атомарно: страница не прочтёт полфайла
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02)
        except OSError as e:
            print("Ошибка записи состояния:", e)

set_state("обычное")
shutting_down = threading.Event()   # после «выключись» лицо больше не трогаем
atexit.register(lambda: shutting_down.is_set() or set_state("обычное"))
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

# ---------- Голос ----------
# Звук не ждёт целого mp3-файла: куски голоса сразу идут в ffplay и играют, пока качаются.
# Первый элемент очереди кусков — вид голоса: "fx" (с «компьютерным» фильтром) или "clean" (без).
# Пока звучит одно предложение, следующее уже скачивается.
text_q = queue.Queue()    # предложения, которые надо озвучить
audio_q = queue.Queue()   # по одной очереди кусков звука на предложение (None в конце)

hush_gen = 0          # растёт на «стоп»: фразы, поставленные раньше, не звучат
current_player = None # ffplay, который сейчас говорит


def synth_worker():
    while True:
        gen, text = text_q.get()
        chunks = queue.Queue()
        chunks.gen = gen
        if gen != hush_gen:            # после «стоп» — не синтезируем
            chunks.put("fx"); chunks.put(None); audio_q.put(chunks); text_q.task_done()
            continue
        audio_q.put(chunks)            # проигрыватель может начинать, не дожидаясь конца
        sent_kind = False
        async def go():
            nonlocal sent_kind
            kind, it = await karen_tts.speech(text, LANG, MODE)   # голос и манера текущей версии Карен
            chunks.put(kind)
            sent_kind = True
            async for data in it:
                chunks.put(data)
        try:
            asyncio.run(go())
        except Exception as e:
            print("Ошибка озвучки:", e)
        if not sent_kind:
            chunks.put("fx")
        chunks.put(None)
        text_q.task_done()


VOICE_LAG_MS = 150   # примерная задержка запуска ffplay; если волна опережает голос - увеличить

def voice_levels(mp3, step_ms=20):
    """Громкость голоса каждые step_ms (0..1) - по ней лицо рисует волну во время речи."""
    try:
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "8000", "pipe:1"],
                             input=mp3, capture_output=True, timeout=20).stdout
    except Exception as e:
        print("Ошибка разбора громкости:", e)
        return []
    a = array.array("h")
    a.frombytes(pcm[:len(pcm) // 2 * 2])
    n = 8 * step_ms
    lv = [(sum(x * x for x in a[i:i + n]) / n) ** 0.5 for i in range(0, len(a), n)]
    top = max(lv, default=0)
    if top < 1:
        return []
    return [round(min(1.0, v / top) ** 0.7, 2) for v in lv]

last_sound = 0   # когда в последний раз звучал голос Карен (свои слова в микрофоне не слушаем)
heard_at = 0   # когда договорили фразу (для замера, через сколько Карен начала отвечать)

def play_worker():
    while True:
        chunks = audio_q.get()
        # Играем сразу, как пришёл первый кусок звука (~0.5 с быстрее, чем ждать всю фразу).
        # Громкость для волны на лице досчитываем по ходу и обновляем.
        parts, p, start, last_lv = [], None, 0, 0.0
        try:
            kind = chunks.get()
            fx = VOICE_FX if kind == "fx" else CLEAN_FX
            data = chunks.get()
            while data is not None:
                if getattr(chunks, "gen", hush_gen) != hush_gen:   # сказали «стоп»
                    break
                parts.append(data)
                if p is None:
                    global current_player
                    current_player = p = subprocess.Popen(["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", "-i", "pipe:0"]
                                         + (["-af", fx] if fx else []),
                                         stdin=subprocess.PIPE)
                    start = int(time.time() * 1000) + VOICE_LAG_MS
                    global heard_at
                    if heard_at:   # первый звук ответа: сколько прошло с конца твоей фразы
                        print(f"(первый звук ответа через {time.time() - heard_at:.1f} с после конца фразы)")
                        heard_at = 0
                global last_sound
                last_sound = time.time()
                try:
                    p.stdin.write(data)
                    p.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
                if time.time() - last_lv > 0.3:
                    set_state(FACE, True, voice={"старт": start, "шаг": 20, "уровни": voice_levels(b"".join(parts))})
                    last_lv = time.time()
                data = chunks.get()
            if p:
                set_state(FACE, True, voice={"старт": start, "шаг": 20, "уровни": voice_levels(b"".join(parts))})
                try:
                    p.stdin.close()
                except OSError:
                    pass
                p.wait()
                last_sound = time.time()
        except Exception as e:
            print("Ошибка воспроизведения:", e)
        current_player = None
        if audio_q.empty() and not shutting_down.is_set():
            set_state("думает" if thinking.is_set() else "обычное")
        audio_q.task_done()

threading.Thread(target=synth_worker, daemon=True).start()
threading.Thread(target=play_worker, daemon=True).start()

def say(text):
    # служебные метки вслух не читаем; если модель взяла в скобки сам ответ («[Минус пять градусов.]») —
    # убираем только скобки, слова оставляем
    text = re.sub(r"[\[\]*_#`]", "", strip_tags(text)).strip()
    if text:
        recent_said.append(text.lower())
        text_q.put((hush_gen, text))

def wait_until_spoken():
    text_q.join()
    audio_q.join()


recent_said = collections.deque(maxlen=12)   # что Карен говорила недавно (её эхо в микрофоне — не команда)


def hush():
    """«Стоп»: замолчать сразу — текущая фраза обрывается, очередь выбрасывается."""
    global hush_gen
    hush_gen += 1
    for q in (text_q, audio_q):
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                break
            q.task_done()
    p = current_player
    if p and p.poll() is None:
        p.kill()

# Связь с сайтом-пультом: езда, крестики-нолики, на ноутбуке — имитация робота (web/karen_link.py)
link = karen_link.Link(STATE_FILE, say, lambda face: set_state(face))

# ---------- Gemini: говорим по предложениям, пока она ещё пишет ----------
# Длинные предложения режем по запятым/двоеточиям/тире: голос коротких кусков готов в 2 раза быстрее
# (137 символов ~3.9 с, 38 символов ~1.7 с), и Карен начинает говорить, не дожидаясь конца фразы.
SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")
CLAUSE = re.compile(r"(?<=[,;:])\s+|\s+(?=[—–]\s)")
MIN_PIECE, MAX_PIECE = 25, 70   # символов в куске озвучки


def clause_pieces(sentence):
    """Длинное предложение -> куски по 25-70 символов по знакам препинания; короткое - как есть."""
    sentence = sentence.strip()
    if len(sentence) <= MAX_PIECE:
        return [sentence] if sentence else []
    out, cur = [], ""
    for p in CLAUSE.split(sentence):
        cur = f"{cur} {p}".strip() if cur else p.strip()
        if len(cur) >= MIN_PIECE:
            out.append(cur)
            cur = ""
    if cur:
        if out and len(cur) < MIN_PIECE:
            out[-1] += " " + cur
        else:
            out.append(cur)
    return out


def speakable(buf, started):
    """Из текста, который пишет Gemini, достаём то, что уже можно озвучить: (готовые куски, остаток).
    Самое начало ответа отдаём по первой же запятой; дальше незаконченное предложение режем, если оно длинное."""
    parts = SENTENCE_END.split(buf)
    ready = [p for s in parts[:-1] for p in clause_pieces(s)]
    rest = parts[-1]
    while True:
        first = not (started or ready)
        if not first and len(rest) <= MAX_PIECE:
            break
        cut = next((m for m in CLAUSE.finditer(rest) if m.start() >= MIN_PIECE), None)
        if not cut:
            break
        ready.append(rest[:cut.start()].strip())
        rest = rest[cut.end():]
    return ready, rest


def ask_and_speak(user_text):
    global MODE, chat
    mode = read_mode()
    if mode != MODE:   # на сайте переключили версию Карен - новый разговор с новым характером
        MODE, chat = mode, Chat(mode)
        print("Версия Карен:", karen_prompts.MODES[MODE])
    global FACE
    buffer = ""
    full = ""
    started = False
    mood_done = False
    FACE = "обычное"
    thinking.set()
    set_state("думает")
    try:
        now = datetime.datetime.now().strftime("%A, %d.%m.%Y, %H:%M")
        for chunk in chat.send_message_stream(f"[Сейчас: {now}] [Язык ответа: {LANG_NAMES[LANG]}] {user_text}"):
            full += chunk
            buffer += chunk
            if not mood_done:   # ждём метку лица целиком, чтобы не произнести «злость» вслух
                if "]" not in buffer and len(buffer) < 20 and buffer.lstrip()[:1] in ("", "["):
                    continue
                m = MOOD_RE.match(buffer)
                if m:
                    FACE = m.group(1).lower()
                    buffer = buffer[m.end():]
                    print(f"(лицо: {FACE})")
                else:   # выдуманная метка («[непонимание]») — не читаем её вслух
                    m = re.match(r"^\s*\[[^\]\n]{1,24}\]\s*", buffer)
                    if m:
                        buffer = buffer[m.end():]
                mood_done = True
            ready, buffer = speakable(buffer, started)
            for piece in ready:
                say(piece)
                started = True
    finally:
        thinking.clear()
    for piece in clause_pieces(buffer):
        say(piece)
    full = MOOD_RE.sub("", full, count=1)
    print(f"Карен: {full.strip()}")
    link.line("said", full.strip())

# ---------- Микрофон ----------
# Два микрофона на роботе: INMP441 (karenmic, см. pcm.karenmic в ~/.config/alsa/asoundrc) и USB-микрофон («USB PnP…»).
# KAREN_MIC — список по порядку: слушает первый, который есть. Пропал (выдернули провод) — Карен переходит
# на следующий; главный снова появился — возвращается к нему (проверка раз в MIC_RECHECK секунд).
# Элемент списка — точное имя устройства или часть имени (номер hw у USB меняется); «default» — микрофон системы.
# Ноутбук: KAREN_MIC=default KAREN_MIC_GAIN=auto KAREN_MIC_THRESHOLD=auto
# Не «usb» целиком: у USB-колонки робота (Jieli «USB Composite Device») есть пустой вход без микрофона —
# Linux видит его как микрофон, но он слышит только шипение (проверено 22.12.2026 тоном через колонку).
MIC_CHOICES = [m.strip() for m in os.environ.get("KAREN_MIC", "karenmic,USB PnP").split(",") if m.strip()]
# INMP441 тихий: x8 даёт пик ~16000 без перегруза. "auto" — каждую фразу усиливаем до пика ~20000 (не больше x30):
# для микрофонов с разной громкостью (USB-микрофон, EarPods, встроенный в ноутбук).
# Без KAREN_MIC_GAIN: karenmic — x8, остальные — auto.
MIC_GAIN_ENV = os.environ.get("KAREN_MIC_GAIN", "")
MIC_RECHECK = 30


def _input_devices():
    """[(индекс, имя)] устройств, которые умеют записывать (динамики и HDMI не подходят). Список читается
    заново при каждом вызове — так виден и только что подключённый USB-микрофон."""
    import pyaudio
    pa = pyaudio.PyAudio()
    try:
        return [(i, info.get("name", "")) for i in range(pa.get_device_count())
                for info in [pa.get_device_info_by_index(i)] if info.get("maxInputChannels", 0) > 0]
    finally:
        pa.terminate()


def _find_mic(choice, devices):
    if choice == "default":
        return None, "по умолчанию"
    for i, name in devices:   # сначала точное имя, потом часть имени
        if name == choice:
            return i, name
    for i, name in devices:
        if choice.lower() in name.lower():
            return i, name
    return False, ""


def pick_mic(quiet=False):
    """Первый микрофон из KAREN_MIC, который есть и открывается -> (индекс, имя, место в списке)."""
    devices = _input_devices()
    for rank, choice in enumerate(MIC_CHOICES):
        idx, name = _find_mic(choice, devices)
        if idx is False:
            continue
        try:   # в списке есть — проверяем, что правда открывается
            with sr.Microphone(device_index=idx):
                pass
        except Exception as e:
            if not quiet:
                print(f"Микрофон «{name}» не открылся: {e}")
            continue
        return idx, name, rank
    return None, "по умолчанию (не нашла: " + ", ".join(MIC_CHOICES) + ")", len(MIC_CHOICES)


def mic_gain(raw, width):
    gain = MIC_GAIN_ENV or ("8" if MIC_CHOICES[MIC_RANK:MIC_RANK + 1] == ["karenmic"] else "auto")
    if gain != "auto":
        return float(gain)
    peak = audioop.max(raw, width) or 1
    return max(1.0, min(30.0, 20000 / peak))


def switch_mic(why=""):
    """Выбрать микрофон заново: текущий пропал или пора проверить, не вернулся ли главный."""
    global MIC_INDEX, MIC_NAME, MIC_RANK, mic_checked
    idx, name, rank = pick_mic(quiet=not why)
    mic_checked = time.time()
    if (idx, rank) != (MIC_INDEX, MIC_RANK):
        print(f"Микрофон: {name}" + (f" ({why})" if why else ""))
        MIC_INDEX, MIC_NAME, MIC_RANK = idx, name, rank


def check_mic():
    """Перед каждым прослушиванием (~15 мс): номера устройств меняются, когда вставляют или вынимают USB —
    ищем свой микрофон по имени. Пропал — берём следующий из списка; слушаем запасной — раз в MIC_RECHECK
    секунд проверяем, не вернулся ли главный."""
    global MIC_INDEX
    if MIC_RANK > 0 and time.time() - mic_checked > MIC_RECHECK:
        switch_mic()
        return
    if MIC_INDEX is None:
        return
    devices = _input_devices()
    if (MIC_INDEX, MIC_NAME) in devices:
        return
    idx = next((i for i, n in devices if n == MIC_NAME), None)
    if idx is None:
        switch_mic(f"«{MIC_NAME}» пропал")
    else:
        MIC_INDEX = idx   # тот же микрофон, другой номер


MIC_INDEX, MIC_NAME, MIC_RANK = pick_mic()
mic_checked = time.time()
print("Микрофон:", MIC_NAME)
recognizer = sr.Recognizer()

# Детектор речи (web/karen_vad.py): начало и конец фразы — по голосу, а не по громкости, шум до Gemini не доходит.
# Нужен pip install onnxruntime; без него или с KAREN_VAD=0 — по-старому, по громкости.
VAD = None
if os.environ.get("KAREN_VAD", "1") != "0":
    try:
        import karen_vad
        VAD = karen_vad.Vad()
        print(f"Детектор речи: включён (конец фразы — {karen_vad.PAUSE} с тишины)")
    except Exception as e:
        print("Детектор речи выключен, слушаю по громкости:", e)
# столько тишины ждём, чтобы понять, что ты договорил (было 0.4 — Карен не дослушивала)
recognizer.pause_threshold = float(os.environ.get("KAREN_PAUSE", "0.8"))
recognizer.non_speaking_duration = min(0.3, recognizer.pause_threshold)
SEND_RATE = 16000   # микрофон пишет 48 кГц; для распознавания хватает 16 кГц - файл в 3 раза меньше, ответ ~1 с быстрее
MIC_THRESHOLD = os.environ.get("KAREN_MIC_THRESHOLD", "60")   # тишина ~16-45, речь ~85-200 (до усиления)
if MIC_THRESHOLD == "auto" and VAD is None:   # порог по шуму вокруг: замер при старте и подстройка на ходу
    recognizer.dynamic_energy_threshold = True
    with sr.Microphone(device_index=MIC_INDEX) as _src:
        recognizer.adjust_for_ambient_noise(_src, duration=1.5)
    print(f"Порог микрофона: {recognizer.energy_threshold:.0f}")
elif MIC_THRESHOLD != "auto":
    recognizer.dynamic_energy_threshold = False
    recognizer.energy_threshold = float(MIC_THRESHOLD)

print(f"--- Карен запущена (язык: {LANG}, версия: {karen_prompts.MODES[MODE]}). Говори. Чтобы выключить, скажи «выключись». ---")
say({"kk": "Карен байланыста.", "ru": "Карен на связи.", "en": "Karen online."}[LANG])
wait_until_spoken()

# Команды «выключись». Вся фраза (кроме имени и слов вроде «давай», «пожалуйста») должна быть командой:
# раньше слово искалось внутри фразы, и «Карен, ты любишь спать?» или «как выключить свет?» выключали Карен.
SLEEP_COMMANDS = {
    "выключись", "выключайся", "выключи себя", "отключись", "отключайся", "иди спать", "ложись спать", "пора спать",
    "спать", "спи", "засыпай", "усни", "идти спать", "спать иди", "поспи", "иди поспи", "иди отдыхай", "отдыхай", "спокойной ночи", "пока", "до свидания", "выход",
    "өшір", "өшірші", "өшіріл", "өшірілші", "өшіріңіз", "ұйықта", "ұйықташы", "қайырлы түн", "сау бол",
    "сау болыңыз",
    "shut down", "turn off", "go to sleep", "sleep", "good night", "goodnight", "bye", "goodbye",
}
SLEEP_FILLERS = {"давай", "ну", "все", "уже", "теперь", "пожалуйста", "можешь", "ка", "please", "now", "ok", "okay",
                 "ладно", "жарайды", "енді", "please", "тогда", "хорошо", "окей", "в", "общем", "короче", "карен", "karen"}


def is_sleep_command(text):
    parts = [p.strip() for p in re.split(r"[,.!?;:—–-]+", text.lower().replace("ё", "е"))]
    cmds = 0
    for part in parts:
        words = [w for w in part.split() if w not in SLEEP_FILLERS]
        if not words:
            continue
        if " ".join(words) not in SLEEP_COMMANDS:
            return False
        cmds += 1
    return cmds > 0

# «Покажи все лица» / «show me all your faces» / «барлық беттеріңді көрсет»: по очереди все эмоции на экране.
FACES_RE = re.compile(r"(покаж|показ|продемонстр|show|display|көрсет)", re.I)
FACES_OBJ = re.compile(r"(лиц|эмоци|рож|face|emotion|expression|бет|эмоция)", re.I)
FACES = ["обычное", "думает", "удивление", "грусть", "злость", "подмигивает", "слушает", "сонная"]
FACE_NAMES = {"ru": ["обычное", "думаю", "удивление", "грусть", "злость", "подмигиваю", "слушаю", "сонная"],
              "en": ["normal", "thinking", "surprised", "sad", "angry", "wink", "listening", "sleepy"],
              "kk": ["қалыпты", "ойланып тұрмын", "таңғалу", "мұң", "ашу", "көз қысу", "тыңдап тұрмын", "ұйқылы"]}


def is_faces_command(text):
    return bool(FACES_RE.search(text) and FACES_OBJ.search(text)) and len(text.split()) <= 10


def show_faces(lang):
    """Каждое лицо ~2 с, Карен называет его. Без вопроса к Gemini."""
    say({"ru": "Смотри.", "en": "Watch.", "kk": "Қара."}.get(lang, "Смотри."))
    wait_until_spoken()
    names = FACE_NAMES.get(lang, FACE_NAMES["ru"])
    for face, name in zip(FACES, names):
        set_state(face)
        print(f"(лицо: {face})")
        time.sleep(2.0)
    set_state("обычное")


def go_to_sleep():
    """Прощается, лицо засыпает (Zzz), гаснет и закрывается, программа выходит."""
    music_stop()
    say({"kk": "Қайырлы түн! Ұйқы режиміне кеттім.", "ru": "Спокойной ночи! Ухожу в спящий режим, сладких снов.",
         "en": "Good night! Going to sleep mode, sweet dreams."}[LANG])
    wait_until_spoken()
    shutting_down.set()
    set_state("спит", exit=True)   # страница: 3 с спит, затем гаснет и закрывается
    time.sleep(6)                  # даём лицу доиграть анимацию
    # если браузер не дал странице закрыться сама - закрываем окно, открытое прямо на лицо
    import subprocess
    for pat in ("Лицо", "%D0%9B%D0%B8%D1%86%D0%BE"):
        try:
            subprocess.run(["pkill", "-f", pat], stderr=subprocess.DEVNULL)
        except FileNotFoundError:   # Windows: pkill нет, окно лица закрывается само
            break

# Обращение: Карен отвечает только на фразы, где её позвали по имени («Карен, ...»), а после своего ответа
# ещё FOLLOWUP секунд слушает без имени — можно продолжать разговор. Так она не отвечает людям и видео рядом.
# Выключить (отвечать на всё): KAREN_WAKE=0
WAKE = os.environ.get("KAREN_WAKE", "1") != "0"
WAKE_RE = re.compile(r"(?<!\w)(к[аә]р[еэ]н|қ[аә]р[еэ]н|karen|caren|карэн|кэрен)\w*[\s,.!?:—-]*", re.I)
FOLLOWUP = float(os.environ.get("KAREN_FOLLOWUP", "8"))   # было 20 — ловила чужие разговоры рядом
awake_until = 0.0   # до этого времени имя не нужно

TRANSCRIBE_PROMPT = ("Transcribe this speech exactly, in its original language and script. "
                     "The listener is a robot named Karen (Карен); write her name as Karen or Карен. "
                     "People often mention SpongeBob characters: Губка Боб (SpongeBob), Патрик, Сквидвард, Планктон, "
                     "мистер Крабс, Сэнди, Гэри, крабсбургер, «Красти Краб»; spell them like that. "
                     "The speaker uses Kazakh, Russian or English. Then decide if the speaker has finished: "
                     "'end' if the utterance is a complete thought (a full question, request, statement or greeting); "
                     "'more' if they stopped mid-sentence and will clearly continue (it ends on a conjunction, "
                     "preposition, an unfinished clause, a filler like 'ну', 'э-э', 'как его', or an unfinished list). "
                     "Reply with one line: the language code (kk, ru or en), a | sign, end or more, a | sign, "
                     "then the transcript. Never guess or invent words: if the audio is silent, only noise, "
                     "or the speech is unclear, reply exactly: none|end|")

# Не перебивать: фраза, оборванная на полуслове («…потому что», «…хлеб, молоко и», «…ну это»), — человек
# просто задумался. Тогда Карен не отвечает, а ждёт продолжения до CONTINUE_WAIT секунд и склеивает части.
# Gemini сам отмечает end/more, но часто ошибается — поэтому ещё проверка по последнему слову.
CONTINUE_WAIT = float(os.environ.get("KAREN_CONTINUE_WAIT", "3"))
MAX_TURN = float(os.environ.get("KAREN_MAX_TURN", "10"))   # секунд записи в одной реплике (было 30: в шумной комнате
# чужие разговоры склеивались в куски по 40 с, и просьба тонула в них — 25.12.2026)
# Слова, на которых мысль точно не кончается (союзы, предлоги, «ну», «э-э») — ждём продолжения,
# даже если Gemini поставил точку («…хлеб, молоко и.»).
TRAILING = set("""
и а но или да либо чтобы потому поэтому если когда пока который которая которое которые
в во на с со к ко по за из у о об обо про для от до при над под перед через между без после
ну типа короче значит например э эм мм ммм ээ эээ хм
және мен бен пен бірақ немесе сондықтан себебі егер ал деп үшін туралы сияқты яғни әлгі
and but or so because if when while the a an to of with for from in on at about um uh er
""".split())
# Слова, которыми фраза может и закончиться («Кто это?», «Как его?», «Где?») — ждём, только если в конце
# нет знака препинания: человек оборвал фразу, а не задал вопрос.
TRAILING_WEAK = set("""
что так то как где куда откуда почему зачем какая какой какие какое каких чей сколько это этот эта эти
его её их вот вообще просто ещё также тоже then which what that how why where
""".split())
TRAILING_PHRASES = ("потому что", "так как", "как его", "это самое", "дело в том", "в общем", "то есть")


def unfinished(text, gemini_more=False):
    """Похоже, что человек не договорил."""
    if is_sleep_command(WAKE_RE.sub("", text).strip(" .!?,")):
        return False   # «Карен, пока.» — команда, продолжения не ждём
    t = text.lower().strip()
    if t.endswith((",", "-", "—", "…", "...")):
        return True
    if t.endswith(("?", "!")):
        return False   # вопрос или восклицание — мысль закончена
    # отметке Gemini «more» верим, только если в конце нет точки: иначе он часто ошибается
    # («…хлеб, молоко и яйца.» — more)
    punct = t.endswith(".")
    words = re.sub(r"[^\w\s]", " ", t).split()
    if not words:
        return False
    tail = " ".join(words[-3:])
    return ((gemini_more and not punct) or words[-1] in TRAILING or any(tail.endswith(p) for p in TRAILING_PHRASES)
            or (not punct and words[-1] in TRAILING_WEAK))
MIN_SPEECH_RMS = 150   # средняя громкость после усиления; тише - это не речь, Gemini не отправляем

HEDGE_AFTER = 3.0   # если Gemini не ответил за столько секунд - параллельно спрашиваем Google
_pool = cf.ThreadPoolExecutor(6)

KK_LETTERS = re.compile(r"[әғқңөұүһі]", re.I)   # есть в казахском, нет в русском

def _gemini_transcribe(wav):
    r = client.models.generate_content(
        model=MODEL, contents=[TRANSCRIBE_PROMPT, types.Part.from_bytes(data=wav, mime_type="audio/wav")],
        config=types.GenerateContentConfig(temperature=0, thinking_config=types.ThinkingConfig(thinking_level="minimal"),
                                           http_options=types.HttpOptions(timeout=10000)))   # меньше 10 с Gemini не принимает
    parts = [p.strip() for p in (r.text or "").strip().split("|", 2)]
    lang = parts[0].lower()
    if len(parts) == 3 and parts[1].lower() in ("end", "more"):
        more, text = parts[1].lower() == "more", parts[2]
    else:   # старый формат «язык|текст»
        more, text = False, "|".join(parts[1:])
    if lang == "none" or not text:
        raise sr.UnknownValueError()
    if lang not in LANG_NAMES:
        raise ValueError(f"непонятный ответ: {r.text!r}")
    if lang == "kk" and not KK_LETTERS.search(text) and re.search(r"[а-яё]", text, re.I):
        lang = "ru"   # Gemini путает: «Аха. Карен, че ещё расскажешь?» -> kk. Без казахских букв это русский.
    return lang, text, more

def _google_transcribe(audio, lang):
    return lang, recognizer.recognize_google(audio, language=GOOGLE_CODES[lang]), False

def transcribe(audio):
    """Речь -> (язык, текст, не договорил?). Gemini сам узнаёт язык (kk/ru/en). Если он медлит или сломался -
    берём Google на текущем языке (кто первый ответит)."""
    if audioop.rms(audio.get_raw_data(), audio.sample_width) < MIN_SPEECH_RMS:
        raise sr.UnknownValueError()   # тишина: иначе Gemini может «услышать» выдуманные слова
    gem = _pool.submit(_gemini_transcribe, audio.get_wav_data())
    try:
        return gem.result(timeout=HEDGE_AFTER)
    except cf.TimeoutError:
        print("Gemini медлит, параллельно спрашиваю Google")
    except sr.UnknownValueError:
        raise
    except Exception as e:
        print("Gemini не распознал, пробую Google:", e)
        return _google_transcribe(audio, LANG)
    goo = _pool.submit(_google_transcribe, audio, LANG)
    for f in cf.as_completed([gem, goo]):
        try:
            return f.result()
        except sr.UnknownValueError:
            if f is gem:
                raise   # Gemini уверен, что речи нет
        except Exception as e:
            print("Ошибка распознавания:", e)
    raise sr.UnknownValueError()

class NoSpeech(Exception):
    pass


# ---------- «Стоп» во время речи ----------
# Пока Карен говорит, микрофон слушает кусками по STOP_WINDOW секунд; «стоп», «хватит», «замолчи», «тоқта», «stop» —
# она сразу замолкает (и выключает музыку). Её собственные слова из динамика командой не считаются.
BARGE_IN = os.environ.get("KAREN_BARGE_IN", "1") != "0"
STOP_WINDOW = 1.6
STOP_WORDS = {"стоп", "хватит", "замолчи", "замолчите", "помолчи", "тихо", "тише", "заткнись", "перестань", "прекрати",
              "достаточно", "харэ", "stop", "enough", "quiet", "silence", "тоқта", "токта", "тоқтат", "жетеді", "жетер",
              "үндеме", "тыныш"}


# Под музыку — только явные команды: «Этого достаточно» в разговоре рядом выключило песню (25.12.2026)
MUSIC_STOP_WORDS = {"стоп", "stop", "тоқта", "токта", "выключи", "выключай", "выруби", "вырубай", "өшір"}


def is_stop_talk(text):
    words = re.findall(r"\w+", text.lower().replace("ё", "е"))
    hits = [w for w in words if w in STOP_WORDS]
    if not hits or len(words) > 6:
        return False
    said = " ".join(recent_said)
    return any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", said) is None for w in hits) or bool(WAKE_RE.search(text))


STOP_PROMPT = ("This audio is from a robot's microphone while the robot itself is talking (a female computer voice, "
               "loud, close to the microphone). Listen for a DIFFERENT, human voice, possibly quieter, telling the robot to "
               "stop or be quiet, in Russian, Kazakh or English: «стоп», «хватит», «замолчи», «тихо», «перестань», «тоқта», "
               "«жетеді», «stop», «enough», «be quiet». Words said by the robot voice itself do not count. "
               "Reply with exactly one word: yes or no.")


MUSIC_STOP_PROMPT = ("This audio is from a robot's microphone while music plays loudly from the robot's speaker; people may be "
                     "chatting nearby. Answer yes ONLY if a human clearly gives the robot a command to stop the music: "
                     "the word «стоп» / «stop» / «тоқта», or «выключи музыку», «выключи», «өшір», «turn it off», "
                     "or «Карен, хватит». Ordinary conversation does NOT count, even with words like «достаточно», «всё», "
                     "«хватит» said to another person, and words in the song do not count. Reply with exactly one word: yes or no.")


def _check_stop(raw, width, prompt=STOP_PROMPT):
    if audioop.rms(raw, width) < MIN_SPEECH_RMS:
        return False
    try:
        r = client.models.generate_content(
            model=MODEL, contents=[prompt, types.Part.from_bytes(data=sr.AudioData(raw, SEND_RATE, width).get_wav_data(),
                                                                      mime_type="audio/wav")],
            config=types.GenerateContentConfig(temperature=0, thinking_config=types.ThinkingConfig(thinking_level="minimal"),
                                               http_options=types.HttpOptions(timeout=10000)))
        hit = (r.text or "").strip().lower().startswith("yes")
    except Exception as e:
        print("Проверка «стоп» не удалась:", e)
        return False
    if hit:
        print("(пока говорила, услышала «стоп»)")
    return hit


MUSIC_HEAR_PROMPT = ("This audio is from a robot's microphone while music plays from the robot's speaker. Transcribe ONLY what "
                     "a live human says to the robot over the music (Russian, Kazakh or English), ignoring song lyrics and "
                     "singing. If no human speaks to the robot, reply exactly: none")
MUSIC_STOP_RE = re.compile(r"(?<!\w)(стоп|stop|тоқта|токта|выключ\w*|выруб\w*|өшір\w*|останови\w*|хватит|замолч\w*|заткн\w*|тише|тихо|turn it off|enough)", re.I)


def _music_heard_stop(raw, width):
    if audioop.rms(raw, width) < MIN_SPEECH_RMS:
        return False
    try:
        r = client.models.generate_content(
            model=MODEL, contents=[MUSIC_HEAR_PROMPT, types.Part.from_bytes(
                data=sr.AudioData(raw, SEND_RATE, width).get_wav_data(), mime_type="audio/wav")],
            config=types.GenerateContentConfig(temperature=0, thinking_config=types.ThinkingConfig(thinking_level="minimal"),
                                               http_options=types.HttpOptions(timeout=10000)))
        text = (r.text or "").strip()
    except Exception as e:
        print("Под музыкой не расслышала:", e)
        return False
    if not text or text.lower().strip(" .") == "none":
        return False
    hit = bool(MUSIC_STOP_RE.search(text))
    print(f"(под музыкой услышала: «{text}»{' — СТОП' if hit else ''})")
    return hit


def listen_during_music():
    """Пока играет музыка, детектор речи её не отличает от голоса (25.12.2026: «Karen, stop» не услышала) —
    слушаем окнами по 3 с с шагом 1,5 с (фраза не разрежется) и просим Gemini расшифровать только живую речь.
    «Стоп», «выключи», «вырубай», «тоқта»… — музыку выключаем. Возвращает, когда музыка кончилась."""
    pending, prev = [], b""
    try:
        with sr.Microphone(device_index=MIC_INDEX) as source:
            per = max(1, int(source.SAMPLE_RATE * 1.5 / source.CHUNK))
            while music_playing():
                frames = []
                for _ in range(per):
                    frames.append(source.stream.read(source.CHUNK))
                    if any(f.done() and f.result() for f in pending) or not music_playing():
                        break
                if any(f.done() and f.result() for f in pending):
                    print("(во время музыки сказали «стоп»)")
                    music_stop()
                    break
                pending = [f for f in pending if not f.done()][-4:]
                cur = audioop.ratecv(b"".join(frames), source.SAMPLE_WIDTH, 1, source.SAMPLE_RATE, SEND_RATE, None)[0]
                raw = prev + cur
                prev = cur
                raw = audioop.mul(raw, source.SAMPLE_WIDTH, mic_gain(raw, source.SAMPLE_WIDTH))
                pending.append(_pool.submit(_music_heard_stop, raw, source.SAMPLE_WIDTH))
    except Exception as e:
        print("Не слушаю «стоп» во время музыки:", e)
        time.sleep(1)
        return
    set_state("обычное")


def speak_listening_for_stop():
    """Вместо wait_until_spoken(): ждём конца речи и слушаем «стоп». True — замолчали по команде."""
    if not BARGE_IN:
        wait_until_spoken()
        return False
    speaking = lambda: text_q.unfinished_tasks or audio_q.unfinished_tasks
    pending = []
    stopped = False
    try:
        with sr.Microphone(device_index=MIC_INDEX) as source:
            per = max(1, int(source.SAMPLE_RATE * STOP_WINDOW / source.CHUNK))
            while speaking() and not stopped:
                frames = []
                for _ in range(per):
                    frames.append(source.stream.read(source.CHUNK))
                    if any(f.done() and f.result() for f in pending) or not speaking():
                        break
                stopped = any(f.done() and f.result() for f in pending)
                pending = [f for f in pending if not f.done()]
                if frames and not stopped and speaking():
                    raw = audioop.ratecv(b"".join(frames), source.SAMPLE_WIDTH, 1, source.SAMPLE_RATE, SEND_RATE, None)[0]
                    raw = audioop.mul(raw, source.SAMPLE_WIDTH, mic_gain(raw, source.SAMPLE_WIDTH))
                    pending.append(_pool.submit(_check_stop, raw, source.SAMPLE_WIDTH))
    except Exception as e:
        print("Не слушаю «стоп» во время речи:", e)
    if stopped:
        print("(сказали «стоп» — замолкаю)")
        hush()
        music_stop()
    wait_until_spoken()
    set_state("обычное")
    return stopped


# ---------- Музыка: «Карен, включи музыку», «включи песню Believer», «стоп» ----------
MUSIC_ON = re.compile(r"(?<!\w)(включи|включай|поставь|запусти|врубай|вруби|сыграй|play|put on|қос|қосшы|қойшы)\w*", re.I)
MUSIC_OBJ = re.compile(r"(?<!\w)(музык\w*|песн\w*|песенк\w*|трек\w*|song\w*|music|ән\w*|әуен\w*)", re.I)
MUSIC_OFF = re.compile(r"(выключ|выруб|останов|убери|убирай|стоп|хватит|stop|turn off|өшір|тоқтат)\w*.*(музык|песн|трек|music|song|ән)", re.I)
NOT_MUSIC = re.compile(r"(свет|ламп|телевизор|тв|камер|микрофон|звук|громк|режим|лиц|эмоци|интернет|wi|вайфай|игр|крестик|"
                       r"мотор|колес|экран|компьютер|ноутбук|будильник|таймер|light|camera|sound|volume|game|screen|"
                       r"жарық|ойын|дыбыс|себя|себе)", re.I)
music_proc = []   # [ffplay] или []
atexit.register(lambda: music_stop())
# Кнопка «Замолчи» на пульте: агент робота (robot_hw.hush) пишет время в этот файл — замолкаем и выключаем музыку.
HUSH_FILE = os.path.join(os.path.dirname(STATE_FILE), ".karen-hush")


MUSIC_REQ_FILE = os.path.join(os.path.dirname(STATE_FILE), ".karen-music")   # песня с пульта (пишет robot_hw.music)


def _hush_watch():
    mt = lambda f: os.path.getmtime(f) if os.path.exists(f) else 0
    last, last_music = mt(HUSH_FILE), mt(MUSIC_REQ_FILE)
    while True:
        time.sleep(0.2)
        if mt(HUSH_FILE) > last:
            last = mt(HUSH_FILE)
            print("(кнопка «Замолчи» на пульте)")
            hush()
            music_stop()
        if mt(MUSIC_REQ_FILE) > last_music:
            last_music = mt(MUSIC_REQ_FILE)
            try:
                with open(MUSIC_REQ_FILE, encoding="utf-8") as f:
                    q = json.load(f).get("q", "").strip()
            except Exception:
                q = ""
            if q:
                print(f"(песня с пульта: «{q}»)")
                hush()
                threading.Thread(target=music_play, args=(q, LANG), daemon=True).start()


threading.Thread(target=_hush_watch, daemon=True).start()


def music_playing():
    return bool(music_proc) and music_proc[-1].poll() is None


def music_stop():
    while music_proc:
        p = music_proc.pop()
        if p.poll() is None:
            p.kill()


def music_command(text):
    """"off" / поисковый запрос / None (не про музыку)."""
    t = text.lower().strip(" .!?,")
    if MUSIC_OFF.search(t) or (music_playing() and is_stop_talk(t)):
        return "off"
    def is_music(x):
        x = x.strip(" ,")
        if MUSIC_ON.search(x) and MUSIC_OBJ.search(x):
            return True
        m = MUSIC_ON.match(x)   # «включи Jingle Bells» — без слова «песню», но не «включи свет / звук / игру»
        return bool(m and len(re.sub(r"[^\w]", "", x[m.end():])) >= 3 and not NOT_MUSIC.search(x[m.end():]))   # «включи а» — оборвали
    # название — только из предложения с командой («Карен, включи песню. Да я не робот.» -> просто музыка)
    t = next((x for x in re.split(r"[.!?]+", t) if is_music(x)), None)
    if t is None:
        return None
    q = re.sub(r"[^\w\s]", " ", MUSIC_OBJ.sub(" ", MUSIC_ON.sub(" ", t)))
    q = re.sub(r"(?<!\w)(мне|нам|пожалуйста|please|какую|какую-нибудь|какой|нибудь|нибудь|немного|давай|ну|ка|some|a|the|by|from|от|группы)(?!\w)", " ", q)
    q = " ".join(q.split())
    return q or "популярная музыка"


MUSIC_RATE, MUSIC_STEP = 44100, 0.05   # звук песни: 44,1 кГц стерео; эквалайзер — кадр каждые 50 мс
MUSIC_PREFILL = 10                     # 0,5 с звука копим до старта ffplay: кадры эквалайзера уходят на экран раньше звука
MUSIC_LAG = float(os.environ.get("KAREN_EQ_LAG", "0.25"))   # задержка самого звука после записи в ffplay (ffplay + колонка)
MUSIC_LEAD = 0.25   # в ffplay пишем не дальше чем на 0,25 с вперёд: иначе он набирает секунды звука впрок
                    # и время кадров уплывает (25.12.2026 эквалайзер опережал песню на 3 с)
EQ_BANDS = 24
_EQ_EDGES = None


class _Eq:
    """Кадр звука (s16 стерео) -> 24 столбика 0..1. Частоты 40 Гц — 12 кГц (логарифмически). Столбик = общая громкость
    полосы + «удар»: насколько полоса громче своего среднего за последнюю секунду — так столбики прыгают под ритм."""
    def __init__(self):
        self.avg = None
        self.peak = -1e9

    def __call__(self, pcm):
        import numpy as np
        global _EQ_EDGES
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
        if x.size < 512:
            return [0.0] * EQ_BANDS
        x = x.reshape(-1, 2).mean(axis=1) * np.hanning(x.size // 2)
        spec = np.abs(np.fft.rfft(x)) ** 2
        if _EQ_EDGES is None:
            freqs = np.geomspace(40, 12000, EQ_BANDS + 1)
            _EQ_EDGES = np.maximum(1, (freqs / (MUSIC_RATE / 2) * (spec.size - 1)).astype(int))
        db = np.array([10 * np.log10(spec[_EQ_EDGES[i]:max(_EQ_EDGES[i] + 1, _EQ_EDGES[i + 1])].mean() + 1e-9)
                       for i in range(EQ_BANDS)]) + np.linspace(0, 14, EQ_BANDS)
        self.avg = db.copy() if self.avg is None else self.avg * 0.92 + db * 0.08
        self.peak = max(float(db.max()), self.peak - 0.1)
        base = np.clip((db - (self.peak - 36)) / 36, 0, 1)
        hit = np.clip((db - self.avg) / 8, -0.4, 0.7)
        return [round(float(v), 2) for v in np.clip(base * 0.55 + hit + 0.05, 0, 1)]


def _show_music(frames):
    with link.lock:
        link.screen["музыка"] = frames
    link._write_screen()


def _music_pump(dec, player, queued):
    """PCM из декодера -> ffplay. Звук идёт в ffplay с запасом в MUSIC_PREFILL кадров, а уровни частот считаются
    сразу при чтении — экран получает кадры заранее и рисует их ровно в момент, когда они звучат."""
    import collections as _c
    chunk = int(MUSIC_RATE * MUSIC_STEP) * 4
    eq = _Eq()
    q = _c.deque(queued)
    levels = [eq(d) for d in queued]   # уровни по номеру кадра от начала песни
    t_start, written, last_pub, eof = None, 0, 0, False
    try:
        while q or not eof:
            if not eof:
                data = dec.stdout.read(chunk)
                if data:
                    q.append(data)
                    levels.append(eq(data))
                else:
                    eof = True
            if q:
                if t_start is not None:   # темп реального времени: кадр k пишем к моменту t_start + k·50 мс − запас
                    wait = t_start + written * MUSIC_STEP - MUSIC_LEAD - time.time()
                    if wait > 0:
                        time.sleep(wait)
                player.stdin.write(q.popleft())   # кадр k звучит примерно в t_start + k·50 мс + MUSIC_LAG
                if t_start is None:
                    t_start = time.time()
                written += 1
            if t_start and time.time() - last_pub > 0.1:
                k0 = max(0, int((time.time() - t_start - MUSIC_LAG) / MUSIC_STEP) - 6)   # с кадра, что звучит сейчас
                _show_music({"старт": int((t_start + k0 * MUSIC_STEP + MUSIC_LAG) * 1000), "шаг": int(MUSIC_STEP * 1000),
                             "уровни": levels[k0:]})
                last_pub = time.time()
                if len(levels) > 4000:   # длинная песня: старые кадры не нужны
                    levels[:k0] = [None] * k0
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            player.stdin.close()
        except OSError:
            pass
        _show_music(None)


def music_play(query, lang):
    """Ищет на YouTube и играет. Звук качает сам yt-dlp (прямую ссылку ffplay YouTube не пускает: 403, 25.12.2026),
    ffmpeg раскладывает его в PCM, а мы отдаём PCM в ffplay и по нему рисуем эквалайзер на экране.
    Название вслух не читаем — только «Включаю.»."""
    music_stop()
    print(f"(музыка: ищу «{query}»)")
    say({"ru": "Включаю.", "en": "Playing.", "kk": "Қосып жатырмын."}[lang])
    wait_until_spoken()
    chunk = int(MUSIC_RATE * MUSIC_STEP) * 4
    for q in (f"{query} music", query):   # любая музыка: не нашлось с уточнением — ищем как сказали
        dl = subprocess.Popen([sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "-f", "bestaudio/best",
                               "--no-playlist", "-o", "-", f"ytsearch1:{q}"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        dec = subprocess.Popen(["ffmpeg", "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "2", "-ar", str(MUSIC_RATE),
                                "pipe:1"], stdin=dl.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        dl.stdout.close()
        music_proc[:] = [dl, dec]
        first = []

        def prefill():
            for _ in range(MUSIC_PREFILL):
                d = dec.stdout.read(chunk)
                if not d:
                    break
                first.append(d)
        reader = threading.Thread(target=prefill, daemon=True)
        reader.start()
        reader.join(25)   # поиск + начало скачивания
        if reader.is_alive() or not first:
            print(f"Музыка не нашлась по «{q}»")
            music_stop()
            continue
        player = subprocess.Popen(["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", "-volume",
                                   os.environ.get("KAREN_MUSIC_VOLUME", "100"), "-af", MUSIC_FX, "-f", "s16le", "-sample_rate", str(MUSIC_RATE),
                                   "-ch_layout", "stereo", "-i", "pipe:0"],
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        music_proc[:] = [dl, dec, player]
        threading.Thread(target=_music_pump, args=(dec, player, first), daemon=True).start()
        print(f"(музыка играет: «{q}»)")
        return
    say({"ru": "Не нашла такую музыку. Даже интернет не помог.", "en": "I could not find that music.",
         "kk": "Мұндай әуен таппадым."}[lang])


_turn_pool = cf.ThreadPoolExecutor(1)   # распознавание фразы, пока микрофон слушает продолжение


def listen_phrase(timeout, stop=None):
    """Одна фраза с микрофона -> звук 16 кГц с усилением. WaitTimeoutError — молчат (или stop() вернул True
    до начала речи), NoSpeech — только шум."""
    with sr.Microphone(device_index=MIC_INDEX) as source:
        set_state("слушает")
        if VAD is not None:
            try:
                raw = karen_vad.listen(VAD, source.stream, source.SAMPLE_RATE, source.SAMPLE_WIDTH,
                                       timeout=timeout, phrase_limit=10, chunk=source.CHUNK, stop=stop)
            except TimeoutError:
                raise sr.WaitTimeoutError() from None
            except karen_vad.NoSpeech:
                raise NoSpeech() from None
            audio = sr.AudioData(raw, source.SAMPLE_RATE, source.SAMPLE_WIDTH)
        else:
            audio = recognizer.listen(source, timeout=timeout, phrase_time_limit=15)
    raw = audio.get_raw_data(convert_rate=SEND_RATE)
    return audioop.mul(raw, audio.sample_width, mic_gain(raw, audio.sample_width)), audio.sample_width


def recognize(raw, width):
    audio = sr.AudioData(raw, SEND_RATE, width)
    print(f"(звук: {len(raw)/SEND_RATE/width:.1f} с, пик {audioop.max(raw, width)}, средний {audioop.rms(raw, width)})")
    with open(os.path.join(tempfile.gettempdir(), "karen_last.wav"), "wb") as f:
        f.write(audio.get_wav_data())
    return transcribe(audio)


while True:
    try:
        check_mic()
        if music_playing():   # под музыку обычное слушание не работает — ждём только «стоп»
            listen_during_music()
            continue
        print("\nСлушаю...")
        t_listen = time.time()
        try:
            raw, width = listen_phrase(10)
            # когда человек начал говорить: окно «без имени» считаем от начала фразы, а не от конца
            # распознавания (иначе пока Карен ждёт продолжения, окно успевает закрыться)
            turn_start = time.time() - len(raw) / SEND_RATE / width
        except NoSpeech:
            print("(только шум — не отправляю)")
            set_state("обычное")
            continue
        # Не перебивать: пока фраза распознаётся, микрофон продолжает слушать. Заговорили снова — дослушиваем
        # и распознаём всю реплику заново. Молчат: фраза законченная — отвечаем сразу; оборванная
        # («…потому что», «…молоко и») — ждём продолжения до CONTINUE_WAIT секунд.
        while True:
            t_heard = heard_at = time.time()
            print("Распознаю...")
            fut = _turn_pool.submit(recognize, raw, width)
            done_at = []

            def heard_all():
                if not fut.done():
                    return False
                if not done_at:
                    done_at.append(time.time())
                    if fut.exception() is None and unfinished(fut.result()[1], fut.result()[2]):
                        print(f"(похоже, ещё не договорили: «{fut.result()[1]}» — жду продолжения "
                              f"{CONTINUE_WAIT:.0f} с)")
                if fut.exception() is not None or not unfinished(fut.result()[1], fut.result()[2]):
                    return True
                return time.time() - done_at[0] > CONTINUE_WAIT

            more_raw = None
            if VAD is not None and len(raw) / SEND_RATE / width < MAX_TURN:
                try:
                    more_raw, _ = listen_phrase(MAX_TURN, stop=heard_all)
                except (sr.WaitTimeoutError, NoSpeech):
                    pass
            if more_raw is None:
                LANG, user_text, more = fut.result()   # UnknownValueError — наверх, как раньше
                break
            print("(продолжили — дослушала, распознаю всю фразу)")
            raw += more_raw   # паузы по краям частей детектор уже укоротил — склейка звучит как одна фраза
        set_state("обычное")
        if last_sound > t_listen or not audio_q.empty() or not text_q.empty():
            print("(в это время говорила я сама — не слушаю своё эхо)")
            wait_until_spoken()
            continue
        print(f"(распознано за {time.time() - t_heard:.1f} с)")
        print(f"Вы ({LANG}): {user_text}")

        called = bool(WAKE_RE.search(user_text))
        if called and len(user_text.split()) > 8:   # шумно: до «Карен» говорили другие — берём с последнего обращения
            for m in reversed(list(WAKE_RE.finditer(user_text))):
                if len(user_text[m.end():].split()) >= 2 or m.start() == 0:
                    if m.start() > 0:
                        print(f"(до имени — чужие слова, отвечаю на: «{user_text[m.start():]}»)")
                    user_text = user_text[m.start():]
                    break
        if music_playing() and set(re.findall(r"\w+", user_text.lower().replace("ё", "е"))) & MUSIC_STOP_WORDS:   # «стоп» — без имени, в любом месте фразы
            music_stop()
            print("(музыку выключила)")
            awake_until = time.time() + FOLLOWUP
            continue
        if WAKE and not called and turn_start > awake_until:
            print("(не мне — меня не позвали по имени)")
            heard_at = 0
            continue
        rest = WAKE_RE.sub("", user_text).strip(" .!?,")
        if WAKE and called and not rest:   # только «Карен!» — откликаемся и ждём вопрос
            say({"kk": "Иә?", "ru": "Да?", "en": "Yes?"}[LANG])
            wait_until_spoken()
            awake_until = time.time() + FOLLOWUP
            continue

        if is_sleep_command(rest if WAKE else user_text):
            go_to_sleep()
            break

        mc = music_command(rest if WAKE else user_text)
        if mc:
            link.line("heard", user_text)
            if mc == "off":
                was = music_playing()
                music_stop()
                say({"ru": "Выключила.", "en": "Stopped.", "kk": "Өшірдім."}[LANG] if was else
                    {"ru": "Музыка и так не играет.", "en": "No music is playing.", "kk": "Әуен ойнап тұрған жоқ."}[LANG])
                wait_until_spoken()
                awake_until = time.time() + FOLLOWUP
            else:
                music_play(mc, LANG)
                awake_until = 0   # слова песни — не вопросы: дальше только по имени (или «стоп»)
            continue

        if is_faces_command(user_text):
            link.line("heard", user_text)
            show_faces(LANG)
            awake_until = time.time() + FOLLOWUP
            continue

        # Команда в конце длинной фразы («…она быстро может ездить. Карен, вперёд») — проверяем и текст после
        # последнего «Карен»: целиком такая фраза командой не считается, и Gemini только делал вид, что едет.
        tails = [m.end() for m in WAKE_RE.finditer(user_text)]
        after_name = user_text[tails[-1]:].strip(" .!?,").lower() if tails else ""
        if link.handle_voice((rest if WAKE else user_text).lower().strip(" .!?,")) or (
                after_name and after_name != rest.lower() and link.handle_voice(after_name)):   # «чуть-чуть вперёд», «покружись», «сыграем в крестики-нолики», «центр»
            link.line("heard", user_text)
            wait_until_spoken()
            awake_until = time.time() + FOLLOWUP
            continue

        t = time.time()
        link.line("heard", user_text)
        music_stop()   # отвечает — музыку выключаем, иначе её не слышно
        ask_and_speak(user_text)
        speak_listening_for_stop()   # пока она говорит, слушаем только «стоп»
        set_state("обычное")
        awake_until = time.time() + FOLLOWUP   # можно продолжать без имени
        print(f"(ответ занял {time.time() - t:.1f} сек)")

    except sr.UnknownValueError:
        set_state("обычное")
        print("Не удалось распознать речь, повторите.")
    except sr.WaitTimeoutError:
        print("Тишина... (превышено время ожидания)")
    except Exception as e:
        set_state("обычное")
        print(f"Произошла ошибка: {e}")
        if isinstance(e, OSError) or "device" in str(e).lower() or "stream" in str(e).lower():
            switch_mic("прежний микрофон не отвечает")   # выдернули USB или отвалился INMP441
        time.sleep(1)   # например, микрофон не открылся: не крутимся вхолостую
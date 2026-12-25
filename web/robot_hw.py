"""Железо робота Карен (только Raspberry Pi): колёса, лицо на экране, динамик, датчики.

Используют: robot_agent.py (робот подключается к сайту на Render) и app.py с KAREN_ROBOT=1 (локальный пульт).
"""
import os, re, json, time, array, glob, queue, asyncio, threading, subprocess, concurrent.futures

import karen_tts
import karen_commands

# «Компьютерный» фильтр — для голоса вида "fx" (Настоящая Карен и запасной edge-tts), см. karen_tts.py.
VOICE_FX = ("highpass=f=170,lowpass=f=5200,aecho=0.85:0.6:11:0.22,"
            "flanger=delay=1.5:depth=1.2:regen=-20:width=35:speed=0.25,"
            "equalizer=f=1800:t=q:w=1.2:g=2.5,volume=2.2,alimiter=limit=0.9")
CLEAN_FX = "volume=2.2,alimiter=limit=0.9"   # Ассистент: чистый голос, динамик тихий — только громкость
HOME = os.path.expanduser("~")
# Голосовая Карен запускается из папки репозитория (~/karen-github), старая копия — ~/Жүктемелер
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KAREN_DIR = os.environ.get("KAREN_DIR") or (REPO if os.path.exists(os.path.join(REPO, "Karen2.py")) else os.path.join(HOME, "Жүктемелер"))
STATE_FILE = os.environ.get("KAREN_STATE_FILE", os.path.join(KAREN_DIR, "состояние.json"))
KAREN_START = next((p for p in (os.path.join(REPO, "karen-start.sh"), os.path.join(HOME, "karen-start.sh")) if os.path.exists(p)),
                   os.path.join(HOME, "karen-start.sh"))
KAREN_LOG = os.path.join(HOME, ".cache", "karen-logs", "karen.log")
MUSIC_REQ_FILE = os.path.join(os.path.dirname(STATE_FILE), ".karen-music")   # песня с пульта -> Karen2.py
HUSH_FILE = os.path.join(os.path.dirname(STATE_FILE), ".karen-hush")   # кнопка «Замолчи» на пульте -> Karen2.py
SCREEN_FILE = os.path.join(os.path.dirname(STATE_FILE), "экран.json")   # игра и езда поверх лица (читает страница лица)
MODE_FILE = os.environ.get("KAREN_MODE_FILE", os.path.join(HOME, ".config", "karen-mode"))   # читает и Karen2.py
FACES = {"обычное", "грусть", "злость", "удивление", "думает", "сонная", "слушает", "подмигивает"}
SPEED_BOOST = 1 / 0.7   # обычная скорость (70% на сайте и в чате) = полная мощность колёс; 1 = как раньше
DEADMAN = 0.7   # сек без команды «ехать» -> стоп (отпустили кнопку, пропала связь)

# ---------- Колёса (драйвер L298N) ----------
left = right = None
motor_error = ""
try:
    if not os.path.exists("/dev/gpiochip0"):
        raise RuntimeError("это не Raspberry Pi")
    from gpiozero import Motor
    left = Motor(forward=17, backward=27, pwm=True)               # IN1=GPIO17 (pin11) вперёд, IN2=GPIO27 (pin13) назад (направления поменяны 22.12.2026)
    right = Motor(forward=23, backward=22, enable=13, pwm=True)   # IN4=GPIO23 вперёд, IN3=GPIO22 назад, ENB=GPIO13 (направления поменяны 22.12.2026)
except Exception as e:   # например, колёса уже заняты другой программой
    motor_error = f"Колёса недоступны: {e}"
    print(motor_error)

_lock = threading.Lock()
_drive_until = 0.0
motion = {"left": 0.0, "right": 0.0}


def _apply(l, r):
    if not left:
        return
    with _lock:
        for m, v in ((left, l), (right, r)):
            if v > 0.02:
                m.forward(min(v, 1.0))
            elif v < -0.02:
                m.backward(min(-v, 1.0))
            else:
                m.stop()
        motion["left"], motion["right"] = round(l, 2), round(r, 2)


def drive(l: float, r: float, seconds: float = DEADMAN):
    """Ехать; если за `seconds` не придёт новая команда — стоп."""
    global _drive_until
    if not left:
        raise RuntimeError(motor_error or "Колёса не подключены")
    l, r = max(-1, min(1, l * SPEED_BOOST)), max(-1, min(1, r * SPEED_BOOST))
    _drive_until = time.time() + (seconds if (l or r) else 0)
    _apply(l, r)
    if seconds > DEADMAN:   # команда «чуть вперёд» / «покружись» (не кнопка пульта) — показать на экране
        set_screen(motion={"left": round(l, 2), "right": round(r, 2), "start": time.time(), "until": time.time() + seconds})


def stop():
    global _drive_until
    _drive_until = 0
    _apply(0, 0)


def _watchdog():
    while True:
        time.sleep(0.1)
        if (motion["left"] or motion["right"]) and time.time() > _drive_until:
            _apply(0, 0)


if left:
    threading.Thread(target=_watchdog, daemon=True).start()

drive_command = karen_commands.drive_command   # «вперёд», «чуть-чуть назад», «покружись», «стоп» (ru/kk/en)


# ---------- Лицо на экране робота (читает «Лицо Карен.html») ----------
def set_face(face: str, talking: bool = False, voice: dict | None = None):
    if face == "говорит":   # кнопка «говорит» на сайте: только волна на весь экран, пока не выберут другое
        talking = True
    elif face not in FACES:
        return
    state = {"лицо": face, "говорит": talking, "выход": False}
    if voice:
        state["голос"] = voice   # громкость по времени: волна повторяет голос
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        print("Ошибка записи состояния:", e)


_screen = {}


def set_screen(game=None, motion=None):
    """Игра в крестики-нолики и езда — в экран.json; страница лица рисует их поверх лица."""
    if game is not None:
        _screen["игра"] = game
    if motion is not None:
        _screen["движение"] = motion
    tmp = SCREEN_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_screen, f, ensure_ascii=False)
        os.replace(tmp, SCREEN_FILE)
    except OSError as e:
        print("Ошибка записи экрана:", e)


def get_face():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            s = json.load(f)
        return s.get("лицо", "обычное"), bool(s.get("говорит"))
    except Exception:
        return "обычное", False


# ---------- Голос из динамика робота ----------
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


_synth_pool = concurrent.futures.ThreadPoolExecutor(3)   # несколько фраз качаются одновременно
_play_q = queue.Queue()   # звук фраз (future) строго по порядку


def _synth(text):
    """-> (вид голоса "fx"/"clean", звук)."""
    try:
        return asyncio.run(karen_tts.speech_bytes(text, "ru", get_mode()))
    except Exception as e:
        print("Ошибка озвучки:", e)
        return "fx", b""


_say_gen = 0      # растёт при «замолчи»: фразы, поставленные раньше, не играются
_player = None    # ffplay, который сейчас говорит


def _play_worker():
    global _player
    while True:
        gen, fut = _play_q.get()
        kind, audio = fut.result()
        if audio and gen == _say_gen:
            try:
                levels = voice_levels(audio)
                set_face("обычное", True,   # во время речи лицо всегда обычное, волна голоса под ним
                         voice={"старт": int(time.time() * 1000) + VOICE_LAG_MS, "шаг": 20, "уровни": levels})
                _player = subprocess.Popen(["ffplay", "-nodisp", "-autoexit", "-loglevel", "error", "-i", "pipe:0",
                                            "-af", VOICE_FX if kind == "fx" else CLEAN_FX],
                                           stdin=subprocess.PIPE)
                try:
                    _player.communicate(audio, timeout=120)
                except subprocess.TimeoutExpired:
                    _player.kill()
                finally:
                    _player = None
            except Exception as e:
                print("Ошибка озвучки:", e)
        if _play_q.empty():
            set_face("обычное")


threading.Thread(target=_play_worker, daemon=True).start()


def say(text: str, face: str = "обычное"):
    """Озвучить фразу через динамик робота (в фоне, по очереди)."""
    text = re.sub(r"[*_#`]", "", text).strip()
    if text:
        _play_q.put((_say_gen, _synth_pool.submit(_synth, text)))   # качаем сразу, играем по очереди


def hush():
    """Кнопка «стоп» на сайте: замолчать сразу и выбросить очередь фраз. Проверено 27.11.2026 — не менять."""
    global _say_gen
    _say_gen += 1
    while True:
        try:
            _play_q.get_nowait()
        except queue.Empty:
            break
    p = _player
    if p and p.poll() is None:
        p.kill()
    set_face("обычное")
    try:   # голосовой Карен (Karen2.py) — тоже замолчать и выключить музыку: она следит за этим файлом
        with open(HUSH_FILE, "w") as f:
            f.write(str(time.time()))
    except OSError:
        pass


def music(query: str):
    """Поле «Включить песню» на пульте: голосовая Карен (Karen2.py) следит за этим файлом и включает песню."""
    query = re.sub(r"\s+", " ", query).strip()[:120]
    if not query:
        return
    tmp = MUSIC_REQ_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"q": query, "t": time.time()}, f, ensure_ascii=False)
    os.replace(tmp, MUSIC_REQ_FILE)


def set_volume(percent: int):
    """Ползунок громкости на пульте: громкость динамика робота (и голос, и музыка), 0..100 %."""
    percent = max(0, min(100, int(percent)))
    subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent}%"], timeout=5)


def get_volume():
    try:
        out = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, timeout=3).stdout
        return round(float(out.split()[1]) * 100)
    except Exception:
        return None


# ---------- Голосовая Карен (Karen2.py: микрофон + лицо на весь экран) ----------
def karen_running() -> bool:
    return subprocess.run(["pgrep", "-f", r"Karen2\.py"], capture_output=True).returncode == 0


def karen_start():
    subprocess.Popen(["bash", KAREN_START], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def karen_stop():
    subprocess.run(["pkill", "-f", r"karen-env/bin/python -u .*Karen2\.py"])
    set_face("обычное")


# ---------- Версия Карен: «Настоящая» / «Ассистент» (кнопка на сайте) ----------
def set_mode(mode: str):
    """Записывает версию в файл; голосовая Карен (Karen2.py) перечитывает его перед каждым ответом."""
    if mode not in ("real", "assistant"):
        return
    try:
        os.makedirs(os.path.dirname(MODE_FILE), exist_ok=True)
        with open(MODE_FILE, "w", encoding="utf-8") as f:
            f.write(mode)
    except OSError as e:
        print("Ошибка записи версии:", e)


def get_mode():
    try:
        with open(MODE_FILE, encoding="utf-8") as f:
            return f.read().strip() or "real"
    except OSError:
        return "real"


# ---------- Датчики ----------
def _read(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return default


_prev_cpu = None


def _cpu_percent():
    global _prev_cpu
    parts = _read("/proc/stat").split("\n", 1)[0].split()[1:]
    if not parts:
        return None
    vals = list(map(int, parts))
    idle, total = vals[3] + vals[4], sum(vals)
    pct = None
    if _prev_cpu:
        di, dt = idle - _prev_cpu[0], total - _prev_cpu[1]
        pct = round(100 * (1 - di / dt), 1) if dt else 0.0
    _prev_cpu = (idle, total)
    return pct


def read_throttled():
    """vcgencmd get_throttled -> число с битами (0x1 — просадка питания сейчас) или None (не Raspberry Pi)."""
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2).stdout
        return int(out.split("=")[1], 16) if "=" in out else None
    except Exception:
        return None


def read_health():
    """Для уведомлений в Telegram: (температура CPU °C, get_throttled, uptime с). Лёгкая проверка без pgrep."""
    temp = _read("/sys/class/thermal/thermal_zone0/temp").strip()
    return (round(int(temp) / 1000, 1) if temp.isdigit() else None, read_throttled(),
            int(float(_read("/proc/uptime", "0").split()[0])))


def telemetry() -> dict:
    temp = _read("/sys/class/thermal/thermal_zone0/temp").strip()
    mem = dict(re.findall(r"^(\w+):\s+(\d+)", _read("/proc/meminfo"), re.M))
    wifi = None
    for line in _read("/proc/net/wireless").splitlines()[2:]:
        p = line.split()
        if len(p) > 3:
            wifi = int(float(p[3]))   # dBm
    throttled = read_throttled()
    face, talking = get_face()
    total, avail = int(mem.get("MemTotal", 0)), int(mem.get("MemAvailable", 0))
    return {
        "cpu_temp": round(int(temp) / 1000, 1) if temp.isdigit() else None,
        "cpu": _cpu_percent(),
        "ram": round(100 * (1 - avail / total), 1) if total else None,
        "uptime": int(float(_read("/proc/uptime", "0").split()[0])),
        "wifi_dbm": wifi,
        "undervoltage": bool(throttled & 0x1) if throttled is not None else None,
        "throttled": throttled,
        "face": face,
        "talking": talking,
        "motors": left is not None,
        "motor_error": motor_error,
        "motion": dict(motion),
        "karen_voice": karen_running(),
        "karen_mode": get_mode(),
        "volume": get_volume(),
    }


def follow_karen_log():
    """Генератор новых реплик голосовой Карен из её лога: ('user'|'karen', текст)."""
    pos = os.path.getsize(KAREN_LOG) if os.path.exists(KAREN_LOG) else 0
    while True:
        try:
            size = os.path.getsize(KAREN_LOG)
            if size < pos:   # лог начат заново (перезапуск Карен)
                pos = 0
            if size > pos:
                with open(KAREN_LOG, encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    chunk = f.read()
                    pos = f.tell()
                for line in chunk.splitlines():
                    m = re.match(r"Вы(?: \(\w+\))?: ", line)   # Karen2.py пишет «Вы (kk): ...»
                    if m:
                        yield "user", line[m.end():].strip()
                    elif line.startswith("Карен: "):
                        yield "karen", line[7:].strip()
        except OSError:
            pass
        yield None

"""Карен — IoT-сайт: презентация, чат, пульт и датчики настоящего робота.

Схема:  телефон/ноутбук  ->  этот сайт (Render)  <-WebSocket-  робот (Raspberry Pi, robot_agent.py)
                                   |
                                 агент LangChain + Gemini (ответы, karen_agent.py) + голос (karen_tts.py)

Переменные окружения:
  GEMINI_API_KEY   ключ Gemini (обязательно)
  KAREN_PASSWORD   пароль для пульта и чата
  ROBOT_TOKEN      секрет, с которым робот подключается к сайту
  KAREN_MODE       версия при старте: assistant (Ассистент Карен, с памятью; по умолчанию) или real (Настоящая Карен)
  KAREN_ROBOT=1    режим «сайт запущен прямо на роботе» (без облака, колёса напрямую)
  TG_TOKEN, TG_CHAT_ID  Telegram-бот: сообщение, если робот офлайн больше 30 с (перегрев и питание шлёт сам робот)
  DATABASE_URL     внешний Postgres для памяти Карен (имя хозяина, факты, история); без него — память до перезапуска
"""
import os, re, json, time, asyncio, datetime, secrets, collections
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
import contextlib
import karen_agent
import karen_alerts
import karen_commands
import karen_game
import karen_memory
import karen_prompts
import karen_tts

# ---------- Настройки ----------
CITY = os.environ.get("KAREN_CITY", "Алматы")
TZ = ZoneInfo(os.environ.get("KAREN_TZ", "Asia/Almaty"))
PASSWORD = os.environ.get("KAREN_PASSWORD", "")   # пусто = без пароля (только для локального теста!)
ROBOT_TOKEN = os.environ.get("ROBOT_TOKEN", "")
LOCAL_ROBOT = os.environ.get("KAREN_ROBOT") == "1"

if not os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_API_KEY"):
    raise SystemExit("Нужен ключ Gemini: export GEMINI_API_KEY=...")

# Язык ответа = язык вопроса (так же, как голос выбирает язык в karen_tts.lang_of). Без этой подсказки
# Карен с русским промтом отвечала по-русски на английские и на часть казахских вопросов.
ANSWER_LANG = {
    "ru": "Answer language: Russian. Reply only in Russian, names too (Планктон, not Plankton).",
    "en": "Answer language: English. Reply only in English, names too (Plankton, not Планктон).",
    "kk": "Answer language: Kazakh. Reply only in Kazakh (Жауап тек қазақша).",
}


def user_text(now, message):
    """Сообщение для Gemini: время, вопрос и в конце — язык ответа по языку вопроса."""
    return f"[Сейчас: {now}] {message}\n[{ANSWER_LANG[karen_tts.lang_of(message, 'ru')]}]"


AGENTS = {m: karen_agent.make_agent(m, CITY, site=True) for m in karen_prompts.MODES}


memory = karen_memory.Memory()
MEMORY_MODES = {"assistant"}   # память — только у «Ассистента Карен»; «Настоящая Карен» работает как раньше


def uses_memory(mode):
    return mode in MEMORY_MODES


_memory_agents = {}   # (версия, текст памяти) -> агент: пересоздаём, только когда память изменилась


def agent_for(mode):
    """Агент версии Карен + то, что она помнит о хозяине (только у версий с памятью)."""
    block = memory.prompt_block() if uses_memory(mode) else ""
    if not block:
        return AGENTS[mode]
    key = (mode, block)
    if key not in _memory_agents:
        _memory_agents.clear()
        _memory_agents[key] = karen_agent.make_agent(mode, CITY, site=True, extra=block)
    return _memory_agents[key]


def chat_messages(now, message, mode, history):
    """Ассистент: последние сообщения из памяти + новый вопрос. Настоящая Карен: история из браузера, как раньше.
    Подряд идущие реплики одной стороны склеиваем, разговор начинаем с реплики человека — так Gemini принимает
    историю без ошибок."""
    past = memory.recent() if uses_memory(mode) else [(t.role, t.text) for t in history[-20:]]
    turns = []
    for role, text in past:
        if turns and turns[-1][0] == role:
            turns[-1] = (role, turns[-1][1] + "\n" + text)
        else:
            turns.append((role, text))
    while turns and turns[0][0] != "user":
        turns.pop(0)
    if turns and turns[-1][0] == "user":   # новый вопрос тоже от человека: склеиваем с последней репликой
        role, text = turns.pop()
        return karen_agent.messages(turns, text + "\n" + user_text(now, message))
    return karen_agent.messages(turns, user_text(now, message))


def remember_message(mode, user, answer, source="site"):
    if uses_memory(mode):
        memory.add_message("user", user, source)
        memory.add_message("model", answer, source)


def remember_command(message, mode):
    """«Запомни, что…» -> ответ Карен (факт уже сохранён) или None, если это не команда или у версии нет памяти."""
    if not uses_memory(mode):
        return None
    parsed = karen_memory.parse_remember(message)
    if not parsed:
        return None
    kind, value = parsed
    if kind == "name":
        memory.set_owner(value)
    else:
        memory.add_fact(kind, value)
    add_event("cmd", "Память: " + (f"имя хозяина — {value}" if kind == "name" else value))
    answer = karen_memory.remember_answer(kind, value, karen_tts.lang_of(message, "ru"), mode, memory.owner)
    remember_message(mode, message, answer)
    return answer


# Состояние Карен, которым управляют кнопки сайта: версия (real/assistant) и питание (вкл/выкл).
MODE = karen_prompts.norm_mode(os.environ.get("KAREN_MODE", "real"))   # одна Карен
POWER = True

FACES = {"обычное", "грусть", "злость", "удивление", "думает", "сонная", "слушает", "подмигивает"}

telegram = karen_alerts.Telegram()
offline_alert = karen_alerts.OfflineAlert(telegram.send)


async def watch_robot_offline():
    """Робот офлайн: нет данных больше 30 с -> одно сообщение в Telegram; вернулся -> «снова в сети»."""
    while True:
        await asyncio.sleep(5)
        try:
            offline_alert.check()
        except Exception as e:
            print("Ошибка проверки связи с роботом:", e)


@contextlib.asynccontextmanager
async def lifespan(_app):
    task = None if LOCAL_ROBOT else asyncio.create_task(watch_robot_offline())
    yield
    if task:
        task.cancel()


app = FastAPI(title="Карен", lifespan=lifespan)
HERE = os.path.dirname(os.path.abspath(__file__))


_auth_fails = {}   # ip -> время неверных попыток пароля
AUTH_MAX_FAILS, AUTH_WINDOW = 10, 600   # 10 ошибок за 10 минут -> пауза (короткий пароль не подобрать перебором)


def _client_ip(request: Request):
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "")


def check_auth(request: Request):
    if not PASSWORD:
        return
    ip, now = _client_ip(request), time.time()
    fails = [t for t in _auth_fails.get(ip, []) if now - t < AUTH_WINDOW]
    if len(fails) >= AUTH_MAX_FAILS:
        raise HTTPException(429, "Слишком много попыток, подождите")
    if not secrets.compare_digest(request.headers.get("x-karen-password", ""), PASSWORD):
        fails.append(now)
        _auth_fails[ip] = fails
        raise HTTPException(401, "Нужен пароль")
    _auth_fails.pop(ip, None)


def check_auth_or_robot(request: Request):
    """Езда и игра: пароль пульта или токен робота (голосовая Карен на роботе шлёт свой ROBOT_TOKEN —
    пароль пульта ей знать не нужно). Остальное в пульте — только по паролю."""
    token = request.headers.get("x-robot-token", "")
    if ROBOT_TOKEN and token and secrets.compare_digest(token, ROBOT_TOKEN):
        return
    check_auth(request)


# ======================= Связь с роботом =======================
# Журнал событий для сайта: что услышала/сказала Карен, команды пульта, чат.
events = collections.deque(maxlen=200)
_event_id = 0


def add_event(kind: str, text: str):
    global _event_id
    _event_id += 1
    events.append({"id": _event_id, "t": time.time(), "kind": kind, "text": text})


class CloudRobot:
    """Робот подключается сам: WebSocket /ws/robot (robot_agent.py)."""

    def __init__(self):
        self.ws = None
        self.lock = asyncio.Lock()
        self.telemetry = {}
        self.telemetry_at = 0.0
        self.connected_at = 0.0

    @property
    def online(self):
        return self.ws is not None

    async def send(self, msg: dict):
        if not self.ws:
            raise HTTPException(503, "Робот не в сети")
        async with self.lock:
            try:
                await self.ws.send_json(msg)
            except Exception:
                raise HTTPException(503, "Связь с роботом прервалась")

    def status(self):
        return self.telemetry


class LocalRobot:
    """Сайт запущен прямо на роботе: колёса и лицо напрямую."""

    def __init__(self):
        import robot_hw
        self.hw = robot_hw
        self.connected_at = time.time()
        self.telemetry_at = 0.0
        self._tel = {}
        import threading

        def follow():
            for item in robot_hw.follow_karen_log():
                if item is None:
                    time.sleep(0.5)
                else:
                    add_event("heard" if item[0] == "user" else "said", item[1])
        threading.Thread(target=follow, daemon=True).start()

    online = True

    async def send(self, msg: dict):
        hw, t = self.hw, msg["type"]
        try:
            if t == "drive":
                hw.drive(msg["left"], msg["right"], msg.get("seconds", hw.DEADMAN))
            elif t == "stop":
                hw.stop()
            elif t == "face":
                hw.set_face(msg["face"])
            elif t == "say":
                hw.say(msg["text"], msg.get("face", "обычное"))
            elif t == "hush":
                hw.hush()
            elif t == "karen":
                hw.karen_start() if msg["on"] else hw.karen_stop()
            elif t == "mode":
                hw.set_mode(msg["mode"])
            elif t == "game":
                hw.set_screen(game=msg["game"])
        except RuntimeError as e:
            raise HTTPException(503, str(e))

    def status(self):
        if time.time() - self.telemetry_at > 1.5:
            self._tel = self.hw.telemetry()
            self.telemetry_at = time.time()
        return self._tel


robot = LocalRobot() if LOCAL_ROBOT else CloudRobot()


@app.websocket("/ws/robot")
async def robot_socket(ws: WebSocket):
    if LOCAL_ROBOT or not ROBOT_TOKEN or not secrets.compare_digest(ws.headers.get("x-robot-token", ""), ROBOT_TOKEN):
        await ws.close(code=4401)
        return
    await ws.accept()
    old, robot.ws = robot.ws, ws
    if old:
        try:
            await old.close()
        except Exception:
            pass
    robot.connected_at = time.time()
    add_event("system", "Робот подключился к сайту")
    try:
        await ws.send_json({"type": "mode", "mode": MODE})   # робот узнаёт текущую версию Карен
    except Exception:
        pass
    try:
        while True:
            msg = await ws.receive_json()
            t = msg.get("type")
            if t == "telemetry":
                robot.telemetry = msg.get("data") or {}
                robot.telemetry_at = time.time()
                offline_alert.seen(robot.telemetry_at)
            elif t in ("heard", "said"):
                add_event(t, str(msg.get("text", ""))[:2000])
                if uses_memory(MODE):
                    memory.add_message("user" if t == "heard" else "model", str(msg.get("text", ""))[:2000], "robot")
            elif t == "error":
                add_event("error", str(msg.get("msg", ""))[:500])
    except (WebSocketDisconnect, Exception):
        pass
    finally:
        if robot.ws is ws:
            robot.ws = None
            robot.telemetry = {}
            add_event("system", "Робот отключился")


# ======================= Страницы =======================
@app.get("/")
def site():
    return FileResponse(os.path.join(HERE, "site.html"), headers={"Cache-Control": "no-cache"})


@app.get("/app")
def control_app():
    return FileResponse(os.path.join(HERE, "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/voice")
def voice_page():
    """Старой страницы проверки голоса больше нет — ведём в пульт."""
    return RedirectResponse("/app")


@app.get("/face.js")
def face_js():
    return FileResponse(os.path.join(HERE, "face.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})   # телефон всегда берёт свежую версию


MEDIA_DIR = os.path.join(HERE, "media")   # фото и видео сборки для страницы-презентации
MEDIA_RE = re.compile(r"[\w.-]+\.(jpe?g|png|webp|gif|mp4|webm)", re.I)


@app.get("/api/media")
def media_list():
    """Файлы из web/media для галереи на главной (по имени: 01-корпус.jpg, 02-...)."""
    if not os.path.isdir(MEDIA_DIR):
        return []
    return sorted(n for n in os.listdir(MEDIA_DIR) if MEDIA_RE.fullmatch(n) and os.path.isfile(os.path.join(MEDIA_DIR, n)))


@app.get("/media/{name}")
def media_file(name: str):
    path = os.path.join(MEDIA_DIR, name)
    if not MEDIA_RE.fullmatch(name) or not os.path.isfile(path):
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/karen3d.js")
def karen3d_js():
    return FileResponse(os.path.join(HERE, "karen3d.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/intro3d.js")
def intro3d_js():
    return FileResponse(os.path.join(HERE, "intro3d.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/healthz", response_class=PlainTextResponse)
def healthz():
    return "ok"


@app.get("/api/public")
def public_status():
    """Для страницы-презентации: в сети ли робот и пара безобидных цифр."""
    tel = robot.status() if robot.online else {}
    return {"online": robot.online, "cpu_temp": tel.get("cpu_temp"), "face": tel.get("face"),
            "karen_voice": tel.get("karen_voice"), "uptime": tel.get("uptime"),
            "mode": MODE, "mode_name": karen_prompts.MODES[MODE], "power": POWER}


# ======================= API пульта =======================
class Turn(BaseModel):
    role: str = Field(pattern="^(user|model)$")
    text: str = Field(max_length=4000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[Turn] = Field(default_factory=list, max_length=40)
    robot_voice: bool = False


class VolumeIn(BaseModel):
    value: int = Field(ge=0, le=100)


class MusicIn(BaseModel):
    query: str = Field(min_length=1, max_length=120)


class SayIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    face: str = Field(default="обычное", max_length=20)


class DriveIn(BaseModel):
    left: float = Field(ge=-1, le=1)
    right: float = Field(ge=-1, le=1)
    seconds: float | None = Field(default=None, ge=0, le=10)   # команда «чуть вперёд» / «покружись»: ехать столько и встать
    label: str = Field(default="", max_length=120)             # что записать в журнал (голосовая команда, кнопка)


class GameMoveIn(BaseModel):
    cell: int = Field(ge=0, le=8)
    source: str = Field(default="сайт", max_length=20)


class GameNewIn(BaseModel):
    karen_first: bool = False
    source: str = Field(default="сайт", max_length=20)


class FaceIn(BaseModel):
    face: str = Field(max_length=20)


class KarenIn(BaseModel):
    on: bool


class ModeIn(BaseModel):
    mode: str = Field(pattern="^(real|assistant)$")


@app.get("/api/ping")
def ping(request: Request):
    check_auth(request)
    return {"ok": True, "robot": robot.online, "local": LOCAL_ROBOT, "mode": MODE, "power": POWER}


@app.get("/api/status")
def status(request: Request, since: int = 0):
    check_auth(request)
    tel = robot.status() if robot.online else {}
    return {
        "online": robot.online,
        "local": LOCAL_ROBOT,
        "mode": MODE,
        "power": POWER,
        "telemetry": tel,
        "age": round(time.time() - robot.telemetry_at, 1) if robot.telemetry_at else None,
        "connected_for": int(time.time() - robot.connected_at) if robot.online else 0,
        "events": [e for e in events if e["id"] > since],
        "game": game.state(),
    }


@app.post("/api/drive")
async def drive(body: DriveIn, request: Request):
    check_auth_or_robot(request)
    msg = {"type": "drive", "left": body.left, "right": body.right}
    if body.seconds is not None:
        msg["seconds"] = body.seconds
    await robot.send(msg)
    if body.label:
        add_event("cmd", body.label)
    return {"ok": True}


@app.post("/api/stop")
async def stop(request: Request):
    check_auth_or_robot(request)
    await robot.send({"type": "stop"})
    return {"ok": True}


@app.post("/api/face")
async def face(body: FaceIn, request: Request):
    check_auth(request)
    if body.face not in FACES and body.face != "говорит":   # «говорит» = обычное лицо + волна
        raise HTTPException(400, "Нет такого лица")
    await robot.send({"type": "face", "face": body.face})
    add_event("cmd", f"Лицо: {body.face}")
    return {"ok": True}


@app.post("/api/robot-say")
async def robot_say(body: SayIn, request: Request):
    check_auth(request)
    await robot.send({"type": "say", "text": body.text, "face": body.face if body.face in FACES else "обычное"})
    add_event("cmd", f"Сказать через робота: {body.text}")
    return {"ok": True}


HUSH_AT = 0.0   # когда нажали «стоп речи»: ответы, начатые раньше, роботу больше не отправляем


@app.post("/api/hush")
async def hush(request: Request):
    """Кнопка «стоп» в чате: робот сразу замолкает. Проверено 27.11.2026 — не менять."""
    global HUSH_AT
    check_auth(request)
    HUSH_AT = time.time()
    await robot.send({"type": "hush"})
    add_event("cmd", "Замолчать")
    return {"ok": True}


@app.post("/api/volume")
async def volume(body: VolumeIn, request: Request):
    """Ползунок громкости на пульте: громкость динамика робота."""
    check_auth(request)
    await robot.send({"type": "volume", "value": body.value})
    add_event("cmd", f"Громкость {body.value}%")
    return {"ok": True}


@app.post("/api/music")
async def music(body: MusicIn, request: Request):
    """Поле «Включить песню» на пульте: робот ищет песню на YouTube и играет (с эквалайзером на экране)."""
    check_auth(request)
    await robot.send({"type": "music", "query": body.query})
    add_event("cmd", f"Песня: {body.query}")
    return {"ok": True}


@app.post("/api/karen")
async def karen_power(body: KarenIn, request: Request):
    check_auth(request)
    await robot.send({"type": "karen", "on": body.on})
    add_event("cmd", "Голосовая Карен: " + ("включить" if body.on else "выключить"))
    return {"ok": True}


@app.post("/api/mode")
async def set_mode(body: ModeIn, request: Request):
    """Переключатель на сайте: «Настоящая Карен» / «Ассистент Карен» (и в чате, и в голосовой Карен робота)."""
    global MODE
    check_auth(request)
    MODE = karen_prompts.norm_mode(body.mode)
    if robot.online:
        try:
            await robot.send({"type": "mode", "mode": MODE})
        except HTTPException:
            pass
    add_event("cmd", "Версия: " + karen_prompts.MODES[MODE])
    return {"ok": True, "mode": MODE}


@app.post("/api/power")
async def power(body: KarenIn, request: Request):
    """Кнопка ⏻ на сайте: выключить — Карен замолкает, голосовая Карен на роботе гаснет, чат не отвечает;
    включить — всё обратно (голосовая Карен на роботе запускается)."""
    global POWER, HUSH_AT
    check_auth(request)
    POWER = body.on
    if not POWER:
        HUSH_AT = time.time()
    if robot.online:
        try:
            if not POWER:
                await robot.send({"type": "hush"})
            await robot.send({"type": "karen", "on": POWER})
            await robot.send({"type": "face", "face": "обычное" if POWER else "сонная"})
        except HTTPException:
            pass
    add_event("cmd", "Карен " + ("включена" if POWER else "выключена"))
    return {"ok": True, "power": POWER}


def check_power():
    if not POWER:
        raise HTTPException(409, "Карен выключена. Включи её кнопкой ⏻ вверху.")


drive_command = karen_commands.drive_command   # «вперёд», «чуть-чуть назад», «покружись», «стоп» (ru/kk/en)


# ======================= Крестики-нолики: сайт + экран робота + голос =======================
game = karen_game.Game()


async def game_broadcast(message):   # игра — только на экране, без озвучки
    """Доску — на экран робота (поверх лица), реплику — в журнал сайта (голосом не говорится)."""
    state = game.state()
    if message:
        add_event("game", message)
    if not robot.online:
        return
    try:
        await robot.send({"type": "game", "game": state})   # ходы Карен не озвучиваются: просто играем на экране
    except HTTPException:
        pass


@app.get("/api/game")
def game_state(request: Request):
    check_auth(request)
    return game.state()


@app.post("/api/game/new")
async def game_new(body: GameNewIn, request: Request):
    check_auth_or_robot(request)
    message = game.new(karen_first=body.karen_first)
    add_event("cmd", f"Новая игра в крестики-нолики ({body.source})")
    await game_broadcast(message)
    return {"ok": True, "message": message, "game": game.state()}


@app.post("/api/game/move")
async def game_move(body: GameMoveIn, request: Request):
    check_auth_or_robot(request)
    ok, message = game.move(body.cell)
    if ok:
        add_event("cmd", f"Ход в игре: {karen_game.CELL_NAMES[body.cell]} ({body.source})")
    await game_broadcast(message)
    return {"ok": ok, "message": message, "game": game.state()}


@app.post("/api/game/stop")
async def game_stop(request: Request):
    check_auth_or_robot(request)
    message = game.stop()
    await game_broadcast(message)
    return {"ok": True, "message": message, "game": game.state()}


@app.post("/api/chat")
async def chat(body: ChatIn, request: Request):
    check_auth(request)
    check_power()
    add_event("chat_user", body.message)
    mode = MODE
    remembered = remember_command(body.message, mode)
    if remembered:
        add_event("chat_karen", remembered)
        if body.robot_voice and robot.online:
            try:
                await robot.send({"type": "say", "text": remembered, "face": "подмигивает"})
            except HTTPException:
                pass
        return {"text": remembered, "face": "подмигивает"}
    cmd = drive_command(body.message) if robot.online else None
    if cmd:
        l, r, secs, answer = cmd
        try:
            if secs:
                await robot.send({"type": "drive", "left": l, "right": r, "seconds": secs})
            else:
                await robot.send({"type": "stop"})
        except HTTPException as e:
            answer = e.detail
        add_event("chat_karen", answer)
        if body.robot_voice:
            await robot.send({"type": "say", "text": answer, "face": "обычное"})
        return {"text": answer, "face": "обычное", "drove": True}

    now = datetime.datetime.now(TZ).strftime("%A, %d.%m.%Y, %H:%M")
    msgs = chat_messages(now, body.message, mode, body.history)
    try:
        text = (await karen_agent.answer(agent_for(mode), msgs)).strip()
    except Exception as e:
        print("Ошибка агента Карен:", e)
        raise HTTPException(502, "Карен не смогла связаться с мозгом. Попробуй ещё раз.")
    face = "обычное"
    m = re.match(r"^\s*\[([^\]]+)\]\s*", text)
    if m:
        if m.group(1).strip().lower() in FACES:
            face = m.group(1).strip().lower()
        text = text[m.end():]
    text = re.sub(r"[*_#`]", "", text).strip() or "Ой, мои микросхемы задумались. Повтори, пожалуйста."
    add_event("chat_karen", text)
    remember_message(mode, body.message, text)
    if body.robot_voice and robot.online:
        try:
            await robot.send({"type": "say", "text": text, "face": face})
        except HTTPException:
            pass
    return {"text": text, "face": face}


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


@app.post("/api/chat/stream")
async def chat_stream(body: ChatIn, request: Request):
    """Как /api/chat, но ответ идёт по предложениям (NDJSON), как только Gemini их пишет:
    телефон и робот начинают говорить, не дожидаясь конца ответа."""
    check_auth(request)
    check_power()
    add_event("chat_user", body.message)
    mode = MODE
    remembered = remember_command(body.message, mode)
    cmd = drive_command(body.message) if robot.online and not remembered else None
    started = time.time()
    agent = agent_for(mode)

    def line(**kw):
        return json.dumps(kw, ensure_ascii=False) + "\n"

    async def gen():
        if remembered:
            add_event("chat_karen", remembered)
            if body.robot_voice and robot.online:
                try:
                    await robot.send({"type": "say", "text": remembered, "face": "подмигивает"})
                except HTTPException:
                    pass
            yield line(type="face", face="подмигивает")
            yield line(type="sentence", text=remembered)
            yield line(type="done", text=remembered, face="подмигивает")
            return
        if cmd:
            l, r, secs, answer = cmd
            try:
                if secs:
                    await robot.send({"type": "drive", "left": l, "right": r, "seconds": secs})
                else:
                    await robot.send({"type": "stop"})
            except HTTPException as e:
                answer = e.detail
            add_event("chat_karen", answer)
            if body.robot_voice:
                await robot.send({"type": "say", "text": answer, "face": "обычное"})
            yield line(type="done", text=answer, face="обычное", drove=True)
            return

        now = datetime.datetime.now(TZ).strftime("%A, %d.%m.%Y, %H:%M")
        msgs = chat_messages(now, body.message, mode, body.history)
        face, head_done, buf, spoken = "обычное", False, "", []

        async def emit(sentence):
            sentence = re.sub(r"\[[^\]]{1,20}\]\s*", "", sentence)   # метка настроения не там, где надо - не читаем вслух
            sentence = re.sub(r"[*_#`]", "", sentence).strip()
            if not sentence:
                return None
            spoken.append(sentence)
            if body.robot_voice and robot.online and HUSH_AT < started:
                try:
                    await robot.send({"type": "say", "text": sentence, "face": face})
                except HTTPException:
                    pass
            return line(type="sentence", text=sentence)

        def take_face_tag():
            nonlocal buf, face, head_done
            m = re.match(r"^\s*\[([^\]]*)\]\s*", buf)
            if m:
                tag = m.group(1).strip().lower()
                if tag in FACES:
                    face = tag
                buf = buf[m.end():]
                head_done = True
            elif not (buf.lstrip().startswith("[") and len(buf) < 40):
                head_done = True

        try:
            async for piece in karen_agent.astream(agent, msgs):
                buf += piece
                if not head_done:
                    take_face_tag()
                    if not head_done:
                        continue
                    yield line(type="face", face=face)
                ready, buf = speakable(buf, bool(spoken))
                for s in ready:
                    out = await emit(s)
                    if out:
                        yield out
            if not head_done:
                take_face_tag()
                yield line(type="face", face=face)
            for s in clause_pieces(buf):
                out = await emit(s)
                if out:
                    yield out
        except Exception as e:
            print("Ошибка агента Карен:", e)
            if not spoken:
                yield line(type="error", text="Карен не смогла связаться с мозгом. Попробуй ещё раз.")
                return
        if not spoken:
            out = await emit("Ой, мои микросхемы задумались. Повтори, пожалуйста.")
            yield out
        text = " ".join(spoken)
        add_event("chat_karen", text)
        remember_message(mode, body.message, text)
        yield line(type="done", text=text, face=face)

    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/say")
async def say(body: SayIn, request: Request):
    """Голос для телефона: клонированный голос Карен (если сервер клона доступен) или запасной edge-tts.
    Заголовок X-Karen-Voice: fx | clean — браузеру, нужен ли «компьютерный» фильтр."""
    check_auth(request)
    kind, audio = await karen_tts.speech(body.text, "ru", MODE)
    return StreamingResponse(audio, media_type="application/octet-stream",
                             headers={"X-Karen-Voice": kind, "Access-Control-Expose-Headers": "X-Karen-Voice"})


# ======================= Память Карен =======================
class ClearMemoryIn(BaseModel):
    password: str = Field(default="", max_length=200)


@app.get("/api/memory")
def memory_info(request: Request):
    """Что Карен помнит: имя хозяина, предпочтения и факты, сколько сообщений, где хранится."""
    check_auth(request)
    return memory.snapshot()


@app.post("/api/memory/clear")
def memory_clear(body: ClearMemoryIn, request: Request):
    """Кнопка «Очистить память» в пульте: пароль пульта вводят ещё раз."""
    check_auth(request)
    if PASSWORD and not secrets.compare_digest(body.password, PASSWORD):
        raise HTTPException(403, "Неверный пароль — память не очищена")
    memory.clear()
    add_event("cmd", "Память очищена")
    return memory.snapshot()

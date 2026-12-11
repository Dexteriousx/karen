"""Карен — IoT-сайт: презентация, чат, пульт и датчики настоящего робота.

Схема:  телефон/ноутбук  ->  этот сайт (Render)  <-WebSocket-  робот (Raspberry Pi, robot_agent.py)
                                   |
                                 Gemini (ответы) + голос Gemini TTS (запасной: edge-tts)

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
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

import contextlib
import karen_alerts
import karen_memory
import karen_prompts
import karen_tts

# ---------- Настройки ----------
MODEL = os.environ.get("KAREN_MODEL", "gemini-3.5-flash-lite")
CITY = os.environ.get("KAREN_CITY", "Алматы")
TZ = ZoneInfo(os.environ.get("KAREN_TZ", "Asia/Almaty"))
PASSWORD = os.environ.get("KAREN_PASSWORD", "")   # пусто = без пароля (только для локального теста!)
ROBOT_TOKEN = os.environ.get("ROBOT_TOKEN", "")
LOCAL_ROBOT = os.environ.get("KAREN_ROBOT") == "1"

client = genai.Client(
    api_key=os.environ["GEMINI_API_KEY"],
    http_options=types.HttpOptions(timeout=20000),
)

# Язык ответа = язык вопроса (так же, как голос выбирает язык в karen_tts.lang_of). Без этой подсказки
# Карен с русским промтом отвечала по-русски на английские и на часть казахских вопросов.
ANSWER_LANG = {
    "ru": "Язык ответа: русский.",
    "en": "Answer language: English. Reply only in English, names too (Plankton, not Планктон).",
    "kk": "Жауап тілі: қазақ тілі. Тек қазақша жауап бер.",
}


def user_text(now, message):
    """Сообщение для Gemini: время, вопрос и в конце — язык ответа по языку вопроса."""
    return f"[Сейчас: {now}] {message}\n[{ANSWER_LANG[karen_tts.lang_of(message, 'ru')]}]"


def make_config(mode):
    return types.GenerateContentConfig(
        system_instruction=karen_prompts.system_prompt(mode, CITY, site=True),
        max_output_tokens=500,
        thinking_config=types.ThinkingConfig(thinking_level="low"),
        tools=[types.Tool(google_search=types.GoogleSearch())],
    )


CONFIGS = {m: make_config(m) for m in karen_prompts.MODES}
memory = karen_memory.Memory()
MEMORY_MODES = {"assistant"}   # память — только у «Ассистента Карен»; «Настоящая Карен» работает как раньше


def uses_memory(mode):
    return mode in MEMORY_MODES


def config_with_memory(mode):
    """Настройки Gemini для версии Карен + то, что она помнит о хозяине (только у версий с памятью)."""
    block = memory.prompt_block() if uses_memory(mode) else ""
    if not block:
        return CONFIGS[mode]
    base = karen_prompts.system_prompt(mode, CITY, site=True)
    return CONFIGS[mode].model_copy(update={"system_instruction": base + "\n" + block})


def chat_contents(now, message, mode, history):
    """Ассистент: последние сообщения из памяти + новый вопрос. Настоящая Карен: история из браузера, как раньше.
    Подряд идущие реплики одной стороны склеиваем, разговор начинаем с реплики человека — так Gemini принимает
    историю без ошибок."""
    past = memory.recent() if uses_memory(mode) else [(t.role, t.text) for t in history[-20:]]
    turns = past + [("user", user_text(now, message))]
    contents = []
    for role, text in turns:
        if contents and contents[-1].role == role:
            contents[-1].parts.append(types.Part(text=text))
        else:
            contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
    while contents and contents[0].role != "user":
        contents.pop(0)
    return contents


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
MODE = karen_prompts.norm_mode(os.environ.get("KAREN_MODE", "assistant"))   # по умолчанию Ассистент (с памятью)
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


def check_auth(request: Request):
    if PASSWORD and not secrets.compare_digest(request.headers.get("x-karen-password", ""), PASSWORD):
        raise HTTPException(401, "Нужен пароль")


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
    """Проверка голоса Карен из Fish Audio (тот же пароль, что у пульта)."""
    return FileResponse(os.path.join(HERE, "voice.html"), headers={"Cache-Control": "no-cache"})


@app.get("/face.js")
def face_js():
    return FileResponse(os.path.join(HERE, "face.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})   # телефон всегда берёт свежую версию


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


class SayIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    face: str = Field(default="обычное", max_length=20)


class DriveIn(BaseModel):
    left: float = Field(ge=-1, le=1)
    right: float = Field(ge=-1, le=1)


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
    }


@app.post("/api/drive")
async def drive(body: DriveIn, request: Request):
    check_auth(request)
    await robot.send({"type": "drive", "left": body.left, "right": body.right})
    return {"ok": True}


@app.post("/api/stop")
async def stop(request: Request):
    check_auth(request)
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
    MODE = body.mode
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


def drive_answer(answer):
    return answer.replace(", Планктон", "") if MODE == "assistant" else answer


DRIVE_WORDS = [  # (слова, левое, правое, секунд, ответ)
    (("тоқта", "токта"), 0, 0, 0, "Тоқтадым."),
    (("stop",), 0, 0, 0, "Stopped."),
    (("go back", "move back", "backward"), -1, -1, 2.0, "Going back."),
    (("turn left", "go left"), -1, 1, 0.6, "Turning left."),
    (("turn right", "go right"), 1, -1, 0.6, "Turning right."),
    (("go forward", "move forward", "go ahead", "drive"), 1, 1, 2.0, "Going forward."),
    (("артқа",), -1, -1, 2.0, "Артқа жүремін."),
    (("солға",), -1, 1, 0.6, "Солға бұрыламын."),
    (("оңға",), 1, -1, 0.6, "Оңға бұрыламын."),
    (("алға",), 1, 1, 2.0, "Алға жүремін."),
    (("стоп", "стой", "остановись"), 0, 0, 0, "Стою."),
    (("назад",), -1, -1, 2.0, "Еду назад, Планктон."),
    (("налево", "влево"), -1, 1, 0.6, "Поворачиваю налево."),
    (("направо", "вправо"), 1, -1, 0.6, "Поворачиваю направо."),
    (("вперед", "езжай", "поехали", "едь"), 1, 1, 2.0, "Еду, Планктон."),
]


def drive_command(text: str):
    t = text.lower().replace("ё", "е")
    if len(t.split()) > 4:   # «что было неделю назад» — это вопрос, а не команда
        return None
    for words, l, r, secs, answer in DRIVE_WORDS:
        if any(re.search(r"\b" + w, t) for w in words):
            return l * 0.7, r * 0.7, secs, answer
    return None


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
        answer = drive_answer(answer)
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
    contents = chat_contents(now, body.message, mode, body.history)
    try:
        resp = await client.aio.models.generate_content(model=MODEL, contents=contents, config=config_with_memory(mode))
    except Exception as e:
        print("Ошибка Gemini:", e)
        raise HTTPException(502, "Карен не смогла связаться с мозгом. Попробуй ещё раз.")
    text = (resp.text or "").strip()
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
    config = config_with_memory(mode)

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
            answer = drive_answer(answer)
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
        contents = chat_contents(now, body.message, mode, body.history)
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
            stream = await client.aio.models.generate_content_stream(model=MODEL, contents=contents, config=config)
            async for chunk in stream:
                buf += chunk.text or ""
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
            print("Ошибка Gemini:", e)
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
    """Голос для телефона: Gemini TTS (голос и манера текущей версии Карен) или запасной edge-tts.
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


# ======================= Проверка голоса Fish Audio (/voice) =======================
class FishTestIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    voice: str = Field(default="", max_length=200)   # id голоса или ссылка fish.audio/m/<id>; пусто — текущий


class FishVoiceIn(BaseModel):
    voice: str = Field(min_length=1, max_length=200)


@app.get("/api/fish")
def fish_info(request: Request):
    check_auth(request)
    return karen_tts.fish_status()


@app.post("/api/fish/test")
async def fish_test(body: FishTestIn, request: Request):
    """Сказать фразу выбранным голосом Fish Audio (любой язык) -> mp3. X-Seconds — сколько думал Fish."""
    check_auth(request)
    if not karen_tts.FISH_KEY:
        raise HTTPException(400, "На сайте нет ключа FISH_API_KEY — добавь его в Render → Environment.")
    if body.voice.strip() and not karen_tts.fish_voice_id(body.voice):
        raise HTTPException(400, "Это не похоже на id голоса Fish Audio (32 символа из адреса fish.audio/m/...).")
    voice = karen_tts.fish_voice_id(body.voice) or karen_tts.fish_voice
    started = time.time()
    try:
        audio = await karen_tts.fish_mp3(body.text, karen_tts.lang_of(body.text, "ru"), voice)
    except Exception as e:
        raise HTTPException(502, str(e))
    return Response(audio, media_type="audio/mpeg", headers={
        "X-Seconds": f"{time.time() - started:.1f}", "Access-Control-Expose-Headers": "X-Seconds"})


@app.post("/api/fish/voice")
async def fish_set_voice(body: FishVoiceIn, request: Request):
    """Голос Fish для «Настоящей Карен» на сайте — до перезапуска сайта (навсегда — KAREN_FISH_VOICE в Render)."""
    check_auth(request)
    voice = karen_tts.fish_voice_id(body.voice)
    if not voice:
        raise HTTPException(400, "Это не похоже на id голоса Fish Audio (32 символа из адреса fish.audio/m/...).")
    karen_tts.fish_voice = voice
    add_event("system", "Голос Карен (Fish Audio): " + karen_tts.FISH_VOICES.get(voice, voice))
    return karen_tts.fish_status()

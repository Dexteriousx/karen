"""Память Карен: имя хозяина, предпочтения, факты и история разговоров.

Хранится во внешнем Postgres (переменная DATABASE_URL), чтобы не пропадала при перезапуске Render.
Карен читает память из оперативной копии (быстро, без запроса к базе на каждый ответ), а записи
уходят в базу в фоне, по очереди. Если базы нет или она недоступна — Карен работает как раньше:
память живёт в оперативной копии до перезапуска, а записи ждут в очереди и уйдут в базу, когда она вернётся.

Используют: app.py (чат на сайте).
"""
import os, re, time, uuid, queue, threading

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
RECENT = 10          # сколько последних сообщений идёт в запрос к Gemini
KEEP_RAM = 50        # сколько последних сообщений держим в оперативной копии
KEEP_DB = 5000       # сколько сообщений хранить в базе (старые удаляются)
MAX_FACTS = 40       # сколько фактов идёт в запрос (самые новые)
MAX_PENDING = 2000   # очередь записей, пока база недоступна

SCHEMA = """
CREATE TABLE IF NOT EXISTS karen_profile (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS karen_facts (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,          -- pref | fact
    text       TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS karen_messages (
    id         TEXT PRIMARY KEY,
    role       TEXT NOT NULL,          -- user | model
    text       TEXT NOT NULL,
    source     TEXT NOT NULL,          -- site | robot
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS karen_messages_created ON karen_messages (created_at);
"""


def log(*a):
    print("[память]", *a, flush=True)


class Memory:
    def __init__(self, url=DATABASE_URL):
        self.url = url
        self.lock = threading.Lock()
        self.owner = ""
        self.facts = []      # [{"id", "kind", "text", "t"}]
        self.messages = []   # [{"id", "role", "text", "source", "t"}]
        self.db_ok = False
        self.loaded = False  # данные из базы уже подтянуты
        self.cleared = False # очистили, пока база ещё не загрузилась: старое из базы не возвращаем
        self.error = ""
        self.ops = queue.Queue(MAX_PENDING)
        self._inserts = 0
        if url:
            threading.Thread(target=self._worker, daemon=True, name="karen-memory").start()
        else:
            log("DATABASE_URL не задан — память до перезапуска сайта")

    # ---------- чтение ----------
    @property
    def storage(self):
        return "postgres" if self.url else "ram"

    def snapshot(self):
        with self.lock:
            return {
                "storage": self.storage,
                "db_ok": self.db_ok,
                "loaded": self.loaded or not self.url,
                "error": self.error,
                "pending": self.ops.qsize(),
                "owner": self.owner,
                "facts": [{"kind": f["kind"], "text": f["text"], "t": f["t"]} for f in self.facts],
                "messages": len(self.messages),
            }

    def recent(self, n=RECENT):
        with self.lock:
            return [(m["role"], m["text"]) for m in self.messages[-n:]]

    def prompt_block(self):
        """Текст для system_instruction: что Карен знает о хозяине. Пусто — ничего не знает."""
        with self.lock:
            owner, facts = self.owner, self.facts[-MAX_FACTS:]
        if not owner and not facts:
            return ""
        lines = ["", "Твоя память (это тебе рассказали раньше; «я» в фактах — это хозяин). "
                     "Используй, когда это к месту, но не перечисляй без просьбы."]
        if owner:
            lines.append(f"Хозяина зовут {owner}. Обращайся к нему по имени.")
        prefs = [f["text"] for f in facts if f["kind"] == "pref"]
        other = [f["text"] for f in facts if f["kind"] != "pref"]
        if prefs:
            lines.append("Предпочтения хозяина:\n" + "\n".join("- " + t for t in prefs))
        if other:
            lines.append("Факты:\n" + "\n".join("- " + t for t in other))
        return "\n".join(lines)

    # ---------- запись ----------
    def _put(self, op):
        if not self.url:
            return
        try:
            self.ops.put_nowait(op)
        except queue.Full:
            log("очередь записей переполнена, запись пропущена")

    def set_owner(self, name):
        with self.lock:
            self.owner = name
        self._put(("owner", name))

    def add_fact(self, kind, text):
        item = {"id": uuid.uuid4().hex, "kind": kind, "text": text, "t": time.time()}
        with self.lock:
            if any(f["text"].lower() == text.lower() for f in self.facts):
                return
            self.facts.append(item)
        self._put(("fact", item))

    def add_message(self, role, text, source="site"):
        text = (text or "").strip()
        if not text:
            return
        item = {"id": uuid.uuid4().hex, "role": role, "text": text[:4000], "source": source, "t": time.time()}
        with self.lock:
            self.messages.append(item)
            del self.messages[:-KEEP_RAM]
        self._put(("msg", item))

    def clear(self):
        with self.lock:
            self.owner, self.facts, self.messages = "", [], []
            if not self.loaded:
                self.cleared = True
        # записи, которые ещё не дошли до базы, больше не нужны
        while True:
            try:
                self.ops.get_nowait()
            except queue.Empty:
                break
        self._put(("clear", None))

    # ---------- фоновая работа с базой ----------
    def _connect(self):
        import psycopg   # только сайту; если пакета нет — память работает без базы
        conn = psycopg.connect(self.url, connect_timeout=8, autocommit=True)
        conn.execute(SCHEMA)
        return conn

    def _load(self, conn):
        owner = conn.execute("SELECT value FROM karen_profile WHERE key = 'owner'").fetchone()
        facts = conn.execute("SELECT id, kind, text, created_at FROM karen_facts ORDER BY created_at").fetchall()
        msgs = conn.execute("SELECT id, role, text, source, created_at FROM karen_messages "
                            "ORDER BY created_at DESC LIMIT %s", (KEEP_RAM,)).fetchall()
        with self.lock:
            if not self.cleared:
                ram_facts = {f["id"] for f in self.facts}
                ram_msgs = {m["id"] for m in self.messages}
                db_facts = [{"id": i, "kind": k, "text": t, "t": c} for i, k, t, c in facts if i not in ram_facts]
                db_msgs = [{"id": i, "role": r, "text": t, "source": s, "t": c}
                           for i, r, t, s, c in reversed(msgs) if i not in ram_msgs]
                self.facts = sorted(db_facts + self.facts, key=lambda f: f["t"])
                self.messages = sorted(db_msgs + self.messages, key=lambda m: m["t"])[-KEEP_RAM:]
                if owner and not self.owner:
                    self.owner = owner[0]
            self.loaded = True
        log(f"загружено из базы: фактов {len(facts)}, сообщений {len(msgs)}")

    def _apply(self, conn, op):
        kind, data = op
        if kind == "owner":
            conn.execute("INSERT INTO karen_profile (key, value) VALUES ('owner', %s) "
                         "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", (data,))
        elif kind == "fact":
            conn.execute("INSERT INTO karen_facts (id, kind, text, created_at) VALUES (%s, %s, %s, %s) "
                         "ON CONFLICT (id) DO NOTHING", (data["id"], data["kind"], data["text"], data["t"]))
        elif kind == "msg":
            conn.execute("INSERT INTO karen_messages (id, role, text, source, created_at) VALUES (%s, %s, %s, %s, %s) "
                         "ON CONFLICT (id) DO NOTHING",
                         (data["id"], data["role"], data["text"], data["source"], data["t"]))
            self._inserts += 1
            if self._inserts % 200 == 0:
                conn.execute("DELETE FROM karen_messages WHERE created_at < (SELECT created_at FROM karen_messages "
                             "ORDER BY created_at DESC OFFSET %s LIMIT 1)", (KEEP_DB,))
        elif kind == "clear":
            with conn.transaction():
                conn.execute("DELETE FROM karen_profile")
                conn.execute("DELETE FROM karen_facts")
                conn.execute("DELETE FROM karen_messages")
            log("память очищена в базе")

    def _worker(self):
        conn, delay, op = None, 5, None
        while True:
            try:
                if conn is None or conn.closed:
                    conn = self._connect()
                    if not self.db_ok:
                        log("база подключена")
                    self.db_ok, self.error, delay = True, "", 5
                    if not self.loaded:
                        self._load(conn)
                if op is None:
                    op = self.ops.get()
                self._apply(conn, op)
                op = None
            except Exception as e:
                # пароль из адреса базы в лог не попадает: пишем только вид ошибки
                msg = f"{type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}"
                if self.db_ok or msg != self.error:
                    log("база недоступна, Карен работает без неё:", msg)
                self.db_ok, self.error = False, msg
                try:
                    if conn is not None:
                        conn.close()
                except Exception:
                    pass
                conn = None
                time.sleep(delay)
                delay = min(delay * 2, 60)


# ---------- команда «запомни, что…» ----------
REMEMBER = re.compile(
    r"^\s*(?:карен|karen|kæren)?[\s,!]*"
    r"(?:запомни|запиши в память|remember|есіңе сақта|есте сақта|есіңде сақта|есіңе ал)"
    r"(?:[\s,:—–-]+(?:пожалуйста|please|that|что|өтінемін)\b)*[\s,:—–-]*(?P<fact>.+?)\s*[.!]*\s*$",
    re.I | re.S)
NAME = re.compile(
    r"^(?:меня зовут|мо[её] имя|my name is|i am called|call me|менің атым|атым|мені)\s+"
    r"(?P<name>[^\s,.!?]+(?:\s+[^\s,.!?]+)?)", re.I)
PREF_WORDS = re.compile(
    r"\b(?:люблю|нравит|предпочитаю|обожаю|ненавижу|не переношу|терпеть не могу|любим|"
    r"like|love|prefer|hate|favou?rite|enjoy|ұнайды|ұнамайды|жақсы көремін|жек көремін)", re.I)


def parse_remember(message):
    """«Запомни, что я люблю кофе» -> ("pref", "я люблю кофе"); «запомни, меня зовут Мирас» -> ("name", "Мирас").
    Не команда -> None."""
    m = REMEMBER.match(message or "")
    if not m:
        return None
    fact = m.group("fact").strip(" ,:—–-")
    if not fact:
        return None
    n = NAME.match(fact)
    if n:
        name = " ".join(w[:1].upper() + w[1:] for w in n.group("name").split())
        return "name", name
    return ("pref" if PREF_WORDS.search(fact) else "fact"), fact[:500]


def remember_answer(kind, value, lang, mode, owner=""):
    """Ответ Карен на «запомни» — без запроса к Gemini, сразу."""
    real = mode == "real"
    who = owner or {"ru": "Планктон", "en": "Plankton", "kk": "Планктон"}[lang]
    if kind == "name":
        return {
            "ru": f"Запомнила, тебя зовут {value}." + (" Постараюсь не путать с Планктоном." if real else ""),
            "en": f"Got it, your name is {value}." + (" I'll try not to confuse you with Plankton." if real else ""),
            "kk": f"Есімде, сенің атың {value}.",
        }[lang]
    if real:
        return {
            "ru": f"Запомнила, {who}. В отличие от тебя, я ничего не забываю.",
            "en": f"Saved, {who}. Unlike you, I never forget anything.",
            "kk": f"Есімде сақтадым, {who}. Мен сен сияқты ұмытшақ емеспін.",
        }[lang]
    return {"ru": "Запомнила.", "en": "Got it, I'll remember that.", "kk": "Есімде сақтадым."}[lang]

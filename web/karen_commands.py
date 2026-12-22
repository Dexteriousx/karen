"""Голосовые и текстовые команды Карен: езда и крестики-нолики (казахский, русский, английский).

Используют: Karen2.py (голос), app.py (чат и голос на сайте), robot_hw.py.
  drive_command("чуть-чуть вперёд") -> (левое, правое, секунд, ответ)    — секунд 0 = стоп
  game_command("сыграем в крестики-нолики") -> ("new", None) / ("move", клетка 0..8) / ("stop", None)
"""
import re

SPEED = 0.7          # обычная скорость колёс (0..1)
GO, TURN = 2.0, 0.6  # секунд: «вперёд» / «налево»
BIT = 0.6            # «чуть-чуть»: доля обычного времени
SPIN = 3.0           # «покружись»: секунд на месте

LITTLE = ("чуть", "немного", "немножко", "слегка", "капельку", "сәл", "азғана", "кішкене",
          "a little", "a bit", "little bit", "slightly")

# (слова, левое, правое, секунд, ответ по-русски, по-казахски, по-английски); первое совпадение побеждает
DRIVE_WORDS = [
    (("тоқта", "токта", "stop", "стоп", "стой", "остановись", "замри", "halt"), 0, 0, 0,
     "Стою.", "Тоқтадым.", "Stopped."),
    (("покружись", "кружись", "крутись", "покрутись", "вертись", "повертись", "кругом", "вокруг себя",
      "айнал", "spin", "turn around"), 1, -1, SPIN,
     "Кружусь. Довольны? Голова у меня не кружится, в отличие от вашей.", "Айналып жатырмын.", "Spinning. Happy now?"),
    (("назад", "сдай", "артқа", "go back", "move back", "backward", "back up", "reverse"), -1, -1, GO,
     "Еду назад.", "Артқа жүремін.", "Going back."),
    (("налево", "влево", "солға", "turn left", "go left", "left"), -1, 1, TURN,
     "Поворачиваю налево.", "Солға бұрыламын.", "Turning left."),
    (("направо", "вправо", "оңға", "turn right", "go right", "right"), 1, -1, TURN,
     "Поворачиваю направо.", "Оңға бұрыламын.", "Turning right."),
    (("вперед", "вперёд", "прямо", "езжай", "поехали", "едь", "проедь", "подъедь", "алға",
      "go forward", "move forward", "go ahead", "forward", "drive"), 1, 1, GO,
     "Еду вперёд.", "Алға жүремін.", "Going forward."),
]


QUESTION = re.compile(r"^(что|чего|как|когда|где|куда|почему|зачем|сколько|кто|какой|какая|какие|расскажи|скажи|"
                      r"what|when|how|why|where|who|tell|не|қашан|қалай|неге|қайда|кім|не үшін)(?!\w)")


def _norm(text):
    return re.sub(r"\s+", " ", text.lower().replace("ё", "е")).strip(" .!?,")


def _lang(t):
    if re.search(r"[әғқңөұүһі]", t):
        return 2
    return 3 if re.search(r"[a-z]", t) and not re.search(r"[а-я]", t) else 1


def drive_command(text: str):
    """Короткая фраза про езду -> (левое, правое, секунд, ответ) или None."""
    t = _norm(text)
    if not t or len(t.split()) > 5 or QUESTION.search(t):   # «что было неделю назад» — это вопрос, а не команда
        return None
    for words, l, r, secs, *answers in DRIVE_WORDS:
        if any(re.search(r"(?<!\w)" + re.escape(w.replace("ё", "е")), t) for w in words):
            answer = answers[_lang(t) - 1]
            if secs and any(w in t for w in LITTLE):
                secs = round(secs * BIT, 1)
                answer = {"Еду вперёд.": "Чуть-чуть вперёд.", "Еду назад.": "Чуть-чуть назад."}.get(answer, answer)
            return l * SPEED, r * SPEED, secs, answer
    return None


# ---------- Крестики-нолики ----------
GAME_START = ("крестики", "нолики", "крестик", "сыграем", "сыграть", "поиграем", "поиграть", "давай играть",
              "новая игра", "ещё раз сыграем", "tic tac toe", "tic-tac-toe", "let's play", "play a game",
              "new game", "ойнайық", "ойна")
GAME_STOP = ("хватит играть", "конец игры", "закончим игру", "не хочу играть", "stop the game", "stop playing", "ойын бітті")
# «Убери крестики-нолики с экрана»: слово «убрать» + что убрать (или игра сейчас идёт). Проверяется раньше
# GAME_START — иначе «крестики» начали бы новую игру. «Убери звук» сюда не попадает и уходит к Gemini.
GAME_HIDE = ("убери", "убрать", "уберите", "убирай", "закрой", "закрыть", "скрой", "спрячь", "выключи",
             "remove", "close", "hide", "алып таста", "жап")
GAME_OBJ = ("крестик", "нолик", "игр", "доск", "экран", "game", "board", "screen", "ойын", "экраннан")
# клетки 0..8 слева направо, сверху вниз
ROWS = {"верх": 0, "сверх": 0, "top": 0, "upper": 0, "жоғар": 0,
        "сред": 1, "серед": 1, "центр": 1, "middle": 1, "center": 1, "ортаңғы": 1, "орта": 1,
        "низ": 2, "ниж": 2, "снизу": 2, "bottom": 2, "lower": 2, "төмен": 2, "асты": 2}
COLS = {"лев": 0, "слева": 0, "left": 0, "сол": 0,
        "сред": 1, "серед": 1, "центр": 1, "middle": 1, "center": 1, "орта": 1,
        "прав": 2, "справа": 2, "right": 2, "оң": 2}
NUMS = {"один": 0, "одну": 0, "первую": 0, "первая": 0, "два": 1, "вторую": 1, "три": 2, "третью": 2,
        "четыре": 3, "пять": 4, "шесть": 5, "семь": 6, "восемь": 7, "девять": 8,
        "one": 0, "two": 1, "three": 2, "four": 3, "five": 4, "six": 5, "seven": 6, "eight": 7, "nine": 8,
        "бір": 0, "екі": 1, "үш": 2, "төрт": 3, "бес": 4, "алты": 5, "жеті": 6, "сегіз": 7, "тоғыз": 8}


def _cell(t):
    m = re.search(r"(?<!\d)([1-9])(?!\d)", t)
    if m:
        return int(m.group(1)) - 1
    words = t.split()
    for w in words:
        if w in NUMS and ("клетк" in t or "номер" in t or "cell" in t or "square" in t or "ұяш" in t or len(words) <= 3):
            return NUMS[w]
    if re.search(r"(?<!\w)(в центр|центр|середин|посередин|center|centre|middle|ортасы|ортаға)", t) and not re.search(
            r"верх|низ|лев|прав|top|bottom|left|right|жоғар|төмен|сол|оң", t):
        return 4
    row = col = None
    for w in words:
        for k, v in ROWS.items():
            if row is None and w.startswith(k) and k not in ("сред", "серед", "центр", "middle", "center", "орта"):
                row = v
        for k, v in COLS.items():
            if col is None and w.startswith(k) and k not in ("сред", "серед", "центр", "middle", "center", "орта"):
                col = v
    if row is None and col is None:
        return None
    return (1 if row is None else row) * 3 + (1 if col is None else col)


# Слова, которые не мешают ходу: «я ставлю по середине крестик», «давай хожу в левый верхний».
MOVE_FILLER = set("""
я ты ставлю ставь поставь поставлю ставим хожу хода ход мой давай ну вот сюда туда тогда крест крестик крестиком
нолик ноликом x икс клетка клетку в во на по пожалуйста карен
мен қоямын қой жүремін менің кезегім
i put go my move place cross in on the please
""".split())


def _move_len(t):
    return len([w for w in t.split() if w not in MOVE_FILLER])


def game_command(text: str, playing: bool = False):
    """Фраза про игру -> ("new"|"move"|"stop", клетка или None) или None.
    playing=True — игра идёт, тогда «левый верхний», «пять», «в центр» считаются ходом."""
    t = _norm(text)
    if not t:
        return None
    if any(w in t for w in GAME_STOP):
        return ("stop", None)
    if any(w in t for w in GAME_HIDE) and (playing or any(w in t for w in GAME_OBJ)) and len(t.split()) <= 7:
        return ("stop", None)
    if any(w in t for w in GAME_START) and not (playing and _cell(t) is not None and _move_len(t) <= 4):
        return ("new", None)
    if playing and _move_len(t) <= 4 and not QUESTION.search(t) and not re.search(r"(?<!\w)(про|about|туралы)(?!\w)", t):
        cell = _cell(t)
        if cell is not None:
            return ("move", cell)
    return None

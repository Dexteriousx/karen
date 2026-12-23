"""Крестики-нолики с Карен: одна игра на сайт, экран робота и голос.

Человек — X, Карен — O. Карен играет без ошибок (минимакс); первый ход у неё случайный (центр или угол),
чтобы игры не повторялись. Каждое событие игры даёт короткую реплику: она видна на сайте и на экране, вслух не говорится.
Используют: app.py (хранит игру, рассылает её роботу и сайту).
"""
import random, time

LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
CELL_NAMES = ["левый верхний угол", "верх по центру", "правый верхний угол", "левый край", "центр",
              "правый край", "левый нижний угол", "низ по центру", "правый нижний угол"]

SAY = {
    "start_player": ["Ладно. Ходи первым, всё равно проиграешь.", "Крестики твои. Ход за тобой, если сообразишь, куда.",
                     "Начинай. Я уже просчитала все твои ошибки."],
    "start_karen": ["Я хожу первой. Смотри и учись.", "Первый ход мой. Можешь сразу сдаваться."],
    "karen_move": ["Мой ход: {cell}.", "{cell}. Твоя очередь.", "Ставлю в {cell}. Думай быстрее.",
                   "{cell}. Это было очевидно."],
    "busy": ["Эта клетка занята. Глаза протри.", "Туда нельзя, там уже стоит знак."],
    "not_your_turn": ["Не торопись, сейчас мой ход."],
    "karen_wins": ["Я победила. Кто бы сомневался.", "Победа. Суперкомпьютер против тебя — это даже не спорт.",
                   "Три в ряд. Планктон и тот играл дольше."],
    "player_wins": ["Ты выиграл. Видимо, у меня сбой. Не привыкай.", "Невероятно. Сохраню этот позор в логах."],
    "draw": ["Ничья. Для тебя это лучший результат.", "Ничья. Ты хотя бы не проиграл. Пока."],
    "over": ["Игра закончена. Скажи «новая игра», если хочешь проиграть ещё раз."],
    "stop": ["Сдался? Разумно.", "Игра окончена. Ты всё равно проигрывал."],
}


def say(kind, **kw):
    s = random.choice(SAY[kind]).format(**kw)
    return s[:1].upper() + s[1:]


def winner(b):
    for a, c, d in LINES:
        if b[a] and b[a] == b[c] == b[d]:
            return b[a], [a, c, d]
    return (None, None) if "" in b else ("draw", None)


def _minimax(b, me, turn):
    w, _ = winner(b)
    if w == me:
        return 1
    if w == "draw":
        return 0
    if w:
        return -1
    scores = []
    for i in range(9):
        if not b[i]:
            b[i] = turn
            scores.append(_minimax(b, me, "X" if turn == "O" else "O"))
            b[i] = ""
    return max(scores) if turn == me else min(scores)


def best_move(b, me="O"):
    free = [i for i in range(9) if not b[i]]
    if len(free) == 9:   # первый ход: центр или угол — так интереснее, чем всегда одно и то же
        return random.choice([4, 0, 2, 6, 8])
    best, moves = -2, []
    for i in free:
        b[i] = me
        s = _minimax(b, me, "X" if me == "O" else "O")
        b[i] = ""
        if s > best:
            best, moves = s, [i]
        elif s == best:
            moves.append(i)
    return random.choice(moves)


class Game:
    def __init__(self):
        self.board = [""] * 9
        self.active = False
        self.turn = "X"
        self.result = None        # None (идёт), "X", "O", "draw", "stop"
        self.line = None
        self.version = 0
        self.updated = 0.0
        self.message = ""
        self.hidden = True        # доска не на экране (до новой игры)

    def state(self):
        return {"board": self.board, "active": self.active, "turn": self.turn, "result": self.result,
                "line": self.line, "version": self.version, "updated": self.updated, "message": self.message,
                "hidden": self.hidden}

    def _touch(self, message):
        self.version += 1
        self.updated = time.time()
        self.message = message
        return message

    def _finish(self):
        w, line = winner(self.board)
        if not w:
            return None
        self.active, self.result, self.line = False, w, line
        return say("karen_wins" if w == "O" else "player_wins" if w == "X" else "draw")

    def _karen_turn(self):
        i = best_move(self.board)
        self.board[i] = "O"
        self.turn = "X"
        return self._finish() or say("karen_move", cell=CELL_NAMES[i])

    def new(self, karen_first=False):
        version = self.version
        self.board, self.active, self.result, self.line, self.hidden = [""] * 9, True, None, None, False
        self.version = version
        if karen_first:
            msg = say("start_karen") + " " + self._karen_turn()
        else:
            self.turn = "X"
            msg = say("start_player")
        return self._touch(msg)

    def move(self, cell):
        """Ход человека (клетка 0..8). Возвращает (принят ли ход, реплика Карен)."""
        if not self.active:
            return False, self._touch(say("over"))
        if self.turn != "X":
            return False, say("not_your_turn")
        if not 0 <= cell <= 8 or self.board[cell]:
            return False, say("busy")
        self.board[cell] = "X"
        self.turn = "O"
        msg = self._finish() or self._karen_turn()
        return True, self._touch(msg)

    def stop(self):
        """Конец игры и доска долой с экрана (сразу, не через 10 с)."""
        self.hidden = True
        if not self.active:
            return self._touch("")
        self.active, self.result = False, "stop"
        return self._touch(say("stop"))

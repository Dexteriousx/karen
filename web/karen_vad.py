"""Детектор речи для голосовой Карен (Silero VAD, лицензия MIT; модель — silero_vad.onnx рядом,
взята из faster-whisper). Отличает голос от шума: вентилятор, шипение микрофона, стук.

Раньше Карен решала «человек говорит» только по громкости. На шумном микрофоне шум почти такой же громкий, как речь:
Карен записывала шум, а Gemini «слышал» в нём фразы, которых никто не говорил. А тихий конец фразы казался
паузой — и Карен не дослушивала. Теперь начало и конец фразы определяет детектор речи.

Нужен пакет: pip install onnxruntime. Без него (или с KAREN_VAD=0) Karen2.py слушает по-старому, по громкости.

Переменные:
  KAREN_PAUSE         сколько секунд тишины = конец фразы (по умолчанию 0.8)
  KAREN_VAD_START     вероятность речи для начала фразы (0.5)
  KAREN_MIN_SPEECH    сколько секунд речи должно быть во фразе, иначе это шум (0.3)
"""
import array, audioop, collections, os, time

import numpy as np
import onnxruntime

MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "silero_vad.onnx")
RATE = 16000
FRAME = 512          # 32 мс при 16 кГц — размер кадра модели
CONTEXT = 64
PAUSE = float(os.environ.get("KAREN_PAUSE", "0.8"))
START_P = float(os.environ.get("KAREN_VAD_START", "0.5"))
END_P = START_P - 0.15
MIN_SPEECH = float(os.environ.get("KAREN_MIN_SPEECH", "0.3"))
PRE_ROLL = 0.4       # столько звука до начала речи тоже берём (чтобы не съесть первый слог)


class Vad:
    def __init__(self, path=MODEL_PATH):
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        opts.log_severity_level = 4
        self.session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"], sess_options=opts)
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), dtype="float32")
        self.c = np.zeros((1, 1, 128), dtype="float32")
        self.ctx = np.zeros(CONTEXT, dtype="float32")

    def prob(self, frame):
        """frame: 512 отсчётов float32 (16 кГц) -> вероятность речи 0..1."""
        x = np.concatenate([self.ctx, frame])[None, :]
        out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.ctx = frame[-CONTEXT:]
        return float(np.ravel(out)[0])


class NoSpeech(Exception):
    """Звук был, но речи в нём почти нет (шум)."""


def listen(vad, stream, rate, width, timeout=10, phrase_limit=15, chunk=1024, stop=None):
    """Слушает поток микрофона (stream.read(chunk) -> байты, моно) и возвращает байты одной фразы
    в исходной частоте rate. TimeoutError — никто не заговорил за timeout секунд (или stop() вернул True,
    пока речь не началась); NoSpeech — был только шум."""
    vad.reset()
    state = None                       # для audioop.ratecv
    buf16 = np.zeros(0, dtype="float32")
    pre = collections.deque(maxlen=max(1, int(PRE_ROLL * rate / chunk)))
    recent = collections.deque(maxlen=5)   # последние кадры: речь/не речь (для начала фразы)
    out, started, t0 = [], False, time.time()
    out_len = voice_len = 0            # байт записано / байт до последнего кадра с речью
    speech_s = silence_s = 0.0
    frame_s = FRAME / RATE
    while True:
        data = stream.read(chunk)
        if not data:
            continue
        pcm16, state = audioop.ratecv(data, width, 1, rate, RATE, state)
        if width != 2:
            pcm16 = audioop.lin2lin(pcm16, width, 2)
        a = array.array("h")
        a.frombytes(pcm16)
        buf16 = np.concatenate([buf16, np.asarray(a, dtype="float32") / 32768])
        if started:
            out.append(data)
            out_len += len(data)
        else:
            pre.append(data)
        while len(buf16) >= FRAME:
            p = vad.prob(buf16[:FRAME])
            buf16 = buf16[FRAME:]
            if not started:
                recent.append(p > START_P)
                if sum(recent) >= 3:        # ~0.1 с уверенной речи — человек заговорил
                    started, out = True, list(pre)
                    out_len = voice_len = sum(map(len, out))
                    speech_s = 3 * frame_s
                    t_start = time.time()
                continue
            if p > END_P:
                silence_s = 0.0
                voice_len = out_len
                if p > START_P:
                    speech_s += frame_s
            else:
                silence_s += frame_s
        if not started and (time.time() - t0 > timeout or (stop is not None and stop())):
            raise TimeoutError()
        if started and (silence_s >= PAUSE or time.time() - t_start > phrase_limit):
            if speech_s < MIN_SPEECH:
                raise NoSpeech()
            # тишину в конце обрезаем (оставляем 0.25 с): склеенные части реплики Gemini иначе
            # распознаёт только до первой длинной паузы
            keep = voice_len + int(0.25 * rate) * width
            return b"".join(out)[:keep - keep % width]

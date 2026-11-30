"""«Необычный ход» (проверка 1978, m2_events) и «⚡ быстрое движение» (1983) — по минутам, без будущего.

Ход линии: первая минута, где хоть по одному сроку w: знак·(ln c(t) − ln c(t − w)) ≤ −K·обычный(w) И ≤ ln(1 − пол);
сработавший срок — самый короткий; цена начала — максимум (взлёт — минимум) закрытия за [t − w, t], у равных ранняя.
Следующий ход той же линии и стороны — только после возврата к цене начала (включительно) или через 1441 мин.
«Обычный ход» срока — медиана |ln c(t) − ln c(t − w)| по всем минутам 90 полных суток UTC до текущих (постоянен внутри суток);
меньше 30 суток — «не знаю», хода нет.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import numbers as N
from .series import Series


def usual(s: Series, day: int, w: int) -> float | None:
    """Обычный ход срока w для суток day (номер суток UTC = минута // 1440)."""
    if s.start is None or day - s.start // 1440 < N.USUAL_MIN_DAYS:
        return None
    a = max(s.start, (day - N.USUAL_DAYS) * 1440)
    b = day * 1440
    r = []
    get = s.get
    prev = None
    for t in range(a, b):
        c, p = get(t), get(t - w)
        if c > 0 and p > 0:
            r.append(abs(math.log(c) - math.log(p)))
    if len(r) <= N.USUAL_MIN_DAYS * 1440:
        return None
    r.sort()
    n = len(r)
    return r[n // 2] if n % 2 else (r[n // 2 - 1] + r[n // 2]) / 2


@dataclass
class Case:
    line: str
    side: int          # +1 падение, −1 взлёт
    t: int             # минута хода
    w: int             # сработавший срок
    ref: float         # цена начала
    price: float       # цена в минуту хода
    strength: float    # во сколько раз больше обычного

    @property
    def move(self) -> float:
        return self.price / self.ref - 1


@dataclass
class LineWatch:
    line: str
    active: dict = field(default_factory=dict)         # сторона → Case

    def step(self, s: Series, t: int, sig: dict) -> tuple[list[Case], list[Case]]:
        """(новые ходы, закрытые случаи) на минуте t. sig — {срок: обычный ход} суток t."""
        new, closed = [], []
        c = s.get(t)
        if not c > 0:
            return new, closed
        for side in (1, -1):
            case = self.active.get(side)
            if case is not None:
                back = c >= case.ref if side > 0 else c <= case.ref
                if back or t >= case.t + 1441:
                    closed.append(self.active.pop(side))
                else:
                    continue
            lc = math.log(c)
            for w in N.WINDOWS:
                sw = sig.get(w)
                b = s.get(t - w)
                if sw is None or sw <= 0 or not b > 0:          # нулевой «обычный ход» бывает только на искусственном ряду
                    continue
                d = side * (lc - math.log(b))
                if d <= -N.K_USUAL * sw and d <= math.log(1 - N.FLOOR[self.line][side]):
                    seg = [(s.get(x), x) for x in range(t - w, t + 1)]
                    seg = [(v, x) for v, x in seg if v > 0]
                    ref = (max(seg, key=lambda z: (z[0], -z[1])) if side > 0 else min(seg, key=lambda z: (z[0], z[1])))[0]
                    case = Case(self.line, side, t, w, ref, c, -d / sw)
                    self.active[side] = case
                    new.append(case)
                    break
        return new, closed


@dataclass
class Jerk:
    rule: dict
    t: int
    start: float       # цена начала рывка c(t − w)
    price: float

    @property
    def move(self) -> float:
        return self.price / self.start - 1


@dataclass
class SpeedWatch:
    last: dict = field(default_factory=dict)            # номер правила → минута последнего рывка

    def step(self, line: str, s: Series, t: int) -> list[Jerk]:
        out = []
        c = s.get(t)
        if not c > 0:
            return out
        for i, r in enumerate(N.SPEED):
            if r["line"] != line:
                continue
            b = s.get(t - r["w"])
            if not b > 0:
                continue
            d = math.log(c) - math.log(b)
            if -r["side"] * d >= r["x"] and t >= self.last.get(i, -10**12) + N.SPEED_COOLDOWN:
                self.last[i] = t
                out.append(Jerk(r, t, b, c))
        return out

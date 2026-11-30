"""Минутный ряд одной линии: компактный массив чисел (а не список) — 92 суток ≈ 1 МБ. NaN — минуты нет."""
from __future__ import annotations

import json
import math
from array import array

NAN = float("nan")


class Series:
    def __init__(self, keep_min: int = 92 * 1440):
        self.start: int | None = None          # минута первого числа (мс // 60 000)
        self.v = array("d")
        self.keep = keep_min

    def put(self, minute: int, value: float) -> None:
        if self.start is None:
            self.start = minute
        i = minute - self.start
        if i < 0:
            return
        if i >= len(self.v):
            self.v.extend([NAN] * (i - len(self.v)))
            self.v.append(value)
        else:
            self.v[i] = value
        extra = len(self.v) - self.keep
        if extra > 1440:                          # обрезаем сутками, не каждую минуту
            del self.v[:extra]
            self.start += extra

    def get(self, minute: int) -> float:
        if self.start is None:
            return NAN
        i = minute - self.start
        return self.v[i] if 0 <= i < len(self.v) else NAN

    @property
    def last(self) -> int | None:
        """Последняя минута с числом (не NaN) или None."""
        if self.start is None:
            return None
        for i in range(len(self.v) - 1, -1, -1):
            if not math.isnan(self.v[i]):
                return self.start + i
        return None

    def span_days(self) -> float:
        return 0.0 if self.start is None else len(self.v) / 1440

    def dump(self) -> dict:
        return {"start": self.start, "v": self.v.tobytes().hex()}

    @classmethod
    def load(cls, d: dict, keep_min: int = 92 * 1440) -> "Series":
        s = cls(keep_min)
        s.start = d.get("start")
        if d.get("v"):
            s.v.frombytes(bytes.fromhex(d["v"]))
        return s


def save_file(path, series: dict[str, "Series"]) -> None:
    import os
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: s.dump() for k, s in series.items()}))
    os.replace(tmp, path)


def load_file(path) -> dict[str, "Series"]:
    try:
        d = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    return {k: Series.load(v) for k, v in d.items()}

"""Слова тревоги: строка «🎯 Итог», подсказки лонгам / шортам, доли «из 10». Только «по истории чаще…» — приказов нет."""
from __future__ import annotations

import math

from . import numbers as N


def tens(p: float) -> int:
    return int(round(10 * p))


def itog(years: dict, what_not: str, what_yes: str) -> str:
    """years: {год: (сбылось «не вернулось», всего)} — годы разработки и живые годы.
    what_not / what_yes — продолжение фразы («НЕ возвращается к 96 400 за сутки» / «возвращается к 96 400 за сутки»)."""
    total = sum(n for _, n in years.values())
    if total < N.SHOW_MIN_CASES:
        return f"🎯 Итог: случаев мало ({total}) — прогноз не даю"
    good = [(k / n) for k, n in years.values() if n >= N.SHOW_MIN_CASES]
    if not good:                                     # ни одного года с 20 случаями — общая доля одним числом
        good = [sum(k for k, _ in years.values()) / total]
    mean = sum(good) / len(good)
    if 0.45 <= mean <= 0.55:
        return "🎯 Итог: шансы примерно равные — вернётся или нет, 50 на 50"
    if mean > 0.55:
        lo, hi = math.floor(10 * min(good)), math.floor(10 * max(good))
        tail = f"в {lo} случаях из 10" if lo == hi else f"в {lo}–{hi} случаях из 10"
        return f"🎯 Итог: чаще {what_not} — так было {tail} (по годам)"
    back = [1 - g for g in good]
    lo, hi = math.floor(10 * min(back)), math.floor(10 * max(back))
    tail = f"в {lo} случаях из 10" if lo == hi else f"в {lo}–{hi} случаях из 10"
    return f"🎯 Итог: чаще {what_yes} — так было {tail} (по годам)"


def itog_side(years: dict) -> str:
    """Что сказала строка «🎯»: not_back / back / equal / none — для отчёта «был прав в X из Y»."""
    total = sum(n for _, n in years.values())
    if total < N.SHOW_MIN_CASES:
        return "none"
    good = [(k / n) for k, n in years.values() if n >= N.SHOW_MIN_CASES] or [sum(k for k, _ in years.values()) / total]
    mean = sum(good) / len(good)
    return "equal" if 0.45 <= mean <= 0.55 else ("not_back" if mean > 0.55 else "back")


def hints(up: float, n: int, horizon: str) -> list[str]:
    """Две подсказки по доле «через horizon цена выше, чем в минуту тревоги» (n случаев)."""
    if n < N.SHOW_MIN_CASES:
        return ["💡 Лонги и шорты: похожих случаев мало — прогноз не даю"]
    r = tens(up)
    if up > 0.55:
        return [f"💡 Если открыты лонги — по истории чаще выгоднее подождать: через {horizon} цена была выше, чем сейчас, в {r} из 10 случаев",
                f"💡 Если открыты шорты — по истории чаще выгоднее не ждать: через {horizon} цена была ниже, чем сейчас, лишь в {10 - r} из 10"]
    if up < 0.45:
        return [f"💡 Если открыты лонги — по истории чаще выгоднее не ждать: через {horizon} цена была ниже, чем сейчас, в {10 - r} из 10 случаев",
                f"💡 Если открыты шорты — по истории чаще выгоднее подождать: через {horizon} цена была выше, чем сейчас, лишь в {r} из 10"]
    return [f"💡 Лонги и шорты: по истории через {horizon} цена была выше и ниже примерно поровну — разницы нет"]


H_WORD = {15: "15 мин", 60: "1 ч", 240: "4 ч"}
H_LONG = {15: "15 минут", 60: "1 час", 240: "4 часа"}
W_WORD = {1: "1 минуту", 5: "5 минут", 15: "15 минут", 60: "1 час", 240: "4 часа", 1440: "сутки"}
W_REF = {15: "максимум за последние 15 минут", 60: "максимум за последний час", 240: "максимум за последние 4 часа",
         1440: "максимум за последние сутки"}
LINE_WORD = {"BTC": "Биткоин", "IDX": "Рынок (20 монет без биткоина)"}


def pct(x: float, digits: int = 1) -> str:
    s = f"{100 * x:+.{digits}f} %"
    return s.replace("-", "−")


def price(x: float) -> str:
    if x >= 1000:
        return f"{x:,.0f}".replace(",", " ")
    return f"{x:.4g}"

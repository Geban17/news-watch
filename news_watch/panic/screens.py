"""Экраны бота паники — макет Fable v1 (утверждён Олегом 29.11 22:34) с поправкой 23:47 и дополнением Олега 30.11 13:18
(бот — математик-консультант: что сейчас, сколько похожих, что было через 15 мин / 1 ч / 4 ч, подсказки «по истории чаще выгоднее…»,
решение за пользователем)."""
from __future__ import annotations

import time

from . import numbers as N
from .words import H_LONG, H_WORD, LINE_WORD, W_REF, W_WORD, hints, pct, price, tens

TEST_HEAD = "🧪 тест"
TEST_TAIL = "Итог ещё не проверен вперёд — проверяется журналом бота"


def msk(minute: int) -> str:
    return time.strftime("%H:%M", time.gmtime(minute * 60 + 3 * 3600))


def split10(cont: float, ret: float) -> tuple[int, int, int]:
    """Доли «дальше / отскок частично / вернулось полностью» в десятках, сумма ровно 10 (Олег 30.11 15:41).
    «Вернулось» — хоть раз дошло до цены начала; «дальше» — к сроку дальше цены тревоги (без вернувшихся); остальное — частичный отскок."""
    full = min(max(ret, 0.0), 1.0)
    down = min(max(cont, 0.0), 1.0 - full)
    xs = [10 * down, 10 * max(0.0, 1.0 - full - down), 10 * full]
    fl = [int(x) for x in xs]
    for i in sorted(range(3), key=lambda i: xs[i] - fl[i], reverse=True)[:10 - sum(fl)]:
        fl[i] += 1
    return fl[0], fl[1], fl[2]


def after_block(stats: dict, side: int) -> list[str]:
    """«Что было после похожих»: по срокам 15 мин / 1 ч / 4 ч — дальше, отскок частично, вернулось полностью (из 10), плохой случай."""
    word = "вниз" if side > 0 else "вверх"
    out = []
    for h in (15, 60, 240):
        s = stats[h]
        if s["n"] < N.SHOW_MIN_CASES:
            out.append(f"Через {H_WORD[h]}: случаев {s['n']} — мало, доли не называю")
            continue
        x, y, z = split10(s["cont"], s["ret"])
        bad = f"ещё {'−' if side > 0 else '+'}{s['bad']:.1f} %"
        out.append(f"Через {H_WORD[h]}: {word} — {x}, отскок частично — {y}, вернулось полностью — {z} (из 10); плохой случай — {bad}")
    return out


def fresh_line(n2026: int) -> str:
    return f"В 2026 похожих пока {n2026} — мало для отдельной проверки, считаю по всем годам"


def _head(lines: list[str], title: str, when: str, late: str | None, itog_line: str, hint_lines: list[str]) -> None:
    """Порядок Олега 30.11 15:41: заголовок → 🎯 Итог → 💡 лонги / шорты → «Решение за тобой» → дальше подробности."""
    lines += [title, when]
    if late:
        lines.append(late)
    lines += ["", itog_line, *hint_lines, "Решение за тобой — бот только считает."]


def main_alert(ep: dict) -> str:
    """ep: lead (Case), other (Case | None), now_price, now_t, stats {h: {...}}, n_hist, freq (lo, hi), bad (после, обычный день),
    fresh, coins (упало, всего, средний ход | None), speed5 (ход BTC/рынка за 5 мин | None), other_move (ход второй линии за тот же срок | None),
    itog, up (доля «выше через 4 ч»), steps [(доля, минута)], end (None | dict), pause (bool), test (bool), late (str | None), recon (str | None)."""
    c = ep["lead"]
    fall = c.side > 0
    lines = [TEST_HEAD] if ep.get("test") else []
    _head(lines, "📉 🔴 РЫНОК ВАЛИТСЯ" if fall else "📈 🟢 РЫНОК ЛЕТИТ ВВЕРХ", f"Крипта · {msk(c.t)} по Москве", ep.get("late"),
          ep["itog"], hints(ep["up"], ep["stats"][240]["n"], "4 часа"))
    now_move = ep["now_price"] / c.ref - 1
    did = "упал" if fall else "вырос"
    lines += ["", "📏 Что сейчас", f"{LINE_WORD[c.line]} {pct(now_move)} за {W_WORD[c.w]} — уже {did}, это факт, а не прогноз"]
    if ep.get("speed5") is not None:
        lines.append(f"Скорость: {pct(ep['speed5'])} за последние 5 минут")
    if ep.get("other_move") is not None:
        other = "Рынок (20 монет без биткоина)" if c.line == "BTC" else "Биткоин"
        lines.append(f"{other}: {pct(ep['other_move'])} за тот же срок" + (" — тоже сработал порог" if ep.get("other") else ""))
    if ep.get("coins"):
        k, n, avg = ep["coins"]
        lines.append(f"Монеты: {'падают' if fall else 'растут'} {k} из {n}, в среднем {pct(avg)}")
    lo, hi = ep["freq"]
    lines.append(f"Ход от {100 * N.FLOOR[c.line][c.side]:g} % — так бывает {lo}–{hi} раз в год")
    lines += ["", "📍 Откуда", f"От {price(c.ref)} — {W_REF[c.w].replace('максимум', 'максимум' if fall else 'минимум')}",
              f"Сейчас {price(ep['now_price'])}"]
    for d, m in ep.get("steps", []):
        lines.append(f"Дошло до {pct(-d if fall else d)} в {msk(m)}")
    if ep.get("recon"):
        lines += ["", ep["recon"]]
    lines += ["", f"📊 Что было после похожих — случаев {ep['n_hist']} (2021–2026), к {price(c.ref)}"]
    lines += after_block(ep["stats"], c.side)
    after, usual = ep["bad"]
    lines += [f"За сутки в плохом случае (один из десяти) — ещё на {after:.1f} %; в плохой обычный день — на {usual:.1f} %",
              ep["fresh"]]
    if fall and c.line == "BTC":
        lines += ["", "🪙 Монеты", *N.COINS_FALL]
    if ep.get("test"):
        lines += ["", TEST_TAIL]
    if ep.get("end"):
        e = ep["end"]
        lines += ["", f"⚪ Отбой · {msk(e['t'])}", f"Дошло до {pct(e['extreme'])} в {msk(e['ext_t'])}",
                  f"К {price(c.ref)} {'вернулось' if e['back'] else 'за сутки не вернулось' if e['expired'] else 'пока не вернулось'}"]
    return "\n".join(lines)


def speed_alert(j: dict) -> str:
    """j: rule, t, start, price, other_move, stats, n_hist, freq, base, itog, up, test, late, recon."""
    r = j["rule"]
    fall = r["side"] > 0
    lines = [TEST_HEAD] if j.get("test") else []
    _head(lines, "⚡ 📉 БЫСТРОЕ ПАДЕНИЕ" if fall else "⚡ 📈 БЫСТРЫЙ ВЗЛЁТ", f"{LINE_WORD[r['line']]} · {msk(j['t'])} по Москве",
          j.get("late"), j["itog"], hints(j["up"], j["stats"][r["h"]]["n"], H_LONG[r["h"]]))
    lines += ["", "📏 Что сейчас",
              f"{pct(j['price'] / j['start'] - 1)} за {W_WORD[r['w']]}" + (f": с {price(j['start'])} до {price(j['price'])}" if r["line"] == "BTC" else "")]
    if j.get("other_move") is not None:
        other = "Рынок (20 монет без биткоина)" if r["line"] == "BTC" else "Биткоин"
        same = "за ту же минуту" if r["w"] == 1 else f"за те же {W_WORD[r['w']]}"
        lines.append(f"{other} {same}: {pct(j['other_move'])}")
    lo, hi = j["freq"]
    lines.append(f"Так бывает {lo}–{hi} раз в год")
    if j.get("recon"):
        lines += ["", j["recon"]]
    lines += ["", f"📊 Что было после похожих рывков — случаев {j['n_hist']} (2021–2026), к цене начала рывка"]
    lines += after_block(j["stats"], r["side"])
    lines.append(f"В обычную минуту такой возврат за {H_LONG[r['h']]} — в {tens(j['base'])} из 10")
    if j.get("test"):
        lines += ["", TEST_TAIL]
    return "\n".join(lines)


def pause_line(c, now_price: float) -> str:
    """На паузе — одной строкой, без 🎯 (макет: большое падение пробивает паузу)."""
    return (f"⏸ (на паузе) {'📉' if c.side > 0 else '📈'} {LINE_WORD[c.line]} {pct(now_price / c.ref - 1)} за {W_WORD[c.w]} — "
            f"от {price(c.ref)}, сейчас {price(now_price)}")


ALERT_KB = {"inline_keyboard": [[{"text": "🔄 Обновить", "callback_data": "pn:upd"},
                                 {"text": "🔕 Тише на 6 часов", "callback_data": "pn:pz:6"}]]}
PAUSE_KB = {"inline_keyboard": [[{"text": "На 1 час", "callback_data": "pn:pz:1"}, {"text": "На 6 часов", "callback_data": "pn:pz:6"}],
                                [{"text": "До утра, 08:00", "callback_data": "pn:pz:am"}, {"text": "▶️ Снять паузу", "callback_data": "pn:pz:0"}]]}


def settings_kb(s: dict) -> dict:
    yes = lambda v: "✅" if v else "❌"                                                     # noqa: E731
    return {"inline_keyboard": [[{"text": f"Ход от 5 %: присылать {yes(s['main'])}", "callback_data": "pn:set:main"}],
                                [{"text": f"⚡ Быстрые: присылать {yes(s['speed'])}", "callback_data": "pn:set:speed"}],
                                [{"text": f"Ночью 00–08: присылать {yes(s['night'])}", "callback_data": "pn:set:night"}]]}


SETTINGS_TEXT = ("⚙️ Настройки\nЧто и когда присылать. Сами пороги (когда считать «валится») отсюда не меняются — "
                 f"только после проверки Исследователем. Не больше {N.DAY_LIMIT} сообщений в сутки, остальное — в журнал.")
PAUSE_TEXT = "⏸ Пауза\nНа паузе молчу, но слежу и записываю. Ход от 5 % всё равно пришлю — одной строкой."

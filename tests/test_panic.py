"""Бот паники — тесты на синтетике с известным ответом (без сети)."""
import asyncio
import json
import math
import time

import pytest

from news_watch.panic import numbers as N
from news_watch.panic import screens as S
from news_watch.panic.engine import Panic
from news_watch.panic.move import LineWatch, SpeedWatch, usual
from news_watch.panic.series import Series, load_file, save_file
from news_watch.panic.words import hints, itog, itog_side

DAY = 1440
T0 = 29_000_000                       # минута начала синтетики (кратна суткам)


def calm(days=31, base=100.0, amp=0.0003):
    """Спокойный ряд: мелкая пила ±amp — обычный ход известен и мал."""
    s = Series()
    for i in range(days * DAY):
        s.put(T0 + i, base * math.exp(amp * (1 if (i // 3) % 2 else -1)))
    return s


def test_usual_needs_30_days_and_equals_brute_median():
    s = calm(days=29)
    assert usual(s, (T0 + 29 * DAY) // DAY, 15) is None
    s = calm(days=31)
    day = (T0 + 31 * DAY) // DAY
    u = usual(s, day, 15)
    xs = sorted(abs(math.log(s.get(t)) - math.log(s.get(t - 15))) for t in range(T0 + 15, T0 + 31 * DAY) if s.get(t - 15) > 0)
    n = len(xs)
    assert u == pytest.approx(xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)


def sig_for(s, t):
    return {w: usual(s, t // DAY, w) for w in N.WINDOWS}


def test_fall_6_percent_in_one_minute_is_found_with_shortest_window_and_start_price():
    s = calm()
    t = T0 + 31 * DAY + 100
    for m in range(T0 + 31 * DAY, t):
        s.put(m, 100.0)
    s.put(t, 94.0)
    lw = LineWatch("BTC")
    new, _ = lw.step(s, t, sig_for(s, t))
    assert len(new) == 1 and new[0].w == 15 and new[0].ref == 100.0 and new[0].side == 1


def test_fall_4_9_percent_is_not_an_alert():
    s = calm()
    t = T0 + 31 * DAY + 100
    for m in range(T0 + 31 * DAY, t):
        s.put(m, 100.0)
    s.put(t, 95.1)
    assert LineWatch("BTC").step(s, t, sig_for(s, t))[0] == []


def test_rise_is_counted_on_inverse_price_5_3_yes_5_0_no():
    for up, want in ((1.050, 0), (1.053, 1)):
        s = calm()
        t = T0 + 31 * DAY + 100
        for m in range(T0 + 31 * DAY, t):
            s.put(m, 100.0)
        s.put(t, 100.0 * up)
        new, _ = LineWatch("BTC").step(s, t, sig_for(s, t))
        assert len(new) == want and (not new or new[0].side == -1)


def test_wild_usual_moves_block_the_alert():
    s = calm(amp=0.02)                 # обычный ход 15 мин ~4 %: 5 обычных — 20 %, 6 % не необычно
    t = T0 + 31 * DAY + 100
    s.put(t, s.get(t - 1) * 0.94)
    assert LineWatch("BTC").step(s, t, sig_for(s, t))[0] == []


def test_next_case_of_the_same_line_only_after_return():
    s = calm()
    t = T0 + 31 * DAY + 100
    for m in range(T0 + 31 * DAY, t):
        s.put(m, 100.0)
    lw = LineWatch("BTC")
    s.put(t, 94.0)
    assert len(lw.step(s, t, sig_for(s, t))[0]) == 1
    s.put(t + 30, 88.0)                # ещё −6 % — но прежний случай жив (не вернулось)
    assert lw.step(s, t + 30, sig_for(s, t + 30))[0] == []
    s.put(t + 60, 100.0)               # вернулось к цене начала — случай закрыт
    new, closed = lw.step(s, t + 60, sig_for(s, t + 60))
    assert len(closed) == 1


def test_itog_words_match_the_checked_tables():
    btc_fall = {y: v for y, v in N.NOT_BACK[("BTC", 1)].items() if y in N.YEARS}
    assert itog(btc_fall, "НЕ возвращается к X за сутки", "возвращается к X за сутки") == \
        "🎯 Итог: чаще НЕ возвращается к X за сутки — так было в 6–9 случаях из 10 (по годам)"
    btc_rise = {y: v for y, v in N.NOT_BACK[("BTC", -1)].items() if y in N.YEARS}
    assert "в 8–10 случаях из 10" in itog(btc_rise, "НЕ", "да")
    idx_rise = {y: v for y, v in N.NOT_BACK[("IDX", -1)].items() if y in N.YEARS}
    assert "в 7–9 случаях из 10" in itog(idx_rise, "НЕ", "да")
    assert itog({2021: (25, 50), 2022: (26, 50)}, "НЕ", "да") == "🎯 Итог: шансы примерно равные — вернётся или нет, 50 на 50"
    assert itog({2021: (5, 10), 2022: (6, 9)}, "НЕ", "да") == "🎯 Итог: случаев мало (19) — прогноз не даю"
    assert itog({2021: (10, 40), 2022: (12, 40)}, "НЕ", "возвращается") == \
        "🎯 Итог: чаще возвращается — так было в 7 случаях из 10 (по годам)"
    assert itog_side(btc_fall) == "not_back" and itog_side({2021: (5, 10)}) == "none"


def test_hints_say_only_history_never_orders():
    for up in (0.7, 0.3, 0.5):
        for h in hints(up, 100, "4 часа"):
            assert "по истории" in h and not any(w in h.lower() for w in ("продавай", "покупай", "закрой", "открой"))
    assert hints(0.7, 10, "4 часа") == ["💡 Лонги и шорты: похожих случаев мало — прогноз не даю"]
    assert "по истории чаще выгоднее подождать" in hints(0.7, 100, "4 часа")[0]


def engine(tmp_path, days=31):
    p = Panic(tmp_path, test=True, now=lambda: (T0 + days * DAY + 200) * 60)
    p.btc = calm(days)
    p.idx = calm(days, base=1.0)
    return p


def run(p, a, b):
    acts = []
    for m in range(a, b):
        acts += p.on_minute(m)
    return acts


def flat(p, a, b, btc=100.0, idx=1.0):
    for m in range(a, b):
        p.btc.put(m, btc)
        p.idx.put(m, idx)


def test_btc_then_market_is_one_message_then_edit(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    p.settings["night"] = True
    flat(p, T0 + 31 * DAY, t + 200)
    for m in range(t, t + 200):
        p.btc.put(m, 94.0)
    for m in range(t + 10, t + 200):
        p.idx.put(m, 0.91)              # рынок −9 % через 10 минут — тот же случай
    acts = run(p, t - 2, t + 20)
    sends = [a for a in acts if a.kind == "send"]
    assert len(sends) == 1 and "📉 🔴 РЫНОК ВАЛИТСЯ" in sends[0].text
    p.bound(sends[0].aid, 777)
    acts = run(p, t + 20, t + 25)
    rows = p.journal.con.execute("SELECT key, sent FROM alerts WHERE kind='main' ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("BTC+1", "sent"), ("IDX+1", "glued")]


def test_alert_text_has_all_blocks_and_test_marks(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    flat(p, T0 + 31 * DAY, t)
    p.btc.put(t, 94.0)
    p.settings["night"] = True
    txt = [a for a in p.on_minute(t) if a.kind == "send"][0].text
    for part in ("🧪 тест", "📏 Что сейчас", "Биткоин −6.0 % за 15 минут", "📍 Откуда", "От 100", "📊 Что было после похожих — случаев 182 (2021–2026)",
                 "Через 15 мин:", "Через 1 ч:", "Через 4 ч:", "в плохой обычный день — на 4.9 %", "🪙 Монеты",
                 "💡 Если открыты лонги — по истории чаще выгоднее",
                 "Решение за тобой", "🎯 Итог: чаще частичный отскок — через 4 ч выше, чем сейчас, в 6 из 10, но до 100 за сутки не возвращается (6–9 из 10 по годам)",
                 "Через 15 мин: вниз — 3, отскок частично — 7, вернулось полностью — 0 (из 10)",
                 "В 2026 похожих пока 18 — мало для отдельной проверки, считаю по всем годам",
                 "Итог ещё не проверен вперёд"):
        assert part in txt, part
    assert "💼" not in txt and "Не вижу: служба отделена от боя" not in txt
    # порядок Олега 30.11 15:41: заголовок → 🎯 → 💡 → «Решение за тобой» → Что сейчас → Откуда → Что было после → Монеты
    order = ["📉 🔴 РЫНОК ВАЛИТСЯ", "🎯 Итог", "💡 Если открыты лонги", "💡 Если открыты шорты", "Решение за тобой", "📏 Что сейчас",
             "📍 Откуда", "📊 Что было после похожих", "🪙 Монеты"]
    pos = [txt.index(x) for x in order]
    assert pos == sorted(pos), list(zip(order, pos))


def test_split10_sums_to_ten_and_never_negative():
    from news_watch.panic.screens import split10
    for cont, ret in [(0.3352, 0.0), (0.3333, 0.4742), (0.3615, 0.6432), (1.0, 1.0), (0.0, 0.0), (0.05, 0.05), (0.45, 0.45)]:
        x, y, z = split10(cont, ret)
        assert x + y + z == 10 and min(x, y, z) >= 0, (cont, ret)
    assert split10(0.3615, 0.6432) == (4, 0, 6)          # пересечение «дальше» и «вернулось» — вернувшиеся не считаются «дальше»
    assert split10(0.3333, 0.4742) == (3, 2, 5)


def test_rise_alert_has_no_coin_multipliers(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    flat(p, T0 + 31 * DAY, t)
    p.btc.put(t, 106.0)
    p.settings["night"] = True
    txt = [a for a in p.on_minute(t) if a.kind == "send"][0].text
    assert "📈 🟢 РЫНОК ЛЕТИТ ВВЕРХ" in txt and "🪙 Монеты" not in txt
    assert "🎯 Итог: чаще частичный откат — через 4 ч ниже, чем сейчас, в 5 из 10, но до 100 за сутки не опускается (8–10 из 10 по годам)" in txt


def test_pause_sends_one_line_without_itog_and_speed_stays_silent(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    flat(p, T0 + 31 * DAY, t)
    p.pause_until = (t + 600) * 60
    p.btc.put(t, 94.0)
    acts = p.on_minute(t)
    assert len(acts) == 1 and acts[0].text.startswith("⏸ (на паузе) 📉 Биткоин −6.0 %") and "🎯" not in acts[0].text


def test_speed_jerk_market_1_5_percent_in_a_minute(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    flat(p, T0 + 31 * DAY, t)
    p.idx.put(t, 0.984)                 # −1.6 % за минуту: ⚡, но не «ход от 7.5 %»
    p.settings["night"] = True
    acts = p.on_minute(t)
    assert len(acts) == 1 and "⚡ 📉 БЫСТРОЕ ПАДЕНИЕ" in acts[0].text
    assert "🎯 Итог: чаще возвращается к цене начала рывка за 4 часа — так было в 5–7 случаях из 10 (по годам)" in acts[0].text
    assert "В обычную минуту такой возврат за 4 часа — в 2 из 10" in acts[0].text
    p.idx.put(t + 30, 0.97)             # ещё рывок через 30 мин — склеен (час не прошёл)
    p.idx.put(t + 29, 0.985)
    assert p.on_minute(t + 30) == []


def test_outcomes_are_written_and_join_the_counts(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    p.settings["night"] = True
    flat(p, T0 + 31 * DAY, t + 300)
    for m in range(t, t + 300):
        p.btc.put(m, 94.0 if m < t + 100 else 101.0)        # через 100 мин вернулось выше цены начала
    run(p, t, t + 250)
    r = p.journal.con.execute("SELECT o15, o60, o240 FROM alerts WHERE key='BTC+1'").fetchone()
    o15, o240 = json.loads(r["o15"]), json.loads(r["o240"])
    assert o15["ret"] == 0 and o240["ret"] == 1 and o240["up"] == 1
    st = p.stats("BTC+1", N.HIST_MAIN[("BTC", 1)])
    assert st[240]["n"] == N.HIST_MAIN[("BTC", 1)]["h"][240]["n"] + 1


def test_month_report_counts_right_of_total(tmp_path):
    p = engine(tmp_path)
    J = p.journal
    base = dict(kind="main", key="BTC+1", line="BTC", side=1, w=15, h=1440, ref=100, price=94, itog="x", sent="sent")
    t_nov = 1794700800 // 60                                 # 15.11.2026
    J.add(t=t_nov, said="not_back", o1440=json.dumps({"cont": 1, "ret": 0, "up": 0}), **base)    # прав
    J.add(t=t_nov + 10, said="not_back", o1440=json.dumps({"cont": 0, "ret": 1, "up": 1}), **base)  # не прав
    J.add(t=t_nov + 20, said="equal", o1440=json.dumps({"cont": 0, "ret": 1, "up": 1}), **base)     # не считается
    import datetime as dt
    first_dec = int(dt.datetime(2026, 12, 1, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=3))).timestamp()) // 60
    acts = p._month(first_dec)
    assert acts and acts[0].text == "📒 Бот паники за ноябрь: строка «🎯 Итог» была права в 1 из 2"
    assert p._month(first_dec + 1) == []


def test_fence_one_line_on_failure_and_news_keep_running(tmp_path):
    from news_watch.panic.loop import Fence, round_once

    class Bot:
        def __init__(self):
            self.sent = []

        async def send(self, text, markup=None):
            self.sent.append(text)
            return 1

    class Broken:
        async def tick(self, eng):
            raise RuntimeError("бах")

    p = engine(tmp_path)
    bot, fence = Bot(), Fence(Bot())
    fence.bot = bot
    for _ in range(3):
        asyncio.run(round_once(p, Broken(), bot, fence, lambda m: False))
    assert bot.sent == ["🛟 Паника: не вижу (ошибка расчёта: RuntimeError) — новости работают"]


def test_warm_refuses_gap_over_48h_and_fills_small_gap(tmp_path):
    from news_watch.panic.feed import Feed

    class Net:
        def __init__(self):
            self.calls = 0

        async def get(self, url, params=None):
            self.calls += 1
            if "klines" in url:
                a, b = params["startTime"] // 60000, params["endTime"] // 60000
                rows = [[m * 60000, "1", "1", "1", "99.5", "0"] for m in range(a, min(b + 1, a + 1500))]
                return json.dumps(rows).encode(), None
            return b"[]", None

    p = engine(tmp_path)
    last = p.btc.last
    far = Feed(Net(), now=lambda: (last + 49 * 60 + 2) * 60)
    assert "больше 48 ч" in asyncio.run(far.warm(p))
    net = Net()
    near = Feed(net, now=lambda: (last + 120 + 2) * 60)
    assert asyncio.run(near.warm(p)) is None and p.btc.get(last + 120) == 99.5


def test_series_roundtrip_and_memory(tmp_path):
    s = calm(days=92)
    save_file(tmp_path / "x.json", {"BTC": s})
    s2 = load_file(tmp_path / "x.json")["BTC"]
    assert s2.start == s.start and s2.get(T0 + 5000) == s.get(T0 + 5000)
    assert s.v.itemsize * len(s.v) < 1.2e6                  # 92 суток ≈ 1 МБ на линию


def test_buttons_answer_and_pause_settings_toggle(tmp_path):
    from news_watch.tg import ALERTS, Dialog, MARKET, PAUSE, SAMPLE, SETTINGS

    class St:
        coins = {}

    p = engine(tmp_path)
    d = Dialog(St(), None, p, now=lambda: (T0 + 31 * DAY + 10) * 60)

    def msg(text):
        return asyncio.run(d.on_update({"message": {"chat": {"id": 5}, "text": text}}, "5"))

    def cb(data):
        return asyncio.run(d.on_update({"callback_query": {"message": {"chat": {"id": 5}}, "data": data}}, "5"))

    assert msg(MARKET)[0][0].startswith("📊 Рынок сейчас")
    assert msg(ALERTS)[0][0].startswith("🔔 Последние тревоги")
    assert msg(SETTINGS)[0][0].startswith("⚙️ Настройки")
    assert msg(PAUSE)[0][0].startswith("⏸ Пауза")
    assert msg(SAMPLE)[0][0].startswith("🧪 ПРИМЕР — не настоящая тревога")
    assert cb("pn:pz:1")[0][0].startswith("⏸ Пауза до")
    assert p.pause_until > 0 and cb("pn:pz:0")[0][0] == "▶️ Пауза снята" and p.pause_until == 0
    cb("pn:set:speed")
    assert p.settings["speed"] is False
    assert asyncio.run(d.on_update({"message": {"chat": {"id": 6}, "text": MARKET}}, "5")) == []    # чужой чат


# ---------------- экран «📊 Рынок сейчас» (скрин Олега 30.11 15:30: тихая минута → «нет данных» при «данные свежие»)
def _market_engine(tmp_path, gap_idx=()):
    eng = Panic(tmp_path, now=lambda: 0)
    for i in range(2 * DAY):
        m = T0 + i
        eng.btc.put(m, 100.0 + i * 0.001)
        if m not in gap_idx:
            eng.idx.put(m, 1.0 + i * 0.00001)
    return eng


def test_market_screen_in_quiet_minute_takes_last_collected_minute(tmp_path):
    eng = _market_engine(tmp_path)
    last = T0 + 2 * DAY - 1
    txt = eng.market_now(last + 1)            # тихая минута: последней закрытой минуты ещё нет
    assert "нет данных" not in txt and "nan" not in txt.lower()
    import re
    assert re.search(r"Биткоин: \S+ · за час \+\d[\d.,]* %, за сутки \+\d[\d.,]* %", txt), txt
    assert re.search(r"Рынок \(20 монет без биткоина\): за час \+\d[\d.,]* %, за сутки \+\d[\d.,]* %", txt), txt
    assert "Данные свежие: минуту назад" in txt


def test_market_screen_hour_ago_in_index_gap_takes_earlier_minute(tmp_path):
    last = T0 + 2 * DAY - 1
    gap = {last - 60, last - 59, last - 61}   # час назад была тихая минута — у рынка дыра
    eng = _market_engine(tmp_path, gap_idx=gap)
    txt = eng.market_now(last)
    assert "Рынок (20 монет без биткоина): за час +" in txt


def test_market_screen_stale_over_5_minutes_says_no_data(tmp_path):
    eng = _market_engine(tmp_path)
    last = T0 + 2 * DAY - 1
    txt = eng.market_now(last + 7)
    assert "Крипта: не вижу" in txt and "Биткоин: нет данных" in txt and "Данные свежие: 7 мин назад" in txt


def test_market_screen_has_no_book_block(tmp_path):
    txt = _market_engine(tmp_path).market_now(T0 + 2 * DAY - 1)
    assert "У нас открыто" not in txt and "Не вижу: служба отделена от боя" not in txt


# ---------------- market_now.json для полосы «Рынок сейчас» в снимке (Олег 01.12 22:00): числа = экран, атомарно, раз в минуту
def test_market_data_numbers_equal_screen_math_and_calm(tmp_path):
    eng = _market_engine(tmp_path)
    last = T0 + 2 * DAY - 1
    d = eng.market_data(last + 1)                       # тихая минута — берётся последняя собранная
    px = 100.0 + (2 * DAY - 1) * 0.001
    assert d["state"] == "calm" and d["word"] == "спокойно" and d["note"] == "тревог нет"
    assert d["btc"]["px"] == round(px, 2)
    assert d["btc"]["h1"] == round((px / (100.0 + (2 * DAY - 61) * 0.001) - 1) * 100, 2)
    assert d["btc"]["d1"] == round((px / (100.0 + (DAY - 1) * 0.001) - 1) * 100, 2)
    ix = 1.0 + (2 * DAY - 1) * 0.00001
    assert d["mkt"]["h1"] == round((ix / (1.0 + (2 * DAY - 61) * 0.00001) - 1) * 100, 2)
    assert d["mkt"]["d1"] == round((ix / (1.0 + (DAY - 1) * 0.00001) - 1) * 100, 2)
    assert d["stk"] is None and d["extra"]["oil"] is None and d["extra"]["gas"] is None
    assert d["thr"] == {"btc": 5, "mdn": 7.5, "mup": 6.5}
    assert d["extra"]["last"] == "пока не было" and d["extra"]["scan"] is None
    assert d["ts_ms"] == 0                              # часы движка (now=0), не системные
    eng.processed = last
    assert eng.market_data(last)["extra"]["scan"] == S.msk(last)


def test_market_data_state_follows_live_episodes_and_stale_is_blind(tmp_path):
    eng = _market_engine(tmp_path)
    last = T0 + 2 * DAY - 1
    eng.episodes[1] = {"t": last}
    assert (eng.market_data(last)["state"], eng.market_data(last)["word"]) == ("down", "валится")
    del eng.episodes[1]
    eng.episodes[-1] = {"t": last}
    assert (eng.market_data(last)["state"], eng.market_data(last)["word"]) == ("up", "летит вверх")
    assert eng.market_data(last + 5)["state"] == "up"
    d = eng.market_data(last + 6)                       # старше 5 мин — «не вижу», а не выдуманное «спокойно»
    assert d["state"] == "blind" and d["word"] == "не вижу" and d["btc"]["px"] is None and d["btc"]["h1"] is None


def test_market_data_last_alert_in_words(tmp_path):
    from news_watch.panic.engine import ago
    eng = _market_engine(tmp_path)
    t = T0 + 2 * DAY - 1
    eng.journal.add(kind="main", key="BTC+1", t=t - 3 * DAY - 5, line="BTC", side=1, w=60, h=1440, ref=100.0, price=94.8,
                    said="none", itog="-", sent="sent")
    eng.journal.add(kind="speed", key="speed0", t=t - 4 * DAY, line="IDX", side=1, w=1, h=60, ref=1.0, price=0.98,
                    said="none", itog="-", sent="sent")
    last = eng.market_data(t)["extra"]["last"]
    assert last.startswith("📉 вниз, биткоин ") and last.endswith(" · 3 дня назад") and "5.2" in last.replace(",", ".")
    assert [ago(x) for x in (0, 45, 300, DAY, 2 * DAY, 4 * DAY, 5 * DAY, 11 * DAY, 12 * DAY, 21 * DAY, 24 * DAY)] == [
        "только что", "45 мин назад", "5 ч назад", "1 день назад", "2 дня назад", "4 дня назад", "5 дней назад",
        "11 дней назад", "12 дней назад", "21 день назад", "24 дня назад"]


def test_market_data_hour_ago_counts_from_last_collected_minute(tmp_path):
    eng = Panic(tmp_path, now=lambda: 0)
    last = T0 + 2 * DAY - 1
    for m in range(T0, last + 1):
        eng.btc.put(m, 50.0 if m == last - 60 else 100.0)
        eng.idx.put(m, 1.0)
    assert eng.market_data(last + 3)["btc"]["h1"] == 100.0     # час — от последней собранной минуты, не от «сейчас»


def test_write_market_is_atomic_json(tmp_path):
    eng = _market_engine(tmp_path)
    eng.write_market(T0 + 2 * DAY - 1)
    d = json.loads((tmp_path / "market_now.json").read_text())
    assert d["state"] == "calm" and not (tmp_path / "market_now.tmp").exists()


def test_round_writes_market_file_every_minute_quiet_and_broken_too(tmp_path):
    from news_watch.panic.loop import Fence, round_once

    class Bot:
        def __init__(self):
            self.sent = []

        async def send(self, text, markup=None):
            self.sent.append(text)
            return 1

    class Broken:
        async def tick(self, eng):
            raise RuntimeError("бах")

    p = engine(tmp_path)
    f = tmp_path / "market_now.json"
    asyncio.run(round_once(p, Broken(), Bot(), Fence(Bot()), lambda m: True))            # тихая минута — файл есть
    assert json.loads(f.read_text())["ts_ms"] == int(p.now() * 1000)
    f.unlink()
    asyncio.run(round_once(p, Broken(), Bot(), Fence(Bot()), lambda m: False))           # расчёт упал — файл всё равно
    assert f.exists()

    bot = Bot()
    p.write_market = lambda t: (_ for _ in ()).throw(OSError("диск"))
    asyncio.run(round_once(p, Broken(), bot, Fence(bot), lambda m: True))                 # сбой записи: не падаем, Олегу ни строки
    assert bot.sent == []


# ---------------- дочитка после паузы сбора (Олег 30.11): обвал внутри паузы → тревога сразу после неё, «случилось в ЧЧ:ММ»
def test_crash_inside_pause_comes_after_pause_with_happened_at(tmp_path):
    from news_watch.panic.feed import Feed
    from news_watch.panic.loop import Fence, round_once

    L = T0 + 31 * DAY + 100                    # последняя минута, собранная до паузы
    clock = {"now": (L + 1) * 60 + 5}
    p = Panic(tmp_path, test=True, now=lambda: clock["now"])
    p.btc, p.idx = calm(31), calm(31, base=1.0)
    p.settings["night"] = True
    flat(p, T0 + 31 * DAY, L + 1)

    def px(sym, m):                            # монеты: −2 % в минуту L+2 (внутри паузы L+1..L+3); биткоин ровный
        return 100.0 * (0.98 if m >= L + 2 and sym != "BTCUSDT" else 1.0)

    for m in (L - 1, L):
        p.put_coins(m, {s: px(s, m) for s in N.INDEX_COINS})
    p.processed = L

    class Net:
        def __init__(self):
            self.calls = []

        async def get(self, url, params=None):
            now_min = int(clock["now"] // 60)
            self.calls.append((url.rsplit("/", 1)[-1], (params or {}).get("symbol")))
            if "klines" in url:
                sym = params["symbol"]
                if "startTime" in params:
                    a, b = params["startTime"] // 60000, params["endTime"] // 60000
                else:
                    a, b = now_min - params["limit"] + 1, now_min
                return json.dumps([[m * 60000, "1", "1", "1", str(px(sym, m)), "0"] for m in range(a, b + 1)]).encode(), None
            return json.dumps([{"symbol": s, "price": str(px(s, now_min - 1))} for s in N.INDEX_COINS]).encode(), None

    class Bot:
        def __init__(self):
            self.sent = []

        async def send(self, text, markup=None):
            self.sent.append(text)
            return len(self.sent)

    net, bot = Net(), Bot()
    feed = Feed(net, now=lambda: clock["now"])
    for k in range(1, 4):                      # пауза: три оборота без сбора
        clock["now"] = (L + 1 + k) * 60 + 5
        asyncio.run(round_once(p, feed, bot, Fence(bot), lambda m: True))
    assert bot.sent == [] and net.calls == []
    clock["now"] = (L + 5) * 60 + 5            # первый оборот после паузы: закрыта минута L+4
    asyncio.run(round_once(p, feed, bot, Fence(bot), lambda m: False))
    speed = [t for t in bot.sent if "⚡ 📉 БЫСТРОЕ ПАДЕНИЕ" in t]
    assert len(speed) == 1, bot.sent
    assert "Рынок (20 монет без биткоина) · " in speed[0]
    assert f"Случилось в {S.msk(L + 2)} — в паузе сбора, узнал в {S.msk(L + 5)}" in speed[0]
    assert p.idx.get(L + 1) > 0 and p.idx.get(L + 2) > 0 and p.idx.get(L + 3) > 0      # дыры рынка нет
    assert sum(1 for c in net.calls if c[0] == "klines" and c[1] != "BTCUSDT") == 20    # по запросу на монету
    assert ("price", None) not in net.calls                                            # снимок не нужен — свечи


# ---------------- 🔎 разведка (Олег 30.11): 2–3 свежих заголовка в тревоге — Finnhub, недобор — Tavily
class _NewsNet:
    def __init__(self, fh=None, tv=None, fh_err=None, tv_err=None):
        self.fh, self.tv, self.fh_err, self.tv_err, self.calls = fh or [], tv or [], fh_err, tv_err, []

    ru = {}                            # перевод: заголовок → русский; нет — переводчик молчит (ответ 500)

    async def get(self, url, params=None, headers=None):
        if "mymemory" in url:
            self.calls.append(("ru", params["q"]))
            t = self.ru.get(params["q"])
            if t == "QUOTA":                   # дневной запас переводчика кончился — он отвечает 200 с предупреждением
                return json.dumps({"responseStatus": 429, "quotaFinished": True,
                                   "responseData": {"translatedText": "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS"}}).encode(), None
            return (None, "ответ 500") if t is None else \
                (json.dumps({"responseStatus": 200, "responseData": {"translatedText": t}, "quotaFinished": False}).encode(), None)
        self.calls.append(("finnhub", headers))
        return (None, self.fh_err) if self.fh_err else (json.dumps(self.fh).encode(), None)

    async def post_json(self, url, body, headers=None):
        self.calls.append(("tavily", headers, body))
        return (None, self.tv_err) if self.tv_err else (json.dumps({"results": self.tv}).encode(), None)


_NOW = 1_796_000_000                   # секунды; минута тревоги — за 2 минуты до «сейчас»
_TA = _NOW // 60 - 2
_KEYS = {"FINNHUB_API_KEY": "fh-SECRET-1", "TAVILY_API_KEY": "tv-SECRET-2"}


def _fh(min_ago, title, src="CoinDesk"):
    return {"datetime": (_NOW // 60 - min_ago) * 60, "headline": title, "source": src}


def test_recon_finnhub_enough_no_tavily_and_no_keys_in_text():
    from news_watch.panic.recon import HEAD, Recon
    net = _NewsNet(fh=[_fh(5, "Bitcoin slides below $60,000 as liquidations mount"), _fh(30, "Ethereum devs schedule upgrade"),
                       _fh(60, "Crypto market sell-off deepens"), _fh(400, "Bitcoin old news")])
    txt = asyncio.run(Recon(net, env=_KEYS, now=lambda: _NOW).block(_TA, "BTC", 1))
    assert txt.splitlines()[0] == HEAD and len(txt.splitlines()) == 4
    assert "Bitcoin old news" not in txt                              # старше 3 ч до тревоги — нет
    assert "(после начала)" not in txt.splitlines()[1] and "(до тревоги)" in txt
    assert [c[0] for c in net.calls if c[0] != "ru"] == ["finnhub"]    # свежих ≥ 2 — Tavily не тратим
    assert "SECRET" not in txt and net.calls[0][1] == {"X-Finnhub-Token": "fh-SECRET-1"}


def test_recon_prefers_market_words_and_keeps_three_by_time():
    from news_watch.panic.recon import pick
    items = [(_TA - 10, "a", "Bitcoin drops 3%"), (_TA - 5, "b", "NFT game raises seed round"), (_TA - 20, "c", "Crypto market crash"),
             (_TA - 1, "d", "Fed signals rate pause"), (_TA - 2, "e", "Exchange lists new memecoin"), (_TA - 1, "d2", "Fed signals rate pause")]
    got = pick(items, _TA, _TA + 2)
    assert [x[2] for x in got] == ["Crypto market crash", "Bitcoin drops 3%", "Fed signals rate pause"]


def test_recon_refusal_switches_to_tavily_and_silences_finnhub_for_a_day():
    from news_watch.panic.recon import Recon
    clock = {"now": _NOW}
    net = _NewsNet(fh_err="отказ 429", tv=[{"title": "Bitcoin tumbles on tariff news", "url": "https://www.reuters.com/x",
                                             "published_date": time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(_NOW - 600))}])
    r = Recon(net, env=_KEYS, now=lambda: clock["now"])
    txt = asyncio.run(r.block(_TA, "BTC", 1))
    assert "reuters.com — Bitcoin tumbles on tariff news (до тревоги)" in txt
    assert net.calls[1][1] == {"Authorization": "Bearer tv-SECRET-2"} and "positions" not in json.dumps(net.calls[1][2])
    net.calls.clear()
    clock["now"] = _NOW + 3600
    asyncio.run(r.block(_TA + 60, "BTC", 1))
    assert [c[0] for c in net.calls if c[0] != "ru"] == ["tavily"]     # Finnhub молчит сутки после отказа


def test_recon_words_when_nothing_and_without_keys():
    from news_watch.panic.recon import Recon
    assert asyncio.run(Recon(_NewsNet(), env={}, now=lambda: _NOW).block(_TA, "BTC", 1)) == "🔎 Разведка: ключей новостей нет"
    assert asyncio.run(Recon(_NewsNet(), env=_KEYS, now=lambda: _NOW).block(_TA, "IDX", -1)) == \
        "🔎 Разведка: свежих новостей за 3 ч не нашёл"
    txt = asyncio.run(Recon(_NewsNet(fh_err="нет связи (OSError)", tv_err="ответ 500"), env=_KEYS, now=lambda: _NOW).block(_TA, "BTC", 1))
    assert txt == "🔎 Разведка: новости не ответили (Finnhub — нет связи (OSError); Tavily — ответ 500)"


def test_recon_slow_news_does_not_hold_alert(monkeypatch):
    from news_watch.panic import recon as R

    class Slow(_NewsNet):
        async def get(self, url, params=None, headers=None):
            await asyncio.sleep(5)

    monkeypatch.setattr(R, "WAIT_S", 0.05)
    assert asyncio.run(R.Recon(Slow(), env=_KEYS, now=lambda: _NOW).block(_TA, "BTC", 1)) == "🔎 Разведка: новости не ответили за 0.05 с"


def test_alert_gets_recon_block_and_keeps_it_on_later_edits(tmp_path):
    from news_watch.panic import recon as R
    from news_watch.panic.loop import do

    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    flat(p, T0 + 31 * DAY, t)
    p.btc.put(t, 94.0)
    p.settings["night"] = True
    acts = p.on_minute(t)
    assert R.WAIT_LINE in acts[0].text and acts[0].recon == (t, "BTC", 1)

    class Rc:
        async def block(self, ta, line, side):
            return f"{R.HEAD}\n• 12:00 CoinDesk — Bitcoin slides (до тревоги)"

    class Bot:
        def __init__(self):
            self.sent, self.edits = [], []

        async def send(self, text, markup=None):
            self.sent.append(text)
            return 777

        async def edit(self, mid, text, markup=None):
            self.edits.append(text)

    bot = Bot()
    asyncio.run(do(p, bot, acts, Rc()))
    assert "• 12:00 CoinDesk — Bitcoin slides" in bot.sent[0] and R.WAIT_LINE not in bot.sent[0]
    pos = [bot.sent[0].index(x) for x in ("📍 Откуда", "🔎 Разведка", "📊 Что было после похожих")]
    assert pos == sorted(pos)
    p.btc.put(t + 1, 91.0)                                           # дополнение −8 % правит сообщение
    asyncio.run(do(p, bot, p.on_minute(t + 1), Rc()))
    assert bot.edits and "• 12:00 CoinDesk — Bitcoin slides" in bot.edits[-1] and R.WAIT_LINE not in bot.edits[-1]


def test_sample_button_shows_real_recon(tmp_path):
    from news_watch.panic import recon as R
    from news_watch.tg import Dialog, SAMPLE

    class St:
        coins = {}

    class Rc:
        async def block(self, ta, line, side):
            return f"{R.HEAD}\n• 15:02 Cointelegraph — WLFI crash (до тревоги)"

    d = Dialog(St(), None, engine(tmp_path), now=lambda: (T0 + 31 * DAY + 10) * 60, recon=Rc())
    txt = asyncio.run(d.on_update({"message": {"chat": {"id": 5}, "text": SAMPLE}}, "5"))[0][0]
    assert "• 15:02 Cointelegraph — WLFI crash" in txt and R.WAIT_LINE not in txt
    d2 = Dialog(St(), None, engine(tmp_path), now=lambda: (T0 + 31 * DAY + 10) * 60)
    assert "🔎 Разведка: не подключена" in asyncio.run(d2.on_update({"message": {"chat": {"id": 5}, "text": SAMPLE}}, "5"))[0][0]


def test_recon_headlines_in_russian_and_english_if_translator_fails():
    from news_watch.panic.recon import Recon
    net = _NewsNet(fh=[_fh(5, "Bitcoin slides below $60,000 as liquidations mount", "CoinDesk"),
                       _fh(20, "Crypto market sell-off deepens", "Cointelegraph")])
    net.ru = {"Bitcoin slides below $60,000 as liquidations mount": "Биткоин опустился ниже $60 000 на фоне ликвидаций"}
    txt = asyncio.run(Recon(net, env=_KEYS, now=lambda: _NOW).block(_TA, "BTC", 1))
    when = time.strftime("%H:%M", time.gmtime((_NOW // 60 - 5) * 60 + 3 * 3600))
    assert f"• {when} CoinDesk — Биткоин опустился ниже $60 000 на фоне ликвидаций (" in txt
    assert "Cointelegraph — Crypto market sell-off deepens (" in txt          # переводчик не ответил — английский, тревога не ждёт
    assert [c[1] for c in net.calls if c[0] == "ru"] == ["Crypto market sell-off deepens", "Bitcoin slides below $60,000 as liquidations mount"]


def test_itog_main_explains_bounce_and_mirrors_for_rise():
    from news_watch.panic.words import itog_main
    y_not = {2021: (30, 46), 2022: (34, 46), 2024: (28, 31), 2025: (19, 23)}         # чаще НЕ возвращается, 6–9 из 10
    y_yes = {2021: (5, 40), 2022: (8, 40)}                                          # чаще возвращается
    assert itog_main(y_not, 0.63, 182, 1, "96 400") == \
        "🎯 Итог: чаще частичный отскок — через 4 ч выше, чем сейчас, в 6 из 10, но до 96 400 за сутки не возвращается (6–9 из 10 по годам)"
    assert itog_main(y_not, 0.38, 182, 1, "96 400") == \
        "🎯 Итог: чаще продолжает падать — через 4 ч выше, чем сейчас, лишь в 4 из 10; до 96 400 за сутки не возвращается (6–9 из 10 по годам)"
    assert itog_main(y_not, 0.30, 182, -1, "90 000") == \
        "🎯 Итог: чаще частичный откат — через 4 ч ниже, чем сейчас, в 7 из 10, но до 90 000 за сутки не опускается (6–9 из 10 по годам)"
    assert itog_main(y_not, 0.80, 182, -1, "90 000").startswith("🎯 Итог: чаще продолжает расти — через 4 ч ниже, чем сейчас, лишь в 2 из 10;")
    assert "до 96 400 за сутки возвращается (8 из 10 по годам)" in itog_main(y_yes, 0.6, 80, 1, "96 400")
    assert itog_main(y_not, 0.6, 10, 1, "1").startswith("🎯 Итог: случаев мало")


def test_recon_translator_quota_keeps_english_and_rests_a_day():
    from news_watch.panic.recon import Recon
    net = _NewsNet(fh=[_fh(5, "Bitcoin slides", "CoinDesk"), _fh(20, "Crypto market sell-off deepens", "Cointelegraph")])
    net.ru = {"Crypto market sell-off deepens": "QUOTA", "Bitcoin slides": "Биткоин падает"}
    txt = asyncio.run(Recon(net, env=_KEYS, now=lambda: _NOW).block(_TA, "BTC", 1))
    assert "Cointelegraph — Crypto market sell-off deepens (" in txt and "WARNING" not in txt
    assert "CoinDesk — Bitcoin slides (" in txt                          # после «запас кончился» — сутки не переводим
    assert [c[1] for c in net.calls if c[0] == "ru"] == ["Crypto market sell-off deepens"]

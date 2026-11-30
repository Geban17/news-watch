"""Бот паники — тесты на синтетике с известным ответом (без сети)."""
import asyncio
import json
import math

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
                 "💼 Что у нас задето", "Не вижу: служба отделена от боя", "💡 Если открыты лонги — по истории чаще выгоднее",
                 "Решение за тобой", "🎯 Итог: чаще НЕ возвращается к 100 за сутки — так было в 6–9 случаях из 10 (по годам)",
                 "Итог ещё не проверен вперёд"):
        assert part in txt, part


def test_rise_alert_has_no_coin_multipliers(tmp_path):
    p = engine(tmp_path)
    t = T0 + 31 * DAY + 100
    flat(p, T0 + 31 * DAY, t)
    p.btc.put(t, 106.0)
    p.settings["night"] = True
    txt = [a for a in p.on_minute(t) if a.kind == "send"][0].text
    assert "📈 🟢 РЫНОК ЛЕТИТ ВВЕРХ" in txt and "🪙 Монеты" not in txt and "в 8–10 случаях из 10" in txt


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
    assert "У нас открыто" not in txt and S.NOT_SEEN_BOOK not in txt

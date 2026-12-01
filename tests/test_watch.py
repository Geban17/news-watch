"""Порог хода монеты, разговор с Олегом, отказы бирж, «источник перестал читаться», «рынок» одним сообщением."""
from __future__ import annotations

import asyncio
import math
import random
from pathlib import Path

from news_watch import config as C
from news_watch.alerts import Decider
from news_watch.main import Health
from news_watch.net import Net
from news_watch.state import State
from news_watch.tg import ADD, LIST, REMOVE, Dialog
from news_watch.thresholds import ORANGE, RED, check, edges

NOW = 1_794_200_000.0


def _walk(n, sigma, seed=1, vol=1000.0):
    rnd = random.Random(seed)
    c, out = 100.0, []
    for _ in range(n):
        c *= math.exp(rnd.gauss(0, sigma))
        out.append(c)
    return out, [vol] * n


def test_edges_follow_the_coin_own_range():
    """Спокойная монета (σ 0.3 % на 15 мин) и бешеная (σ 3 %): край нормы у бешеной во много раз шире."""
    calm = edges(*_walk(2880, 0.003))
    wild = edges(*_walk(2880, 0.03, seed=2))
    assert calm[60].down >= -0.08 and wild[60].down < 3 * calm[60].down
    assert calm[15].down <= math.log(0.98)                      # не мельче 2 %
    assert all(e.up > 0 > e.down for e in calm.values()) and not calm[60].young


def test_young_coin_has_temporary_floor_and_too_short_is_none():
    e = edges(*_walk(200, 0.001))
    assert e[60].young and e[60].down <= math.log(1 - C.YOUNG_FLOOR) + 1e-12
    assert edges(*_walk(50, 0.01)) is None                      # меньше суток — «не посчитан», а не ноль


def _live(drop, minutes, vol_x):
    c = [100.0] * 241
    v = [1000.0 / 15] * 241                                     # обычный объём: 1000 за 15 мин
    for i in range(minutes):
        c[-minutes + i] = 100.0 * (1 + drop * (i + 1) / minutes)
        v[-minutes + i] = 1000.0 / 15 * vol_x
    return c, v


def test_move_levels_red_orange_and_quiet():
    e = edges(*_walk(2880, 0.004))
    d60 = math.exp(e[60].down) - 1                              # край нормы за час, напр. −3 %
    assert check(e, *_live(d60 * 1.7, 60, 1)).level == RED      # далеко за краем — 🔴 и без объёма
    m = check(e, *_live(d60 * 1.15, 60, 4))
    assert m.level == ORANGE and m.minutes == 60 and m.vol_x >= 3
    assert check(e, *_live(d60 * 1.15, 60, 1)) is None          # за краем, но объём обычный — молчим
    assert check(e, *_live(d60 * 0.5, 60, 10)) is None          # в норме — молчим


def test_market_wide_is_one_message(tmp_path):
    st = State(tmp_path, now=lambda: NOW)
    dec = Decider(st, now=lambda: NOW)
    e = edges(*_walk(2880, 0.004))
    mv = check(e, *_live(math.exp(e[60].down * 1.7) - 1, 60, 1))
    acts = dec.on_moves({t: (mv, "Binance") for t in ("ADA", "SOL", "XRP")})
    assert len(acts) == 1 and acts[0].text.startswith(f"{RED} рынок: резкий ход у 3 монет")
    assert dec.on_moves({"ADA": (mv, "Binance")}) == []          # пауза по монете
    one = Decider(State(tmp_path / "x", now=lambda: NOW), now=lambda: NOW).on_moves({"MX": (mv, "MEXC")})
    assert len(one) == 1 and one[0].text.startswith(f"{RED} MX — падение") and "(MEXC)" in one[0].text


class _St:
    def __init__(self):
        self.coins, self.saved = {}, 0

    def save_coins(self):
        self.saved += 1


def test_dialog_add_list_remove_and_strangers_ignored():
    st = _St()

    async def add(t):
        st.coins[t] = {"venue": "MEXC", "issuer": "MEXC"}
        return f"✅ {t} добавлена"

    d = Dialog(st, add)
    msg = lambda text, chat=42: {"message": {"chat": {"id": chat}, "text": text}}
    run = lambda u: asyncio.run(d.on_update(u, "42"))
    assert run(msg(ADD, chat=7)) == []                          # чужой чат — молчание
    assert run(msg(ADD))[0][0].startswith("Введи тикер")
    assert run(msg("mxusdt")) == [("✅ MX добавлена", None)]
    assert "MX — цена: MEXC, эмитент MEXC" in run(msg(LIST))[0][0]
    kb = run(msg(REMOVE))[0][1]
    assert kb["inline_keyboard"][0][0]["callback_data"] == "rm:MX"
    cb = {"callback_query": {"id": "1", "data": "rm:MX", "message": {"chat": {"id": 42}}}}
    assert run(cb) == [("✅ MX убрана", None)] and st.coins == {} and st.saved == 1
    assert run({"callback_query": {"id": "2", "data": "rm:ADA", "message": {"chat": {"id": 7}}}}) == []


class _Resp:
    def __init__(self, status, body=b"{}"):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def read(self):
        return self.body


class _Session:
    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), []

    def get(self, url, params=None, headers=None):
        self.calls.append(url)
        return _Resp(self.statuses.pop(0))


def test_refusal_mutes_domain_for_30_minutes_and_bybit_is_spaced():
    t = [1000.0]
    slept = []

    async def sleep(s):
        slept.append(s)
        t[0] += s

    s = _Session([403, 200, 200, 200])
    net = Net(s, now=lambda: t[0], sleep=sleep)
    run = asyncio.run
    assert run(net.get("https://api.bitget.com/x")) == (None, "отказ 403")
    assert run(net.get("https://api.bitget.com/x")) == (None, "молчит после отказа") and len(s.calls) == 1
    t[0] += C.MUTE_ON_REFUSAL_S
    assert run(net.get("https://api.bitget.com/x"))[0] == b"{}"
    run(net.get("https://api.bybit.com/a"))
    run(net.get("https://api.bybit.com/b"))
    assert slept and slept[-1] >= 29.9                          # Bybit — не чаще раза в 30 с


def test_source_broken_reported_once_and_recovery_once():
    h = Health()
    assert h.result("FinCEN", False, "пусто при живом ответе") is None
    assert h.result("FinCEN", False, "пусто при живом ответе").startswith("🛠 FinCEN перестал читаться")
    assert h.result("FinCEN", False, "x") is None
    assert h.result("FinCEN", True) is None                       # один хороший обход — ещё не починка
    assert h.result("FinCEN", True) == "🛠 FinCEN снова читается"
    assert h.result("FinCEN", True) is None


def test_flapping_source_does_not_send_a_pack():
    h = Health()
    sent = [h.result("SEC", ok, "ответ 404") for ok in (False, False, True, False, True, False, False, True, False)]
    assert [x for x in sent if x] == ["🛠 SEC перестал читаться (ответ 404) — остальные источники работают"]


def test_broken_survives_restart(tmp_path):
    st = State(tmp_path)
    h = Health(st.broken, st.save_sent)
    h.result("SEC", False, "ответ 404")
    assert h.result("SEC", False, "ответ 404")
    st2 = State(tmp_path)                                           # перезапуск службы
    h2 = Health(st2.broken, st2.save_sent)
    assert h2.result("SEC", False, "ответ 404") is None and h2.result("SEC", False, "ответ 404") is None
    h2.result("SEC", True)
    assert h2.result("SEC", True) == "🛠 SEC снова читается"
    assert State(tmp_path).broken == set()


def test_down_edge_is_the_coin_own_02_percent_tail():
    """Край нормы — 0.2 % худших часовых ходов самой монеты (когда нижняя граница 2 % / 3σ̂ не мешает)."""
    rnd = random.Random(5)
    c, cl = 100.0, []
    for _ in range(2880):                                        # тяжёлые хвосты: t-распределение
        c *= math.exp(0.01 * rnd.gauss(0, 1) / max(0.2, abs(rnd.gauss(0, 1))) ** 0.5)
        cl.append(c)
    e = edges(cl, [1.0] * len(cl))[60]
    r = [math.log(cl[i] / cl[i - 4]) for i in range(4, len(cl))]
    share = sum(x <= e.down for x in r) / len(r)
    assert 0.001 <= share <= 0.003, share


def test_history_pages_with_both_bounds_like_mexc_needs():
    """MEXC без endTime отдаёт последние 500 свечей (08.11) — каждое окно задаётся с обеих сторон, 30 дней целиком."""
    import json as _j
    from news_watch import prices as P
    now_ms = 1_794_200_000_000
    asked = []

    class _N:
        async def get(self, url, params=None):
            asked.append(params)
            if "endTime" not in params:                       # как MEXC: без конца окна — последние 500
                s = now_ms - 500 * 900_000
            else:
                s = params["startTime"]
            rows = [[s + i * 900_000, "1", "1", "1", "1", "1", 0, "10"] for i in range(500)
                    if s + i * 900_000 <= min(params.get("endTime", now_ms), now_ms)]
            return _j.dumps(rows).encode(), None

    cl, vo = asyncio.run(P.history15(_N(), "MEXC", "MXUSDT", now_ms=now_ms))
    assert len(cl) >= 30 * 96 - 2 and all(p.get("endTime") for p in asked)


# ---- SEC: лента 404 → страница пресс-релизов (10.11) -------------------------------------------------------------
class _Net:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def get(self, url, params=None):
        self.calls.append(url)
        return self.answers.get(url, (None, "ответ 404"))


class _Bot:
    def __init__(self):
        self.sent = []

    async def send(self, text, **kw):
        self.sent.append(text)
        return 1


def _watch(tmp_path, answers):
    from news_watch import config as C
    from news_watch.main import Watch
    st = State(tmp_path)
    st.primed = {s[0]: 0 for s in C.SOURCES}
    w = Watch(_Net(answers), _Bot(), st)
    w.next_due = {s[0]: 1e18 for s in C.SOURCES if s[0] != "SEC"}       # обход только SEC
    return w, st


def test_sec_feed_404_reads_page_first_round_quietly(tmp_path):
    import asyncio
    page = (Path(__file__).parent / "fixtures" / "sec_press_page.html").read_bytes()
    w, st = _watch(tmp_path, {"https://www.sec.gov/newsroom/press-releases": (page, "")})
    asyncio.run(w.sources_round())
    assert "https://www.sec.gov/newsroom/press-releases" in w.net.calls
    assert w.bot.sent == []                                           # первый обход страницы — «видено», не архив Олегу
    assert "SEC · страница" in st.primed
    assert w.health.reported == set()                                 # источник читается (со страницы) — не «сломан»


def test_sec_feed_and_page_down_goes_to_log_once_not_to_oleg(tmp_path, caplog):
    """Олег 01.12: падение одного источника — только журнал (одна строка), Олегу — ничего."""
    import asyncio
    import logging
    w, st = _watch(tmp_path, {})
    with caplog.at_level(logging.WARNING, logger="news_watch"):
        for _ in range(3):
            w.next_due["SEC"] = 0
            asyncio.run(w.sources_round())
    assert w.bot.sent == []
    assert [r.getMessage() for r in caplog.records if "перестал" in r.getMessage()] == [
        "источник: 🛠 SEC перестал читаться (ответ 404) — остальные источники работают"]


# ---- «NewsPanic без шума» (Олег 01.12): Олегу — только «ослеп» > 30 мин и «снова читаются», по одному разу -------------------
def _all_rounds(w, t0, minutes):
    """Настоящие обходы `sources_round` раз в минуту: каждый источник обходится каждый раз, часы двигаются."""
    import asyncio
    from news_watch import config as C
    for m in minutes:
        w.now = lambda m=m: t0 + m * 60
        for s in C.SOURCES:
            w.next_due[s[0]] = 0
        asyncio.run(w.sources_round())


def test_watch_round_brings_blind_to_oleg_once_and_back_once(tmp_path):
    """Контролёр 20:30 (N12): «ослеп» — единственное, что теперь идёт Олегу; доказать через настоящий обход с поддельной сетью."""
    w, st = _watch(tmp_path, {})                                      # сеть: всё 404, запасная страница SEC — тоже
    _all_rounds(w, 1_000_000.0, range(0, 30))
    assert w.bot.sent == []                                           # 29 мин молчания — Олегу ничего
    _all_rounds(w, 1_000_000.0, range(30, 40))
    assert w.bot.sent == ["🛠 ослеп: ни один источник не читается 31 мин"]
    page = (Path(__file__).parent / "fixtures" / "sec_press_page.html").read_bytes()
    w.net.answers["https://www.sec.gov/newsroom/press-releases"] = (page, "")   # SEC ожил (запасная страница)
    _all_rounds(w, 1_000_000.0, range(40, 45))
    assert w.bot.sent == ["🛠 ослеп: ни один источник не читается 31 мин", "🛠 источники снова читаются"]
    assert State(tmp_path).blind["said"] is False


def test_sec_page_reading_is_not_silence(tmp_path):
    """Контролёр 20:30 (N9): удачный запасной адрес — источник читается; остальные лежат 40 мин — это не «ослеп»."""
    page = (Path(__file__).parent / "fixtures" / "sec_press_page.html").read_bytes()
    w, st = _watch(tmp_path, {"https://www.sec.gov/newsroom/press-releases": (page, "")})
    _all_rounds(w, 1_000_000.0, range(0, 40))
    assert not [t for t in w.bot.sent if "ослеп" in t]


def test_one_source_flaps_five_times_zero_messages(tmp_path):
    from news_watch import config as C
    from news_watch.main import Health
    h, names = Health(), [s[0] for s in C.SOURCES]
    assert "DOJ" in names
    sent = []
    for k in range(5):                                         # DOJ 5 раз падает и встаёт (по 2 обхода — до «перестал» в журнале)
        for ok in (False, False, True, True):
            notes = [h.result("DOJ", ok, "пусто при живом ответе")] + [h.result(n, True) for n in names if n != "DOJ"]
            sent.append(h.tick(names, 1000.0 + k * 600))
    assert [x for x in sent if x] == []                       # Олегу — ничего (строки DOJ уходят только в журнал)
    assert h.reported == set()


def test_all_silent_31_min_one_message_then_back_one_message(tmp_path):
    from news_watch import config as C
    from news_watch.main import Health
    st = State(tmp_path)
    h, names = Health(st.broken, st.save_sent, st.blind), [s[0] for s in C.SOURCES]
    out = []
    for m in range(0, 40):                                     # все молчат, обход раз в минуту, 40 мин
        for n in names:
            h.result(n, False, "ответ 503")
        out.append(h.tick(names, 10_000.0 + m * 60))
    said = [x for x in out if x]
    assert said == ["🛠 ослеп: ни один источник не читается 31 мин"]   # ровно один раз, после 30 мин (> 30)
    assert out.index(said[0]) == 31
    assert State(tmp_path).blind["said"] is True              # перезапуск службы не повторит «ослеп»
    h.result(names[0], True)
    assert h.tick(names, 20_000.0) == "🛠 источники снова читаются"
    assert h.tick(names, 20_060.0) is None
    for n in names:                                           # снова все молчат 10 мин — не «ослеп» (меньше 30)
        h.result(n, False, "x")
    assert h.tick(names, 20_120.0) is None and h.tick(names, 20_720.0) is None
    assert State(tmp_path).blind["said"] is False


def test_blind_said_survives_restart_and_unknown_source_is_not_silent(tmp_path):
    from news_watch import config as C
    from news_watch.main import Health
    st = State(tmp_path)
    st.blind["said"] = True
    st.save_sent()
    names = [s[0] for s in C.SOURCES]
    st2 = State(tmp_path)                                      # перезапуск во время слепоты
    h = Health(st2.broken, st2.save_sent, st2.blind)
    for n in names[:-1]:
        h.result(n, False, "x")
    assert h.tick(names, 0.0) is None                          # один источник ещё не обходили — не «все молчат»
    for n in names:
        h.result(n, False, "x")
    assert h.tick(names, 0.0) is None and h.tick(names, 4000.0) is None   # «ослеп» уже сказан — не повторяем
    h.result(names[1], True)
    assert h.tick(names, 4060.0) == "🛠 источники снова читаются"


def test_same_release_from_feed_after_page_is_not_resent():
    from news_watch.alerts import _same
    from news_watch.sources import Item
    a = Item("SEC · страница", "gov", "SEC · страница|u", "t", "https://www.sec.gov/newsroom/press-releases/2026-113-x", None, 1.0)
    b = Item("SEC", "gov", "SEC|guid", "t", "https://www.sec.gov/newsroom/press-releases/2026-113-x", None, 1.0)
    assert _same(a) == _same(b) is not None
    assert _same(Item("CoinDesk", "media", "k", "t", "https://x", None, 1.0)) is None   # у прочих ссылки не сверяются

"""Движок паники: минута за минутой — ходы и рывки, склейка, сообщения, журнал исходов, месячный отчёт. Без сети: цены даёт feed."""
from __future__ import annotations

import datetime as dt
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import numbers as N
from . import recon as R
from . import screens as S
from .db import Journal
from .move import Case, LineWatch, SpeedWatch, usual
from .series import Series, load_file, save_file
from .words import itog, itog_main, itog_side, price


@dataclass
class Action:
    kind: str                  # send | edit
    text: str
    markup: dict | None = None
    aid: int | None = None     # строка журнала, к которой привязать номер сообщения
    message_id: int | None = None
    recon: tuple | None = None # (минута тревоги, линия, сторона) — в тексте строка ожидания разведки


def msk_hour(minute: int) -> int:
    return time.gmtime(minute * 60 + 3 * 3600).tm_hour


def ago(mins: int) -> str:
    """Давность словами: «только что», «12 мин назад», «5 ч назад», «3 дня назад»."""
    def plural(n: int, one: str, few: str, many: str) -> str:
        if n % 10 == 1 and n % 100 != 11:
            return one
        return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
    mins = max(0, mins)
    if mins < 1:
        return "только что"
    if mins < 60:
        return f"{mins} мин назад"
    if mins < 1440:
        return f"{mins // 60} ч назад"
    d = mins // 1440
    return f"{d} {plural(d, 'день', 'дня', 'дней')} назад"


def year_of(minute: int) -> int:
    return dt.datetime.fromtimestamp(minute * 60, dt.timezone.utc).year


class Panic:
    def __init__(self, folder: Path, test: bool = True, now=time.time):
        self.folder, self.test, self.now = folder, test, now
        folder.mkdir(parents=True, exist_ok=True)
        s = load_file(folder / "panic_series.json")
        self.btc: Series = s.get("BTC", Series())
        self.idx: Series = s.get("IDX", Series())
        self.coins: dict[str, Series] = {}
        self.journal = Journal(folder / "panic.db")
        self.watch = {"BTC": LineWatch("BTC"), "IDX": LineWatch("IDX")}
        self.speed = SpeedWatch()
        self.sig: dict = {}
        st = self._load_state()
        self.settings = st.get("settings", {"main": True, "speed": True, "night": True})
        self.pause_until = st.get("pause_until", 0)
        self.episodes: dict = {}                       # сторона → эпизод хода (живой)
        self.last_speed_t = st.get("last_speed_t", -10**12)
        self.month_done = st.get("month_done", "")
        self.status = "не вижу: история не загружена"   # «не вижу» вместо «спокойно», пока нет данных
        self.idx_level = st.get("idx_level")
        self.processed = 0                              # последняя посчитанная минута

    # ---------------- состояние
    def _load_state(self) -> dict:
        try:
            return json.loads((self.folder / "panic_state.json").read_text())
        except FileNotFoundError:
            return {}

    def save(self) -> None:
        tmp = self.folder / "panic_state.tmp"
        tmp.write_text(json.dumps({"settings": self.settings, "pause_until": self.pause_until, "last_speed_t": self.last_speed_t,
                                   "month_done": self.month_done, "idx_level": self.idx_level}))
        tmp.replace(self.folder / "panic_state.json")
        save_file(self.folder / "panic_series.json", {"BTC": self.btc, "IDX": self.idx})

    def line(self, name: str) -> Series:
        return self.btc if name == "BTC" else self.idx

    # ---------------- числа «по истории + свои случаи»
    def stats(self, key: str, hist: dict) -> dict:
        out = {}
        for h in (15, 60, 240):
            hh = hist["h"][h]
            lv = self.journal.live_counts(key, h)
            n = hh["n"] + lv["n"]
            out[h] = {"n": n, "cont": (hh["cont"] * hh["n"] + lv["cont"]) / n, "ret": (hh["ret"] * hh["n"] + lv["ret"]) / n,
                      "up": (hh["up"] * hh["n"] + lv["up"]) / n, "bad": hh["bad"]}
        return out

    def n_hist(self, key: str, hist: dict) -> int:
        return hist["N"] + self.journal.live_counts(key, 15)["n"]

    def years_main(self, key: str, line: str, side: int) -> dict:
        y = {k: v for k, v in N.NOT_BACK[(line, side)].items() if k in N.YEARS}
        for k, v in self.journal.live_years(key, "not_back", 1440).items():
            a, b = y.get(k, (0, 0))
            y[k] = (a + v[0], b + v[1])
        return y

    def years_speed(self, i: int) -> dict:
        r = N.SPEED[i]
        y = {k: (n - b, n) for k, (b, n) in r["back"].items()}          # «не вернулось» — как у хода
        for k, v in self.journal.live_years(f"speed{i}", "not_back", r["h"]).items():
            a, b = y.get(k, (0, 0))
            y[k] = (a + v[0], b + v[1])
        return y

    # ---------------- цены
    def put_btc(self, minute: int, close: float) -> None:
        self.btc.put(minute, close)

    def put_coins(self, minute: int, prices: dict) -> None:
        """Снимок цен 20 монет на минуту → рынок: средний лог-ход монет с прошлого снимка (≥ 15 монет)."""
        rets = []
        for sym in N.INDEX_COINS:
            p = prices.get(sym)
            s = self.coins.setdefault(sym, Series(keep_min=1500))
            prev_t = s.last
            if p and p > 0:
                if prev_t is not None and prev_t < minute:
                    q = s.get(prev_t)
                    if q > 0:
                        rets.append(math.log(p / q))
                s.put(minute, p)
        if self.idx_level is None:
            self.idx_level = 1.0
        if len(rets) >= N.INDEX_MIN_COINS:
            self.idx_level *= math.exp(sum(rets) / len(rets))
            self.idx.put(minute, self.idx_level)

    def sigma(self, line: str, minute: int) -> dict:
        day = minute // 1440
        k = (line, day)
        if k not in self.sig:
            s = self.line(line)
            self.sig = {kk: v for kk, v in self.sig.items() if kk[1] >= day - 1}
            self.sig[k] = {w: usual(s, day, w) for w in N.WINDOWS}
        return self.sig[k]

    # ---------------- минута
    def on_minute(self, t: int) -> list[Action]:
        acts: list[Action] = []
        for ln in ("BTC", "IDX"):
            s = self.line(ln)
            new, _closed = self.watch[ln].step(s, t, self.sigma(ln, t))
            for c in new:
                acts += self._main(c, t)
            for j in self.speed.step(ln, s, t):
                acts += self._speed(j, t)
        acts += self._episodes(t)
        self._outcomes(t)
        acts += self._month(t)
        return acts

    def _gate(self, kind: str, t: int, main: bool) -> str:
        if not self.settings["main" if main else "speed"]:
            return "off"
        if self.pause_until > t * 60:
            return "pause"
        if msk_hour(t) < 8 and not self.settings["night"]:
            return "night"
        day0 = (t * 60 + 3 * 3600) // 86400 * 86400 - 3 * 3600
        n = self.journal.con.execute("SELECT COUNT(*) FROM alerts WHERE sent='sent' AND t>=?", (day0 // 60,)).fetchone()[0]
        return "limit" if n >= N.DAY_LIMIT else "sent"

    def _main_view(self, ep: dict, t: int) -> dict:
        c: Case = ep["lead"]
        key = f"{c.line}{c.side:+d}"
        hist = N.HIST_MAIN[(c.line, c.side)]
        s = self.line(c.line)
        now_p = s.get(t) if s.get(t) > 0 else c.price
        other_ln = "IDX" if c.line == "BTC" else "BTC"
        o = self.line(other_ln)
        om = (o.get(t) / o.get(c.t - c.w) - 1) if o.get(t) > 0 and o.get(c.t - c.w) > 0 else None
        sp = (now_p / s.get(t - 5) - 1) if s.get(t - 5) > 0 else None
        coins = None
        if c.line == "BTC":
            mv = [(cs.get(t) / cs.get(c.t - c.w) - 1) for cs in self.coins.values() if cs.get(t) > 0 and cs.get(c.t - c.w) > 0]
            if len(mv) >= N.INDEX_MIN_COINS:
                k = sum(1 for m in mv if (m < 0 if c.side > 0 else m > 0))
                coins = (k, len(mv), sum(mv) / len(mv))
        years = {y: n for y, n in hist["by_year"].items() if y in N.YEARS}
        st = self.stats(key, hist)
        return dict(lead=c, other=ep.get("other"), now_price=now_p, stats=st, n_hist=self.n_hist(key, hist),
                    freq=(min(years.values()), max(years.values())), bad=N.BAD[(c.line, c.side)], fresh=S.fresh_line(hist["by_year"].get(2026, 0) + self.journal.live_years(key, "not_back", 1440).get(2026, (0, 0))[1]),
                    coins=coins, speed5=sp, other_move=om, itog=itog_main(self.years_main(key, c.line, c.side), st[240]["up"], st[240]["n"], c.side, price(c.ref)),
                    said=itog_side(self.years_main(key, c.line, c.side)), up=st[240]["up"], steps=ep.get("steps", []),
                    end=ep.get("end"), test=self.test, recon=ep.get("recon"))

    def _late(self, t: int) -> str | None:
        """Минута посчитана позже своего срока (дочитана после паузы сбора) → «случилось в ЧЧ:ММ»."""
        now_closed = int(self.now() // 60) - 1
        return f"Случилось в {S.msk(t)} — в паузе сбора, узнал в {S.msk(now_closed + 1)}" if t < now_closed else None

    def _main(self, c: Case, t: int) -> list[Action]:
        key = f"{c.line}{c.side:+d}"
        ep = self.episodes.get(c.side)
        if ep is not None:                              # склейка: случай любой линии, пока жив прежний, нового сообщения не даёт
            ep["other"] = c
            v = self._main_view(ep, t)
            self.journal.add(kind="main", key=key, t=c.t, line=c.line, side=c.side, w=c.w, h=1440, ref=c.ref, price=c.price,
                             said=v["said"], itog=v["itog"], sent="glued")
            return [Action("edit", S.main_alert(v), S.ALERT_KB, message_id=ep["msg_id"])] if ep.get("msg_id") else []
        ep = {"lead": c, "lines": {c.line}, "steps": [], "ext": (c.move, c.t), "t": c.t}
        self.episodes[c.side] = ep
        v = self._main_view(ep, t)
        gate = self._gate("main", t, True)
        aid = self.journal.add(kind="main", key=key, t=c.t, line=c.line, side=c.side, w=c.w, h=1440, ref=c.ref, price=c.price,
                               said=v["said"], itog=v["itog"], sent=gate)
        ep["aid"] = aid
        if gate == "sent":
            v["late"], v["recon"] = self._late(t), R.WAIT_LINE
            return [Action("send", S.main_alert(v), S.ALERT_KB, aid=aid, recon=(c.t, c.line, c.side))]
        if gate == "pause":
            return [Action("send", S.pause_line(c, c.price), None, aid=None)]
        return []

    def _speed(self, j, t: int) -> list[Action]:
        i = N.SPEED.index(j.rule)
        key = f"speed{i}"
        hist = N.HIST_SPEED[i]
        st = self.stats(key, hist)
        years = self.years_speed(i)
        r = j.rule
        what = f"за {'час' if r['h'] == 60 else '4 часа'}"
        it = itog(years, f"НЕ возвращается к цене начала рывка {what}", f"возвращается к цене начала рывка {what}")
        said = itog_side(years)
        glued = self.episodes.get(r["side"]) is not None or t < self.last_speed_t + N.SPEED_COOLDOWN
        gate = "glued" if glued else self._gate("speed", t, False)
        if gate == "pause":
            gate = "pause"                              # ⚡ на паузе не шлём вовсе
        aid = self.journal.add(kind="speed", key=key, t=t, line=r["line"], side=r["side"], w=r["w"], h=r["h"], ref=j.start,
                               price=j.price, said=said, itog=it, sent=gate)
        if gate != "sent":
            return []
        self.last_speed_t = t
        o = self.line("IDX" if r["line"] == "BTC" else "BTC")
        om = (o.get(t) / o.get(t - r["w"]) - 1) if o.get(t) > 0 and o.get(t - r["w"]) > 0 else None
        yrs = {y: n for y, n in hist["by_year"].items() if y in N.YEARS}
        view = dict(rule=r, t=t, start=j.start, price=j.price, other_move=om, stats=st, n_hist=self.n_hist(key, hist),
                    freq=(min(yrs.values()), max(yrs.values())), base=r["base"], itog=it, up=st[r["h"]]["up"], test=self.test,
                    late=self._late(t), recon=R.WAIT_LINE)
        return [Action("send", S.speed_alert(view), S.ALERT_KB, aid=aid, recon=(t, r["line"], r["side"]))]

    def _episodes(self, t: int) -> list[Action]:
        acts = []
        for side, ep in list(self.episodes.items()):
            c: Case = ep["lead"]
            s = self.line(c.line)
            p = s.get(t)
            if p > 0:
                d = p / c.ref - 1
                if (side > 0 and d < ep["ext"][0]) or (side < 0 and d > ep["ext"][0]):
                    ep["ext"] = (d, t)
                for step in N.STEPS:
                    if abs(d) >= step and step not in [x for x, _ in ep["steps"]] and (d < 0 if side > 0 else d > 0):
                        ep["steps"].append((step, t))
                        if ep.get("msg_id"):
                            acts.append(Action("edit", S.main_alert(self._main_view(ep, t)), S.ALERT_KB, message_id=ep["msg_id"]))
            alive = any(side in self.watch[ln].active for ln in ("BTC", "IDX"))
            if not alive:
                back = p > 0 and ((p >= c.ref) if side > 0 else (p <= c.ref))
                ep["end"] = {"t": t, "extreme": ep["ext"][0], "ext_t": ep["ext"][1], "back": back, "expired": t >= c.t + 1441}
                if ep.get("msg_id"):
                    acts.append(Action("edit", S.main_alert(self._main_view(ep, t)), None, message_id=ep["msg_id"]))
                del self.episodes[side]
        return acts

    def set_recon(self, aid: int | None, block: str) -> None:
        """Блок разведки — в эпизод: дополнения и «отбой» правят сообщение, не теряя его."""
        for ep in self.episodes.values():
            if aid is not None and ep.get("aid") == aid:
                ep["recon"] = block

    def bound(self, aid: int | None, message_id: int) -> None:
        if aid is None:
            return
        self.journal.set(aid, msg_id=message_id)
        for ep in self.episodes.values():
            if ep.get("aid") == aid:
                ep["msg_id"] = message_id

    def _outcomes(self, t: int) -> None:
        for r in self.journal.pending():
            s = self.line(r["line"])
            upd = {}
            hs = (15, 60, 240, 1440) if r["kind"] == "main" else (15, 60, 240)
            for h in hs:
                if r[f"o{h}"] is not None or t < r["t"] + h:
                    continue
                vals = [s.get(x) for x in range(r["t"] + 1, r["t"] + h + 1)]
                vals = [v for v in vals if v > 0]
                if not vals:
                    upd[f"o{h}"] = json.dumps({"cont": 0, "ret": 0, "up": 0, "further": None, "none": 1})
                    continue
                end = vals[-1]
                side = r["side"]
                ret = (max(vals) >= r["ref"]) if side > 0 else (min(vals) <= r["ref"])
                further = -side * (end / r["price"] - 1) * 100
                upd[f"o{h}"] = json.dumps({"cont": int(further > 0), "ret": int(ret), "up": int(end > r["price"]),
                                           "further": round(further, 3)})
            if upd:
                last = all((upd.get(f"o{h}") or r[f"o{h}"]) is not None for h in hs)
                self.journal.set(r["id"], **upd, done=int(last))

    def _month(self, t: int) -> list[Action]:
        """1-го числа в 10:00 по Москве — «был прав в X из Y» за прошлый месяц (без тестовых примеров)."""
        m = time.gmtime(t * 60 + 3 * 3600)
        tag = f"{m.tm_year}-{m.tm_mon:02d}"
        if m.tm_mday != 1 or m.tm_hour < 10 or self.month_done == tag:
            return []
        self.month_done = tag
        first = dt.datetime(m.tm_year, m.tm_mon, 1, tzinfo=dt.timezone(dt.timedelta(hours=3)))
        prev = (first - dt.timedelta(days=1)).replace(day=1)
        right, total = self.journal.month(int(prev.timestamp()) // 60, int(first.timestamp()) // 60)
        name = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"][prev.month - 1]
        if total == 0:
            txt = f"📒 Бот паники за {name}: тревог с итогом «чаще вернётся / не вернётся» не было — проверять нечего"
        else:
            txt = f"📒 Бот паники за {name}: строка «🎯 Итог» была права в {right} из {total}"
        return [Action("send", txt)]

    def replay_quiet(self, t_to: int) -> None:
        """После рестарта: молча прогнать последние сутки (без сообщений и журнала) — живые случаи и ⚡-паузы восстановлены,
        уже сообщённое не повторяется; живой эпизод находит своё сообщение по журналу."""
        for m in range(t_to - 1500, t_to + 1):
            for ln in ("BTC", "IDX"):
                self.watch[ln].step(self.line(ln), m, self.sigma(ln, m))
                self.speed.step(ln, self.line(ln), m)
        for side in (1, -1):
            for ln in ("BTC", "IDX"):
                c = self.watch[ln].active.get(side)
                if c is None or side in self.episodes:
                    continue
                r = self.journal.con.execute("SELECT id, msg_id FROM alerts WHERE kind='main' AND key=? AND t=?",
                                             (f"{ln}{side:+d}", c.t)).fetchone()
                self.episodes[side] = {"lead": c, "lines": {ln}, "steps": [], "ext": (c.move, c.t), "t": c.t,
                                       "aid": r["id"] if r else None, "msg_id": r["msg_id"] if r else None}
        self.processed = t_to

    # ---------------- экраны по кнопкам
    @staticmethod
    def _at(s: Series, m: int, back: int = 5) -> tuple[int | None, float]:
        """Последнее число на минуте m или до back минут раньше: в тихие минуты (:00–:02, :15–:17, …) и до сбора текущей
        минуты своего числа нет — берётся ближайшее прежнее, а не «нет данных»."""
        for x in range(m, m - back - 1, -1):
            v = s.get(x)
            if v > 0:
                return x, v
        return None, math.nan

    @classmethod
    def _move(cls, s: Series, t: int, m: int) -> float | None:
        """Ход ряда за m минут к последнему числу на минуте t (доля, −0.05 = −5 %); нет чисел — None."""
        tz, z = cls._at(s, t)
        if tz is None:
            return None
        _, a = cls._at(s, tz - m)
        return z / a - 1 if a > 0 else None

    def market_data(self, t: int) -> dict:
        """«Рынок сейчас» числами для полосы снимка (Олег 01.12): те же расчёты, что экран market_now, без сети."""
        last = self.btc.last
        if last is None or t - last > 5:
            state, word, note = "blind", "не вижу", self.status
        elif self.episodes.get(1):
            state, word, note = "down", "валится", "идёт ход вниз — тревога"
        elif self.episodes.get(-1):
            state, word, note = "up", "летит вверх", "идёт ход вверх — тревога"
        else:
            state, word, note = "calm", "спокойно", "тревог нет"

        def pc(s, m):
            r = self._move(s, t, m)
            return None if r is None else round(r * 100, 2)
        _, p = self._at(self.btc, t)
        return {"state": state, "word": word, "note": note, "ts_ms": int(self.now() * 1000),
                "btc": {"px": round(p, 2) if p > 0 else None, "h1": pc(self.btc, 60), "d1": pc(self.btc, 1440)},
                "mkt": {"h1": pc(self.idx, 60), "d1": pc(self.idx, 1440)},
                "stk": None,
                "thr": {"btc": 5, "mdn": 7.5, "mup": 6.5},
                "extra": {"oil": None, "gas": None, "last": self.last_alert_words(t),
                          "scan": S.msk(self.processed) if self.processed else None}}

    def last_alert_words(self, t: int) -> str:
        rows = self.journal.last(1)
        if not rows:
            return "пока не было"
        r = rows[0]
        what = "⚡ рывок" if r["kind"] == "speed" else ("📉 вниз" if r["side"] > 0 else "📈 вверх")
        who = "биткоин" if r["line"] == "BTC" else "рынок"
        return f"{what}, {who} {S.pct(r['price'] / r['ref'] - 1)} · {ago(t - r['t'])}"

    def write_market(self, t: int) -> None:
        """Атомарно (tmp → replace) market_now.json в папке состояния — его читает снимок dash-snapshot."""
        tmp = self.folder / "market_now.tmp"
        tmp.write_text(json.dumps(self.market_data(t), ensure_ascii=False))
        tmp.replace(self.folder / "market_now.json")

    def market_now(self, t: int) -> str:
        b, ix = self.btc, self.idx
        last = b.last
        if last is None or t - last > 5:
            head = f"Крипта: не вижу ({self.status})"
        elif self.episodes.get(1):
            head = "Крипта: 🔴 валится"
        elif self.episodes.get(-1):
            head = "Крипта: 🟢 летит вверх"
        else:
            head = "Крипта: 🟢 спокойно"

        def mv(s, m):
            r = self._move(s, t, m)
            return "нет данных" if r is None else S.pct(r)
        _, p = self._at(b, t)
        lines = [f"📊 Рынок сейчас · {S.msk(t)} по Москве", "", head,
                 f"Биткоин: {price(p) if p > 0 else 'нет данных'} · за час {mv(b, 60)}, за сутки {mv(b, 1440)}",
                 f"Рынок (20 монет без биткоина): за час {mv(ix, 60)}, за сутки {mv(ix, 1440)}",
                 "Пороги: ход от 5 % — биткоин ±5 %, рынок −7.5 % / +6.5 %; ⚡ рынок ±1.5 % за минуту, биткоин ±2 % за 5 минут",
                 "",
                 f"Данные свежие: {'минуту назад' if last is not None and t - last <= 1 else ('нет' if last is None else f'{t - last} мин назад')}"]
        if self.pause_until > t * 60:
            lines.append(f"⏸ Пауза до {S.msk(int(self.pause_until // 60))}")
        return "\n".join(lines)

    def last_alerts(self) -> str:
        rows = self.journal.last(5)
        if not rows:
            return "🔔 Последние тревоги\nПока не было."
        out = ["🔔 Последние тревоги"]
        why = {"sent": "прислано", "pause": "на паузе — одной строкой", "night": "ночью — только в журнал", "off": "выключено — в журнал",
               "limit": "сверх 6 в сутки — в журнал", "glued": "то же падение — дополнено", "test": "пример"}
        for r in rows:
            d = time.strftime("%d.%m %H:%M", time.gmtime(r["t"] * 60 + 3 * 3600))
            kind = "⚡" if r["kind"] == "speed" else ("📉" if r["side"] > 0 else "📈")
            mv = S.pct(r["price"] / r["ref"] - 1)
            o = r["o1440"] if r["kind"] == "main" else r[f"o{r['h']}"]
            res = ""
            if o:
                res = " · исход: " + ("вернулось" if json.loads(o)["ret"] else "не вернулось")
            out.append(f"• {d} {kind} {'биткоин' if r['line'] == 'BTC' else 'рынок'} {mv} — {why.get(r['sent'], r['sent'])}{res}")
        return "\n".join(out)

    def sample(self, t: int) -> str:
        """🧪 пример тревоги: ход выдуманный, числа истории — настоящие."""
        c = Case("BTC", 1, t, 60, 96400.0, 91390.0, 6.0)
        ep = {"lead": c, "steps": [], "t": t}
        v = self._main_view(ep, t)
        v.update(now_price=91390.0, other_move=-0.064, speed5=-0.011, coins=(17, 20, -0.064), test=True, recon=R.WAIT_LINE)
        return "🧪 ПРИМЕР — не настоящая тревога (ход выдуман, числа истории настоящие)\n\n" + S.main_alert(v)

    def on_button(self, data: str, t: int) -> list[tuple[str, dict | None]]:
        if data.startswith("pz:"):
            arg = data[3:]
            if arg == "0":
                self.pause_until = 0
                self.save()
                return [("▶️ Пауза снята", None)]
            if arg == "am":
                m = time.gmtime(t * 60 + 3 * 3600)
                until = (t * 60 + 3 * 3600) // 86400 * 86400 - 3 * 3600 + 8 * 3600
                if m.tm_hour >= 8:
                    until += 86400
            else:
                until = t * 60 + int(arg) * 3600
            self.pause_until = until
            self.save()
            return [(f"⏸ Пауза до {S.msk(int(until // 60))}. Сама снимется.", None)]
        if data.startswith("set:"):
            k = data[4:]
            if k in self.settings:
                self.settings[k] = not self.settings[k]
                self.save()
            return [(S.SETTINGS_TEXT, S.settings_kb(self.settings))]
        if data == "upd":
            return [(self.market_now(t), None)]
        return []

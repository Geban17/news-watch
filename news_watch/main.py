"""Новостной сторож: цикл раз в минуту + разговор с Олегом. Запуск: python -m news_watch.main"""
from __future__ import annotations

import asyncio
import logging
import time

from . import config as C
from . import prices as P
from .alerts import Action, Decider
from .forward import ForwardLog
from .net import Net
from .sources import ParseError, parse
from .state import State
from .tg import Bot, Dialog, updates_offset
from .thresholds import edges as make_edges, check

log = logging.getLogger("news_watch")


class Health:
    """Здоровье источников (правило 21: не смог ≠ пусто).
    Один источник: «перестал читаться» — после BROKEN_AFTER плохих обходов подряд, «снова читается» — после стольких же хороших
    (мигание не даёт пачки); `result` возвращает строку, и с 01.12 она идёт ТОЛЬКО В ЖУРНАЛ (Олег: «DOJ перестал / снова читается»
    — шум). Олегу — только `tick`: «ослеп: ни один источник не читается N мин» (все молчат дольше BLIND_AFTER_S подряд) и
    «источники снова читаются» — по одному разу. «Уже сказано» (сломанные, ослеп) живёт в состоянии — перезапуск не повторяет."""

    def __init__(self, broken: set | None = None, save=lambda: None, blind: dict | None = None):
        self.bad: dict[str, int] = {}
        self.good: dict[str, int] = {}
        self.reported: set[str] = broken if broken is not None else set()
        self.save = save
        self.last_ok: dict[str, bool] = {}                          # последний обход каждого источника
        self.blind = blind if blind is not None else {"said": False}  # «ослеп» уже сказано (из состояния)
        self.blind_since: float | None = None                       # с какого обхода молчат все

    def tick(self, names: list[str], now: float) -> str | None:
        """После обхода: все источники молчат > BLIND_AFTER_S подряд → «ослеп» (один раз); «ослеп» был сказан и хоть один
        снова читается → «источники снова читаются» (один раз). Источник ещё не обходили — не «молчит» (не знаю ≠ молчит)."""
        all_bad = bool(names) and all(self.last_ok.get(n) is False for n in names)
        if all_bad:
            if self.blind_since is None:
                self.blind_since = now
            if not self.blind["said"] and now - self.blind_since > C.BLIND_AFTER_S:
                self.blind["said"] = True
                self.save()
                return f"🛠 ослеп: ни один источник не читается {int((now - self.blind_since) // 60)} мин"
            return None
        self.blind_since = None
        if self.blind["said"] and any(self.last_ok.get(n) for n in names):
            self.blind["said"] = False
            self.save()
            return "🛠 источники снова читаются"
        return None

    def result(self, name: str, ok: bool, why: str = "", via: str = "") -> str | None:
        self.last_ok[name] = ok
        if ok:
            self.bad.pop(name, None)
            if name not in self.reported:
                return None
            self.good[name] = self.good.get(name, 0) + 1
            if self.good[name] < C.BROKEN_AFTER:
                return None
            self.reported.discard(name)
            self.good.pop(name, None)
            self.save()
            return f"🛠 {name} снова читается" + (f" ({via})" if via else "")
        self.good.pop(name, None)
        self.bad[name] = self.bad.get(name, 0) + 1
        if self.bad[name] >= C.BROKEN_AFTER and name not in self.reported:
            self.reported.add(name)
            self.save()
            return f"🛠 {name} перестал читаться ({why}) — остальные источники работают"
        return None


class Watch:
    def __init__(self, net: Net, bot: Bot, state: State, now=time.time):
        self.net, self.bot, self.st, self.now = net, bot, state, now
        self.dec = Decider(state, now)
        self.health = Health(state.broken, state.save_sent, state.blind)
        self.next_due: dict[str, float] = {}
        self.edges: dict[str, dict] = {}
        self.edges_ts: dict[str, float] = {}
        self.forward = ForwardLog(state.folder / "exchange_events.json", now)

    async def add_coin(self, t: str) -> str:
        venue = await P.pick_venue(self.net, t)
        issuer = C.ISSUERS.get(t, (None,))[0]
        self.st.coins[t] = {"venue": venue[0] if venue else None, "symbol": venue[1] if venue else None,
                            "issuer": issuer}
        self.st.save_coins()
        parts = [f"✅ {t} добавлена"]
        parts.append(f"цена: {venue[0]}" if venue else "цена не отслеживается (нет на Binance и MEXC)")
        if issuer:
            parts.append(f"эмитент: {issuer}")
        if venue:
            await self.refresh_edges(t)
            e = self.edges.get(t, {}).get(60)
            parts.append(f"норма за 1 ч — до {(2.718281828 ** e.down - 1) * 100:+.1f} %" if e
                         else "порог хода не посчитан (истории нет)")
            if e and e.young:
                parts.append("порог временный: истории меньше 7 дней")
        return " · ".join(parts)

    async def refresh_edges(self, t: str) -> None:
        c = self.st.coins.get(t) or {}
        if not c.get("venue"):
            return
        h = await P.history15(self.net, c["venue"], c["symbol"])
        self.edges_ts[t] = self.now()
        e = make_edges(*h) if h else None
        if e:
            self.edges[t] = e
        else:
            self.edges.pop(t, None)

    async def do(self, actions: list[Action]) -> None:
        for a in actions:
            try:
                if a.kind == "send":
                    mid = await self.bot.send(a.text)
                    if a.event:
                        self.dec.bound(a.event, mid)
                else:
                    await self.bot.edit(a.message_id, a.text)
            except Exception as e:
                log.warning("telegram: %s", e)

    async def sources_round(self) -> None:
        now = self.now()
        for src in C.SOURCES:
            name, _kind, _parser, url, period, _w = src
            if self.next_due.get(name, 0) > now:
                continue
            self.next_due[name] = now + period
            raw, err = await self.net.get(url)
            items = None
            if raw is not None:
                try:
                    items = parse(src, raw)
                except (ParseError, ValueError, KeyError, TypeError) as e:
                    items, err = None, f"не разобрался: {type(e).__name__}"
                err = err or ("пусто при живом ответе" if not items else "")
            if items:
                note = self.health.result(name, True)
                await self.do(self.dec.on_items(name, items))
            elif name in C.FALLBACKS and (fb := await self.fallback(src)):
                log.warning("%s: основной адрес — %s; читаю запасной", name, err)
                note = self.health.result(name, True, via="со страницы: основная лента не отвечает")
                await self.do(self.dec.on_items(fb[0][0], fb[1]))
            else:
                note = self.health.result(name, False, err)
            if note:                                                # один источник — только журнал (Олег 01.12)
                log.warning("источник: %s", note)
        note = self.health.tick([s[0] for s in C.SOURCES], now)
        if note:
            await self.do([Action("send", note)])

    async def fallback(self, src: tuple):
        """Запасной адрес: (источник «… · страница», пункты) или None. Своё имя — первый обход без отправки (архив)."""
        name, kind, _p, _u, period, w = src
        parser, url = C.FALLBACKS[name]
        raw, _err = await self.net.get(url)
        if raw is None:
            return None
        fsrc = (f"{name} · страница", kind, parser, url, period, w)
        try:
            items = parse(fsrc, raw)
        except (ParseError, ValueError, KeyError, TypeError):
            return None
        return (fsrc, items) if items else None

    async def prices_round(self) -> None:
        now = self.now()
        moves = {}
        for t, c in sorted(self.st.coins.items()):
            if not c.get("venue"):
                continue
            if t not in self.edges and now - self.edges_ts.get(t, 0) >= 3600 or now - self.edges_ts.get(t, 0) >= 86400:
                await self.refresh_edges(t)
            if t not in self.edges:
                continue
            live = await P.live1m(self.net, c["venue"], c["symbol"])
            if live is None:
                continue
            m = check(self.edges[t], *live)
            if m:
                moves[t] = (m, c["venue"])
        if moves:
            await self.do(self.dec.on_moves(moves))

    async def forward_round(self) -> None:
        """🔴 о бирже → строка в файл проверки вперёд; дописать цены через 1 / 3 / 7 дней."""
        while self.dec.exchange_events:
            ev = self.dec.exchange_events.pop(0)
            self.forward.add(ev, await P.last_price(self.net, ev["token"]), await P.last_price(self.net, "BTC"))
        for row, field in self.forward.due():
            self.forward.fill(row, field, await P.last_price(self.net, row["token"]), await P.last_price(self.net, "BTC"))

    async def round(self) -> None:
        if C.quiet_minute(time.gmtime(self.now()).tm_min):
            return
        await self.sources_round()
        await self.forward_round()
        await self.prices_round()
        self.st.save_sent()


async def tg_loop(bot: Bot, dialog: Dialog) -> None:
    offset = 0
    while True:
        try:
            ups = await bot.call("getUpdates", offset=offset, timeout=25, allowed_updates=["message", "callback_query"])
        except Exception as e:
            log.warning("getUpdates: %s", e)
            await asyncio.sleep(10)
            continue
        offset = updates_offset(ups, offset)
        for u in ups:
            try:
                for text, markup in await dialog.on_update(u, bot.chat_id):
                    await bot.send(text, markup)
                if u.get("callback_query"):
                    await bot.call("answerCallbackQuery", callback_query_id=u["callback_query"]["id"])
            except Exception as e:
                log.warning("диалог: %s", e)


async def watch_loop(w: Watch) -> None:
    while True:
        try:
            await w.round()
        except Exception as e:
            log.warning("оборот: %s", e)
        await asyncio.sleep(60 - time.time() % 60 + 5)


async def amain() -> None:
    import aiohttp
    import os
    from .panic.engine import Panic
    from .panic.feed import Feed
    from .panic.loop import panic_loop
    from .panic.recon import Recon
    if not C.TG_TOKEN or not C.TG_CHAT_ID:
        raise SystemExit("нет NEWS_TG_TOKEN / NEWS_TG_CHAT_ID — bin/set_token")
    st = State()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        net, bot = Net(s), Bot(s, C.TG_TOKEN, C.TG_CHAT_ID)
        w = Watch(net, bot, st)
        panic = Panic(C.STATE_DIR, test=os.environ.get("NEWS_PANIC_TEST", "1") == "1") if os.environ.get("NEWS_PANIC", "1") == "1" else None
        recon = Recon(net) if panic is not None else None
        loops = [tg_loop(bot, Dialog(st, w.add_coin, panic, recon=recon)), watch_loop(w)]
        if panic is not None:
            loops.append(panic_loop(panic, Feed(net), bot, C.quiet_minute, recon=recon))
        await asyncio.gather(*loops)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(amain())

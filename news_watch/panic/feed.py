"""Цены для паники через сетевой слой NewsPanic (его паузы, отказы, «не смог ≠ пусто»). Binance USDⓈ-M — как в проверке.

Каждую минуту — 2 запроса: свечи биткоина (последние 5 минут) и цены всех бумаг одним запросом (20 монет рынка из него).
В минуты скана боя (config.quiet_minute) — ни одного; пропущенные минуты биткоина дочитываются свечами, рынок — со следующего снимка.
Старт: ряды из state/panic_series.json (засев — файлом с Мака, scripts/panic_seed.py); дыра ≤ 48 ч дочитывается свечами
(биткоин ≤ 2 запроса, рынок ≤ 2 на монету); больше 48 ч — «не вижу: нужен файл с Мака».
"""
from __future__ import annotations

import json
import time

from . import numbers as N

BASE = "https://fapi.binance.com"
GAP_MAX_MIN = 48 * 60
PAUSE_FILL_MAX = 60              # рынок дочитывается свечами монет, если пропущено ≤ 60 минут (больше — ход от снимка)


def parse_klines(raw: bytes) -> list[tuple[int, float]]:
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError(f"не свечи: {str(rows)[:80]}")
    return [(int(r[0]) // 60_000, float(r[4])) for r in rows]


def parse_prices(raw: bytes) -> dict[str, float]:
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError(f"не цены: {str(rows)[:80]}")
    want = set(N.INDEX_COINS)
    return {r["symbol"]: float(r["price"]) for r in rows if r.get("symbol") in want}


class Feed:
    def __init__(self, net, now=time.time):
        self.net, self.now = net, now

    async def klines(self, sym: str, start_min: int, end_min: int) -> list[tuple[int, float]] | None:
        out, cur = [], start_min
        while cur <= end_min:
            raw, _err = await self.net.get(f"{BASE}/fapi/v1/klines", {"symbol": sym, "interval": "1m", "startTime": cur * 60_000,
                                                                      "endTime": end_min * 60_000, "limit": 1500})
            if raw is None:
                return None
            rows = parse_klines(raw)
            if not rows:
                break
            out += rows
            cur = rows[-1][0] + 1
            if len(rows) < 1500:
                break
        return out

    async def warm(self, eng) -> str | None:
        """Дочитать дыру после рестарта. → None или причина «не вижу» словами."""
        closed = int(self.now() // 60) - 1
        last_b = eng.btc.last
        if last_b is None or eng.btc.span_days() < N.USUAL_MIN_DAYS:
            eng.status = "не вижу: истории меньше 30 суток — нужен файл с Мака (scripts/panic_seed.py)"
            return eng.status
        if closed - last_b > GAP_MAX_MIN:
            eng.status = f"не вижу: дыра {round((closed - last_b) / 60)} ч — больше 48 ч, нужен файл с Мака"
            return eng.status
        rows = await self.klines("BTCUSDT", last_b + 1, closed)
        if rows is None:
            eng.status = "не вижу: биржа не ответила при старте"
            return eng.status
        for m, c in rows:
            if m <= closed:
                eng.put_btc(m, c)
        last_i = eng.idx.last
        if last_i is not None and closed - last_i <= GAP_MAX_MIN and closed > last_i:
            eng.idx_level = eng.idx.get(last_i)
            got = {}
            for sym in N.INDEX_COINS:
                r = await self.klines(sym, last_i, closed)
                if r:
                    got[sym] = dict(r)
            for m in range(last_i, closed + 1):
                eng.put_coins(m, {s: d[m] for s, d in got.items() if m in d})
        eng.status = "вижу"
        return None

    async def tick(self, eng) -> list[int]:
        """Одна минута: свечи биткоина + снимок цен. → закрытые минуты, которые пора считать.

        После паузы сбора (тихие минуты боя или сбой) — дочитка пропущенных минут свечами: биткоин — одним запросом с последней
        минуты, рынок — по запросу на монету (≤ PAUSE_FILL_MAX минут). Правила тревоги потом проходят по каждой дочитанной минуте
        (loop.round_once), тревога приходит с пометкой «случилось в ЧЧ:ММ»."""
        now_min = int(self.now() // 60)
        closed = now_min - 1
        last_b = eng.btc.last
        if last_b is not None and 4 < closed - last_b <= GAP_MAX_MIN:
            rows, err = await self.klines("BTCUSDT", last_b + 1, closed), "нет ответа"
            raw = b"" if rows is not None else None
        else:
            raw, err = await self.net.get(f"{BASE}/fapi/v1/klines", {"symbol": "BTCUSDT", "interval": "1m", "limit": 5})
            rows = parse_klines(raw) if raw is not None else None
        if rows is None:
            eng.status = f"не вижу: биткоин — {err}"
        else:
            for m, c in rows:
                if m <= closed:
                    eng.put_btc(m, c)
        last_i = eng.idx.last
        if last_i is not None and 2 <= closed - last_i <= PAUSE_FILL_MAX:
            got = {}
            for sym in N.INDEX_COINS:
                r = await self.klines(sym, last_i + 1, closed)
                if r:
                    got[sym] = dict(r)
            if got:
                for m in range(last_i + 1, closed + 1):
                    eng.put_coins(m, {s: d[m] for s, d in got.items() if m in d})
                raw = b""
            else:
                raw, err = None, "свечи монет не пришли"
                eng.status = f"не вижу: цены монет — {err}"
        else:
            raw, err = await self.net.get(f"{BASE}/fapi/v1/ticker/price")
            if raw is None:
                eng.status = f"не вижу: цены монет — {err}"
            else:
                eng.put_coins(closed, parse_prices(raw))
        if raw is not None and rows is not None:
            eng.status = "вижу"
        return [closed]

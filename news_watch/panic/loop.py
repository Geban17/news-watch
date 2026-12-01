"""Паника — отдельная задача внутри процесса NewsPanic «с забором»: её ошибка не роняет новости, а новости — её.
Сломалась — Олегу одна строка «паника: не вижу», починилась — одна строка «снова вижу»."""
from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("news_watch.panic")


async def do(eng, bot, acts, recon=None) -> None:
    from .recon import fill
    for a in acts:
        try:
            if a.kind == "send":
                text = a.text
                if a.recon is not None:
                    text, block = await fill(text, recon, *a.recon)
                    if block:
                        eng.set_recon(a.aid, block)
                mid = await bot.send(text, a.markup)
                eng.bound(a.aid, mid)
            else:
                await bot.edit(a.message_id, a.text, a.markup)
        except Exception as e:                    # noqa: BLE001 — сбой Telegram не останавливает расчёт
            log.warning("паника, telegram: %s", e)


class Fence:
    def __init__(self, bot):
        self.bot, self.broken = bot, False

    async def fail(self, why: str) -> None:
        log.warning("паника: %s", why)
        if not self.broken:
            self.broken = True
            try:
                await self.bot.send(f"🛟 Паника: не вижу ({why}) — новости работают")
            except Exception:                     # noqa: BLE001
                pass

    async def ok(self) -> None:
        if self.broken:
            self.broken = False
            try:
                await self.bot.send("🛟 Паника: снова вижу")
            except Exception:                     # noqa: BLE001
                pass


async def round_once(eng, feed, bot, fence: Fence, quiet, recon=None) -> None:
    """Один оборот: сбор (кроме тихих минут) → расчёт → действия (ошибка — в забор); затем — файл «рынок сейчас» для
    снимка, и в тихую минуту тоже. Сбой записи файла — только строка в журнал: Олегу не пишем, расчёт не трогаем."""
    try:
        await _round(eng, feed, bot, fence, quiet, recon)
    finally:
        try:
            eng.write_market(int(eng.now() // 60))
        except Exception as e:                    # noqa: BLE001
            log.warning("паника, market_now.json: %s", e)


async def _round(eng, feed, bot, fence: Fence, quiet, recon=None) -> None:
    try:
        now_min = int(eng.now() // 60)
        if quiet(now_min % 60):
            return
        for m in await feed.tick(eng):
            if m <= eng.processed:
                continue
            for mm in range(eng.processed + 1 if eng.processed else m, m + 1):
                await do(eng, bot, eng.on_minute(mm), recon)
            eng.processed = m
        if now_min % 10 == 0:
            eng.save()
        await fence.ok()
    except Exception as e:                        # noqa: BLE001
        await fence.fail(f"ошибка расчёта: {type(e).__name__}")


async def panic_loop(eng, feed, bot, quiet, sleep=asyncio.sleep, recon=None) -> None:
    fence = Fence(bot)
    try:
        why = await feed.warm(eng)
        if why:
            await fence.fail(why)
        eng.replay_quiet(int(eng.now() // 60) - 1)
    except Exception as e:                        # noqa: BLE001
        await fence.fail(f"старт: {type(e).__name__}")
    while True:
        await round_once(eng, feed, bot, fence, quiet, recon)
        await sleep(60 - time.time() % 60 + 5)

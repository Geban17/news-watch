"""🔎 Разведка в тревоге (макет Fable v1, блок «Почему»; Олег 30.11): 2–3 свежих заголовка — что пишут о крипте рядом с движением.

Только по событию (тревога ушла или 🧪 тест), не опросом. Finnhub (новости крипты, бесплатно 60 запросов в минуту) — первым;
меньше двух свежих — Tavily (поиск новостей, бесплатно 1000 запросов в месяц). Тревог не больше 6 в сутки — до пределов далеко.
Наружу — только общий вопрос про биткоин / рынок, ничего о наших позициях. Ключи — из окружения службы
(FINNHUB_API_KEY, TAVILY_API_KEY); нет ключа — источник пропущен. Отказ по частоте (403 / 418 / 429) — источник молчит сутки.
Связь заголовка с движением не проверяется — бот только показывает, что пишут, и раньше ли тревоги это появилось.
Заголовки — машинным переводом на русский (MyMemory, бесплатно без ключа ~5000 знаков в сутки; Олег 30.11 15:51): не перевелось —
остаётся английский, тревога не ждёт.
"""
from __future__ import annotations

import asyncio
import email.utils
import html
import json
import os
import re
import time
from urllib.parse import urlparse

FRESH_MIN = 180                 # заголовки не старше 3 ч до тревоги
SHOW = 3
TITLE_MAX = 110
WAIT_S = 15                     # дольше — тревога уходит без разведки, строка «не ответили»
OFF_S = 86400
WAIT_LINE = "🔎 Разведка: ищу, что пишут новости…"
HEAD = "🔎 Разведка — что пишут новости (связь с движением не проверена)"
KEYWORDS = re.compile(r"bitcoin|btc|crypto market|crypto|sell-?off|liquidat|crash|plunge|tumble|slide|drop|rally|surge|soar|jump|"
                      r"fed|rate|etf|sec|tariff|hack|exploit", re.I)

FINNHUB = "https://finnhub.io/api/v1/news"
TAVILY = "https://api.tavily.com/search"
MYMEMORY = "https://api.mymemory.translated.net/get"


def _cut(s: str) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= TITLE_MAX else s[:TITLE_MAX - 1].rstrip() + "…"


def parse_finnhub(raw: bytes) -> list[tuple[int, str, str]]:
    """→ [(минута, источник, заголовок)]."""
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError(f"не новости: {str(rows)[:80]}")
    out = []
    for r in rows:
        if isinstance(r, dict) and r.get("headline") and isinstance(r.get("datetime"), (int, float)) and r["datetime"] > 0:
            out.append((int(r["datetime"]) // 60, str(r.get("source") or "?"), str(r["headline"])))
    return out


def parse_tavily(raw: bytes) -> list[tuple[int, str, str]]:
    d = json.loads(raw)
    if not isinstance(d, dict):
        raise ValueError(f"не ответ поиска: {str(d)[:80]}")
    out = []
    for r in d.get("results") or []:
        try:
            m = int(email.utils.parsedate_to_datetime(r["published_date"]).timestamp()) // 60
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        host = (urlparse(r.get("url") or "").hostname or "?").removeprefix("www.")
        if r.get("title"):
            out.append((m, host, str(r["title"])))
    return out


def pick(items: list[tuple[int, str, str]], t_alert: int, now_min: int) -> list[tuple[int, str, str]]:
    """Свежие (от t_alert − 3 ч до сейчас), без повторов; сначала про биткоин / рынок, потом самые новые; показ — по времени."""
    seen, fresh = set(), []
    for m, src, title in items:
        k = title.strip().lower()
        if t_alert - FRESH_MIN <= m <= now_min and k not in seen:
            seen.add(k)
            fresh.append((m, src, title))
    fresh.sort(key=lambda x: (not KEYWORDS.search(x[2]), -x[0]))
    return sorted(fresh[:SHOW], key=lambda x: x[0])


class Recon:
    def __init__(self, net, env=None, now=time.time):
        env = os.environ if env is None else env
        self.net, self.now = net, now
        self.keys = {"finnhub": env.get("FINNHUB_API_KEY") or "", "tavily": env.get("TAVILY_API_KEY") or "", "mymemory": "без ключа"}
        self.off_until: dict[str, float] = {}

    def _live(self, src: str) -> bool:
        return bool(self.keys[src]) and self.now() >= self.off_until.get(src, 0)

    def _refused(self, src: str, err: str | None) -> None:
        if err and (err.startswith("отказ") or err == "молчит после отказа"):
            self.off_until[src] = self.now() + OFF_S

    async def _finnhub(self):
        raw, err = await self.net.get(FINNHUB, {"category": "crypto"}, headers={"X-Finnhub-Token": self.keys["finnhub"]})
        self._refused("finnhub", err)
        return (parse_finnhub(raw), None) if raw is not None else (None, f"Finnhub — {err}")

    async def _tavily(self, line: str, side: int):
        what = "bitcoin price" if line == "BTC" else "crypto market"
        q = f"{what} {'drop sell-off' if side > 0 else 'rally surge'} today why"
        raw, err = await self.net.post_json(TAVILY, {"query": q, "topic": "news", "days": 1, "max_results": 5},
                                            headers={"Authorization": f"Bearer {self.keys['tavily']}"})
        self._refused("tavily", err)
        return (parse_tavily(raw), None) if raw is not None else (None, f"Tavily — {err}")

    async def ru(self, title: str) -> str:
        """Перевод заголовка на русский; любой сбой / исчерпан дневной запас — исходный английский."""
        if not self._live("mymemory"):
            return title
        raw, err = await self.net.get(MYMEMORY, {"q": title, "langpair": "en|ru"})
        self._refused("mymemory", err)
        try:
            d = json.loads(raw) if raw is not None else {}
            txt = html.unescape(str(d["responseData"]["translatedText"] or "")).strip()
        except (ValueError, KeyError, TypeError):
            return title
        if d.get("quotaFinished") or str(d.get("responseStatus")) != "200" or not txt or "MYMEMORY WARNING" in txt.upper():
            if d.get("quotaFinished"):
                self.off_until["mymemory"] = self.now() + OFF_S
            return title
        return txt

    async def block(self, t_alert: int, line: str, side: int) -> str:
        """Готовый блок для тревоги. Никогда не бросает: сбой — строкой словами."""
        try:
            return await asyncio.wait_for(self._block(t_alert, line, side), WAIT_S)
        except asyncio.TimeoutError:
            return f"🔎 Разведка: новости не ответили за {WAIT_S} с"
        except Exception as e:                    # noqa: BLE001 — разведка не роняет тревогу
            return f"🔎 Разведка: сбой ({type(e).__name__})"

    async def _block(self, t_alert: int, line: str, side: int) -> str:
        if not (self.keys["finnhub"] or self.keys["tavily"]):
            return "🔎 Разведка: ключей новостей нет"
        now_min = int(self.now() // 60)
        items, errs = [], []
        if self._live("finnhub"):
            got, err = await self._finnhub()
            items += got or []
            if err:
                errs.append(err)
        if len(pick(items, t_alert, now_min)) < 2 and self._live("tavily"):
            got, err = await self._tavily(line, side)
            items += got or []
            if err:
                errs.append(err)
        shown = pick(items, t_alert, now_min)
        if not shown:
            return ("🔎 Разведка: новости не ответили (" + "; ".join(errs) + ")") if errs else \
                f"🔎 Разведка: свежих новостей за {FRESH_MIN // 60} ч не нашёл"
        lines = [HEAD]
        for m, src, title in shown:
            title = await self.ru(title)
            when = time.strftime("%H:%M", time.gmtime(m * 60 + 3 * 3600))
            lines.append(f"• {when} {src} — {_cut(title)} ({'до тревоги' if m < t_alert else 'после начала'})")
        return "\n".join(lines)


async def fill(text: str, recon: "Recon | None", t_alert: int, line: str, side: int) -> tuple[str, str | None]:
    """Заменить строку ожидания в тексте тревоги блоком разведки. → (текст, блок | None)."""
    if WAIT_LINE not in text:
        return text, None
    block = await recon.block(t_alert, line, side) if recon is not None else "🔎 Разведка: не подключена"
    return text.replace(WAIT_LINE, block), block

"""Засев истории бота паники — ТОЛЬКО на Маке: минутные свечи Binance USDⓈ-M из открытого архива (data.binance.vision, не API),
биткоин и 20 монет рынка за последние 92 суток → state/panic_series.json (кладётся на сервер выкаткой NewsPanic).

    python scripts/panic_seed.py <папка выхода> [--days 92] [--to ГГГГ-ММ-ДД]

До 6 потоков; 403 / 429 / 418 — стоп всего (код 2). Рынок — средний минутный лог-ход монет, у которых есть обе минуты (≥ 15 монет),
как в проверке 1978 и в живом счёте бота.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import io
import math
import sys
import threading
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from news_watch.panic import numbers as N                       # noqa: E402
from news_watch.panic.series import Series, save_file           # noqa: E402

URL = "https://data.binance.vision/data/futures/um/daily/klines/{s}/1m/{s}-1m-{d}.zip"
STOP = threading.Event()


def day_closes(sym: str, d: dt.date) -> dict[int, float] | None:
    if STOP.is_set():
        return None
    import subprocess
    r = subprocess.run(["curl", "-sS", "--max-time", "60", "-o", "-", "-w", "\n%{http_code}", URL.format(s=sym, d=d)], capture_output=True)
    body, _, code = r.stdout.rpartition(b"\n")
    code = code.decode(errors="ignore").strip()
    if code in ("403", "418", "429"):
        STOP.set()
        return None
    if r.returncode != 0 or code != "200" or body[:2] != b"PK":
        return None
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        raw = z.read(z.namelist()[0]).decode()
    out = {}
    for ln in raw.splitlines():
        p = ln.split(",")
        if not p[0].isdigit():
            continue
        t = int(p[0])
        t = t // 1000 if t > 10**14 else t
        out[t // 60_000] = float(p[4])
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--days", type=int, default=92)
    ap.add_argument("--to", default=None)
    a = ap.parse_args()
    last = dt.date.fromisoformat(a.to) if a.to else dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=1)
    days = [last - dt.timedelta(days=k) for k in range(a.days - 1, -1, -1)]
    syms = ("BTCUSDT",) + N.INDEX_COINS
    data: dict[str, dict[int, float]] = {s: {} for s in syms}
    with cf.ThreadPoolExecutor(6) as ex:
        futs = {ex.submit(day_closes, s, d): (s, d) for s in syms for d in days}
        for n, f in enumerate(cf.as_completed(futs), 1):
            r = f.result()
            if r:
                data[futs[f][0]].update(r)
            if n % 200 == 0:
                print(f"  {n} / {len(futs)}", flush=True)
    if STOP.is_set():
        print("отказ архива (403 / 418 / 429) — стоп", flush=True)
        return 2
    if not data["BTCUSDT"]:
        print("биткоин: архив не прочитан — засева нет", flush=True)
        return 1
    m0 = min(data["BTCUSDT"])
    m1 = max(data["BTCUSDT"])
    btc, idx = Series(), Series()
    level, prev = 1.0, {}
    for m in range(m0, m1 + 1):
        if m in data["BTCUSDT"]:
            btc.put(m, data["BTCUSDT"][m])
        rets = []
        for s in N.INDEX_COINS:
            p = data[s].get(m)
            if p and prev.get(s):
                rets.append(math.log(p / prev[s]))
            if p:
                prev[s] = p
        if len(rets) >= N.INDEX_MIN_COINS:
            level *= math.exp(sum(rets) / len(rets))
            idx.put(m, level)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    save_file(out / "panic_series.json", {"BTC": btc, "IDX": idx})
    have = {s: len(v) for s, v in data.items()}
    print(f"засев: {days[0]} → {days[-1]}, биткоин {len(data['BTCUSDT'])} минут, рынок {sum(1 for x in idx.v if x == x)} минут; "
          f"монет без данных: {[s for s, n in have.items() if n == 0]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

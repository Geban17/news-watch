"""Своя база бота паники (state/panic.db): каждая тревога, что она сказала и что было через 15 мин / 1 ч / 4 ч / сутки.
Новые случаи с исходом входят в счёт следующих тревог (к числам проверки — см. numbers.HIST_*). Пороги отсюда не меняются."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,            -- main | speed
  key TEXT NOT NULL,             -- BTC+1 / IDX-1 / speed0 …
  t INTEGER NOT NULL,            -- минута тревоги (мс // 60 000)
  line TEXT NOT NULL, side INTEGER NOT NULL, w INTEGER NOT NULL,
  h INTEGER NOT NULL,            -- срок строки 🎯 в минутах: сутки (ход) / 60–240 (⚡)
  ref REAL NOT NULL,             -- цена начала (ход) / начала рывка (⚡)
  price REAL NOT NULL,           -- цена в минуту тревоги
  said TEXT NOT NULL,            -- что сказала строка 🎯: not_back | back | equal | none
  itog TEXT NOT NULL,            -- сама строка 🎯
  sent TEXT NOT NULL,            -- sent | pause | night | off | limit | glued | test
  msg_id INTEGER,
  o15 TEXT, o60 TEXT, o240 TEXT, o1440 TEXT,  -- {"cont": 0/1, "ret": 0/1, "up": 0/1, "further": %}
  done INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_alerts_key ON alerts(key, t);
"""


class Journal:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)

    def add(self, **f) -> int:
        cols = ",".join(f)
        cur = self.con.execute(f"INSERT INTO alerts ({cols}) VALUES ({','.join('?' * len(f))})", list(f.values()))
        self.con.commit()
        return cur.lastrowid

    def set(self, aid: int, **f) -> None:
        self.con.execute(f"UPDATE alerts SET {','.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), aid])
        self.con.commit()

    def pending(self) -> list:
        return self.con.execute("SELECT * FROM alerts WHERE done=0 ORDER BY t").fetchall()

    def last(self, n: int = 5) -> list:
        return self.con.execute("SELECT * FROM alerts ORDER BY t DESC, id DESC LIMIT ?", (n,)).fetchall()

    def live_counts(self, key: str, h: int) -> dict:
        """Живые случаи с исходом через h: {n, cont, ret, up} (суммы, не доли)."""
        out = {"n": 0, "cont": 0, "ret": 0, "up": 0}
        for r in self.con.execute(f"SELECT o{h} FROM alerts WHERE key=? AND o{h} IS NOT NULL", (key,)):
            o = json.loads(r[0])
            out["n"] += 1
            for k in ("cont", "ret", "up"):
                out[k] += int(o[k])
        return out

    def live_years(self, key: str, field: str, h: int) -> dict:
        """{год: (сбылось field, всего)} по живым случаям (field ∈ not_back | back, исход через h)."""
        import datetime as dt
        out: dict = {}
        for r in self.con.execute(f"SELECT t, o{h} FROM alerts WHERE key=? AND o{h} IS NOT NULL", (key,)):
            y = dt.datetime.fromtimestamp(r[0] * 60, dt.timezone.utc).year
            o = json.loads(r[1])
            hit = (1 - int(o["ret"])) if field == "not_back" else int(o["ret"])
            k, n = out.get(y, (0, 0))
            out[y] = (k + hit, n + 1)
        return out

    def month(self, t_from: int, t_to: int) -> tuple[int, int]:
        """«Был прав в X из Y» за [t_from, t_to): итог «чаще не вернётся / вернётся» против исхода."""
        right = total = 0
        for r in self.con.execute("SELECT h, said, o60, o240, o1440 FROM alerts WHERE t>=? AND t<? AND said IN ('not_back','back')"
                                  " AND sent != 'test'", (t_from, t_to)):
            o = r[f"o{r['h']}"]
            if o is None:
                continue
            ret = int(json.loads(o)["ret"])
            total += 1
            right += int((r["said"] == "back") == bool(ret))
        return right, total

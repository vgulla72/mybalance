"""Quarterly travel rotation and holidays."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import numpy as np

TIMEZONES = {
    "seattle": "America/Los_Angeles",
    "korea": "Asia/Seoul",
    "india": "Asia/Kolkata",
}
BLOCK_DAYS = 91

# Each quarter starts in Seattle and ends abroad, so consecutive stints always
# differ. The most recent quarter ends in Korea (used by the experiment scenarios).
ORDERS = (("seattle", "korea", "seattle", "india"), ("seattle", "india", "seattle", "korea"))

# Fixed-date public holidays (month, day); no meetings on these.
HOLIDAYS = {
    "seattle": {(1, 1), (7, 4), (11, 26), (12, 25)},
    "korea": {(1, 1), (3, 1), (5, 5), (6, 6), (8, 15), (10, 3), (10, 9), (12, 25)},
    "india": {(1, 26), (8, 15), (10, 2), (12, 25)},
}


@dataclass(frozen=True)
class Day:
    date: dt.date
    location: str  # seattle | korea | india | travel
    timezone: str
    home: str  # where the person is (destination on travel days)


def is_holiday(location: str, date: dt.date) -> bool:
    return (date.month, date.day) in HOLIDAYS.get(location, set())


def build_rotation(start: dt.date, end: dt.date, rng: np.random.Generator) -> list[Day]:
    """Quarterly blocks laid out backwards from `end`: ~2 months Seattle (split in
    two stints), ~2 weeks Korea, ~2 weeks India. The first day of each new stint is
    a travel day."""
    n_days = (end - start).days + 1
    n_blocks = -(-n_days // BLOCK_DAYS)
    seq: list[str] = []
    for b in range(n_blocks):  # b = 0 is the most recent block
        order = ORDERS[1] if b % 2 == 0 else ORDERS[0]
        d_korea = 14 + int(rng.integers(-2, 3))
        d_india = 14 + int(rng.integers(-2, 3))
        d_seattle = BLOCK_DAYS - d_korea - d_india
        first = int(round(d_seattle * rng.uniform(0.4, 0.6)))
        lengths = {"korea": d_korea, "india": d_india}
        block: list[str] = []
        seattle_parts = [first, d_seattle - first]
        for loc in order:
            n = seattle_parts.pop(0) if loc == "seattle" else lengths[loc]
            block += [loc] * n
        seq = block + seq
    seq = seq[-n_days:]
    days = []
    for i, loc in enumerate(seq):
        date = start + dt.timedelta(days=i)
        moved = i > 0 and seq[i - 1] != loc
        days.append(Day(date, "travel" if moved else loc, TIMEZONES[loc], loc))
    return days

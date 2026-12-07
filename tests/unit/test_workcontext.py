import datetime as dt
from zoneinfo import ZoneInfo

from mybalance.workcontext import Event, daily_context, localize

KST = ZoneInfo("Asia/Seoul")
SEA, IND, KOR = "America/Los_Angeles", "Asia/Kolkata", "Asia/Seoul"


def kst(y, m, d, h, mi=0):
    return dt.datetime(y, m, d, h, mi, tzinfo=KST)


def ev(start, minutes=60):
    return Event(start, start + dt.timedelta(minutes=minutes))


def test_9am_kst_in_seattle_winter_is_4pm_previous_day():
    le = localize(ev(kst(2026, 1, 13, 9)), {dt.date(2026, 1, 12): SEA, dt.date(2026, 1, 13): SEA})
    assert (le.date, le.start_min) == (dt.date(2026, 1, 12), 16 * 60)


def test_9am_kst_in_seattle_summer_dst_is_5pm_previous_day():
    le = localize(ev(kst(2026, 7, 14, 9)), {dt.date(2026, 7, 13): SEA, dt.date(2026, 7, 14): SEA})
    assert (le.date, le.start_min) == (dt.date(2026, 7, 13), 17 * 60)


def test_9am_kst_in_india_is_5_30am_same_day():
    le = localize(ev(kst(2026, 3, 3, 9)), {dt.date(2026, 3, 3): IND})
    assert (le.date, le.start_min) == (dt.date(2026, 3, 3), 5 * 60 + 30)


def test_9am_kst_in_korea_is_9am():
    le = localize(ev(kst(2026, 3, 3, 9)), {dt.date(2026, 3, 3): KOR})
    assert (le.date, le.start_min) == (dt.date(2026, 3, 3), 9 * 60)


def test_no_location_known_returns_none():
    assert localize(ev(kst(2026, 3, 3, 9)), {}) is None


def test_daily_context_metrics_in_local_time():
    day = dt.date(2026, 1, 12)
    tz = {day: SEA, dt.date(2026, 1, 13): SEA}
    events = [
        ev(kst(2026, 1, 13, 8), 60),  # 15:00-16:00 PST
        ev(kst(2026, 1, 13, 9), 30),  # 16:00-16:30, back to back
        ev(kst(2026, 1, 13, 13), 60),  # 20:00-21:00, outside 8-19
        ev(kst(2026, 1, 13, 16), 60),  # 23:00-24:00, outside
    ]
    c = daily_context(events, tz)[day]
    assert c["meetings_count"] == 4
    assert c["meeting_hours"] == 3.5
    assert c["first_start"] == 15 * 60
    assert c["last_end"] == 1439  # capped at 23:59
    assert c["back_to_back_blocks"] == 1
    assert c["workday_outside_hours"] == 2.0

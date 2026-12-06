"""거래 세션과 가격 조회 (설계 3.1, 8절).

가격 원칙
  price_at(t)   t 이전에 '끝난' 마지막 봉의 종가. 진행 중인 봉은 쓰지 않는다.
  장이 닫혀 있을 때 t의 가격 = 직전 세션의 마지막 가격 → 다음 개장 시각 기준 반응에 갭이 자동으로 포함된다.
  일봉은 수정주가(adj_close)가 아니라 실제 종가(close)를 쓴다. 분봉과 같은 기준이어야 하기 때문이다(누출 점검 L10).
"""
import bisect
import datetime as dt
import os
from zoneinfo import ZoneInfo

from . import common as K
from . import intraday as I


class Session:
    def __init__(self, spec, dates):
        self.kind = spec.get("type", "session")
        self.dates = dates
        self.dset = set(dates)
        if self.kind == "24x7":
            return
        self.tzname = spec["tz"]
        self.tz = ZoneInfo(spec["tz"])
        self.open = spec["open"]
        self.close = spec["close"]
        om = int(self.open[:2]) * 60 + int(self.open[3:])
        cm = int(self.close[:2]) * 60 + int(self.close[3:])
        self.open_min, self.close_min = om, cm
        self.overnight = om >= cm  # 선물·외환: 전날 저녁에 열려 당일 오후에 닫힘

    def trading_day(self, t):
        if self.kind == "24x7":
            return K.utc_day(t)
        lt = dt.datetime.fromtimestamp(t, self.tz)
        d = lt.date()
        if self.overnight and lt.hour * 60 + lt.minute >= self.open_min:
            d += dt.timedelta(days=1)
        return d.isoformat()

    def close_ts(self, day):
        if self.kind == "24x7":
            return K.parse_iso(day) + 86400
        return K.at_local(day, self.close, self.tzname)

    def open_ts(self, day):
        if self.kind == "24x7":
            return K.parse_iso(day)
        d = K.add_days(day, -1) if self.overnight else day
        return K.at_local(d, self.open, self.tzname)

    def is_open(self, t):
        if self.kind == "24x7":
            return True
        d = self.trading_day(t)
        return d in self.dset and self.open_ts(d) <= t < self.close_ts(d)

    def next_open(self, t):
        if self.kind == "24x7":
            return t
        i = bisect.bisect_left(self.dates, self.trading_day(t))
        for d in self.dates[i:i + 15]:
            o = self.open_ts(d)
            if o > t:
                return o
        return None

    def prev_days(self, day, n):
        i = bisect.bisect_left(self.dates, day)
        return self.dates[max(0, i - n):i][::-1]


class Series:
    def __init__(self, name, iv, starts, ends, closes):
        self.name, self.iv = name, iv
        self.starts, self.ends, self.closes = starts, ends, closes

    def __bool__(self):
        return bool(self.ends)

    def covers(self, a, b):
        return bool(self.ends) and self.starts[0] <= a and b <= self.ends[-1]

    def price_at(self, t, after=None):
        """t 이전(포함)에 끝난 마지막 봉의 종가. after 가 주어지면 그 봉이 after 보다 뒤에 끝나야 한다."""
        i = bisect.bisect_right(self.ends, t) - 1
        if i < 0:
            return None
        if after is not None and self.ends[i] <= after:
            return None
        return self.closes[i]

    def open_at(self, t):
        i = bisect.bisect_right(self.ends, t)
        return i < len(self.ends) and self.starts[i] <= t

    def next_start(self, t):
        i = bisect.bisect_right(self.ends, t)
        while i < len(self.starts) and self.starts[i] <= t:
            i += 1
        return self.starts[i] if i < len(self.starts) else None


class Asset:
    def __init__(self, key, spec, sessions):
        self.key, self.spec = key, spec
        self.cls = spec["class"]
        group, sym = spec["daily"].split("/", 1)
        rows = K.read_csv(os.path.join(K.DATA, "prices", group, K.C.safe_name(sym) + ".csv"))
        rows = [r for r in rows if r.get("close")]
        self.daily = {r["date"]: float(r["close"]) for r in rows}
        dates = sorted(self.daily)
        self.session = Session(sessions[spec["session"]], dates)
        self.series = []
        for src, s, iv in spec.get("intraday", []):
            st, en, cl = I.load(src, s, iv)
            if en:
                self.series.append(Series(f"{src}:{s}:{iv}", I.IV[iv], st, en, cl))
        self.series.sort(key=lambda x: x.iv)  # 가는 봉부터

    def daily_close(self, day):
        return self.daily.get(day)

    def last_time(self):
        t = [s.ends[-1] for s in self.series if s]
        if self.session.dates:
            t.append(self.session.close_ts(self.session.dates[-1]))
        return max(t) if t else 0


def load_assets():
    c = K.cfg()
    return {k: Asset(k, v, c["sessions"]) for k, v in c["assets"].items()}

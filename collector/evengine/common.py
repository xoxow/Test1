"""경로, 시각 변환, 설정 읽기. 시각은 모두 UTC 기준 epoch 초(int)로 다룬다(누출 점검 L6)."""
import csv
import datetime as dt
import hashlib
import json
import os
import sys
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
COLLECTOR = os.path.dirname(HERE)
ROOT = os.path.dirname(COLLECTOR)
DATA = os.path.join(ROOT, "data")
EV = os.path.join(DATA, "events")
INTRA = os.path.join(DATA, "intraday")          # 다시 받을 수 없는 분봉(Yahoo): 저장소에 커밋
CACHE = os.path.join(ROOT, ".cache", "intraday")  # 언제든 다시 받을 수 있는 분봉(Binance): 커밋하지 않음
UTC = dt.timezone.utc

if COLLECTOR not in sys.path:
    sys.path.insert(0, COLLECTOR)
import collect as C  # noqa: E402  (HTTP 재시도·CSV 도우미 재사용)

_CFG = None


def cfg():
    global _CFG
    if _CFG is None:
        with open(os.path.join(COLLECTOR, "events_config.json"), encoding="utf-8") as f:
            _CFG = json.load(f)
    return _CFG


def cfg_hash(*keys):
    c = cfg()
    blob = json.dumps({k: c.get(k) for k in keys}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(blob.encode()).hexdigest()[:10]


def iso(ts):
    return dt.datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    s = s.strip().replace("Z", "+00:00")
    if "T" not in s:
        s += "T00:00:00+00:00"
    return int(dt.datetime.fromisoformat(s).timestamp())


def at_local(day, hhmm, tz):
    """'2024-07-11', '08:30', 'America/New_York' → UTC epoch. 서머타임은 zoneinfo가 처리한다."""
    y, m, d = map(int, day.split("-"))
    h, mi = map(int, hhmm.split(":"))
    return int(dt.datetime(y, m, d, h, mi, tzinfo=ZoneInfo(tz)).timestamp())


def utc_day(ts):
    return dt.datetime.fromtimestamp(ts, UTC).date().isoformat()


def add_days(day, n):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def now():
    return int(dt.datetime.now(UTC).timestamp())


def read_csv(path):
    return C.read_csv(path)


def write_csv(path, rows, fields):
    C.write_csv(path, rows, fields)


def read_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    return out


def write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n")
    os.replace(tmp, path)


def fnum(x, nd=4):
    if x is None:
        return ""
    return f"{x:.{nd}f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x)


def log(*a):
    print(*a, flush=True)

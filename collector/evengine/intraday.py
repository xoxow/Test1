"""분봉 수집.

  Binance 5분봉   상장 이후 전체를 언제든 다시 받을 수 있으므로 .cache/ 에만 저장(커밋 안 함)
  Yahoo 5분봉     최근 약 60일만 제공 → 매일 받아 data/intraday/ 에 쌓는다(커밋)
  Yahoo 1시간봉   최근 약 730일만 제공 → 같은 방식으로 쌓는다

파일 형식: start,end,close (epoch 초, UTC). end 는 봉이 끝난 시각이며 정규장 마감 시각을 넘지 않게 자른다.
"""
import os
import time
import urllib.parse

from . import common as K

IV = {"5m": 300, "1h": 3600}
BINANCE_START = {"BTCUSDT": "2017-08-17", "ETHUSDT": "2017-08-17"}


def path_for(src, sym, iv):
    base = K.CACHE if src == "binance" else os.path.join(K.INTRA, src)
    return os.path.join(base, f"{K.C.safe_name(sym)}_{iv}.csv")


def load(src, sym, iv):
    p = path_for(src, sym, iv)
    if not os.path.exists(p):
        return [], [], []
    s, e, c = [], [], []
    with open(p, encoding="utf-8") as f:
        next(f, None)
        for line in f:
            a, b, x = line.rstrip("\n").split(",")
            s.append(int(a))
            e.append(int(b))
            c.append(float(x))
    return s, e, c


def save(src, sym, iv, bars):
    p = path_for(src, sym, iv)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("start,end,close\n")
        for st in sorted(bars):
            en, cl = bars[st]
            f.write(f"{st},{en},{cl:.8g}\n")
    os.replace(tmp, p)


def fetch_binance(sym, iv="5m", max_minutes=20):
    s, e, c = load("binance", sym, iv)
    bars = {a: (b, x) for a, b, x in zip(s, e, c)}
    step = IV[iv]
    start = (s[-1] + step) if s else K.parse_iso(BINANCE_START.get(sym, "2017-08-17"))
    now_ms = int(time.time() * 1000)
    deadline = time.time() + max_minutes * 60
    n0 = len(bars)
    req = 0
    while start * 1000 < now_ms and time.time() < deadline:
        req += 1
        q = urllib.parse.urlencode({"symbol": sym, "interval": iv, "startTime": start * 1000, "limit": 1000})
        k = K.C.http_json(f"https://data-api.binance.vision/api/v3/klines?{q}", tries=4, timeout=30)
        if not k:
            start += 1000 * step
            continue
        for row in k:
            if row[6] >= now_ms:
                continue  # 아직 끝나지 않은 봉
            st = row[0] // 1000
            bars[st] = (st + step, float(row[4]))
        start = k[-1][0] // 1000 + step
        if req % 200 == 0:
            save("binance", sym, iv, bars)
    save("binance", sym, iv, bars)
    K.log(f"  Binance {sym} {iv}: {len(bars)}봉 (+{len(bars) - n0})")
    return len(bars) - n0


def fetch_yahoo(sym, iv, session):
    rng = {"5m": "60d", "1h": "730d"}[iv]
    q = urllib.parse.urlencode({"interval": iv, "range": rng, "includePrePost": "false"})
    j = K.C.http_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{q}", tries=4, timeout=60)
    res = (j.get("chart") or {}).get("result")
    if not res:
        raise RuntimeError(str((j.get("chart") or {}).get("error")))
    res = res[0]
    ts = res.get("timestamp") or []
    closes = res["indicators"]["quote"][0]["close"]
    s, e, c = load("yahoo", sym, iv)
    bars = {a: (b, x) for a, b, x in zip(s, e, c)}
    n0 = len(bars)
    step = IV[iv]
    nowt = K.now()
    tz = session.get("tz")
    for t, x in zip(ts, closes):
        if x is None:
            continue
        en = t + step
        if tz:
            # 봉이 그날 마감 시각(정규장 마감, 선물·외환은 17:00 ET 휴식)을 넘지 않게 자르고, 마감 이후 시작한 0초짜리 봉은 버린다
            day = K.dt.datetime.fromtimestamp(t, K.ZoneInfo(tz)).date().isoformat()
            close = K.at_local(day, session["close"], tz)
            if session["open"] < session["close"] and close <= t < close + 60:
                continue  # 정규장 마감 직후 시작한 0초짜리 봉(Yahoo 종가 기록)
            if t < close < en:
                en = close
        if en > nowt or en <= t:
            continue
        bars[t] = (en, float(x))
    for t in [t for t, (en, _) in bars.items() if en <= t]:
        del bars[t]
    save("yahoo", sym, iv, bars)
    K.log(f"  Yahoo {sym} {iv}: {len(bars)}봉 (+{len(bars) - n0})")
    return len(bars) - n0


def fetch_all(max_minutes=20):
    c = K.cfg()
    fails = []
    for a, spec in c["assets"].items():
        sess = c["sessions"][spec["session"]]
        for src, sym, iv in spec.get("intraday", []):
            try:
                if src == "binance":
                    fetch_binance(sym, iv, max_minutes=max_minutes)
                else:
                    fetch_yahoo(sym, iv, sess)
                    time.sleep(1.0)
            except Exception as ex:  # noqa: BLE001
                fails.append(f"{src}:{sym}:{iv}: {ex}")
                K.log(f"  실패 {src} {sym} {iv}: {ex}")
    return fails


def ensure_daily():
    """이벤트 엔진 대상인데 일봉 파일이 아직 없는 종목(예: ES=F)은 Yahoo 일봉을 받아 둔다."""
    for a, spec in K.cfg()["assets"].items():
        group, sym = spec["daily"].split("/", 1)
        p = os.path.join(K.DATA, "prices", group, K.C.safe_name(sym) + ".csv")
        if os.path.exists(p):
            continue
        try:
            rows = K.C.fetch_yahoo(sym, True)
            K.C.merge_by_date(p, rows, K.C.PRICE_FIELDS + ["adj_close"])
            K.log(f"  일봉 새로 받음 {sym}: {len(rows)}")
        except Exception as ex:  # noqa: BLE001
            K.log(f"  일봉 실패 {sym}: {ex}")

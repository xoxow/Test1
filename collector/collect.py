#!/usr/bin/env python3
"""매일 실행하는 무료 시장 데이터 수집기 (API 키 불필요, 표준 라이브러리만 사용).

수집 대상 (collector/config.json 에서 종목·지표를 바꿀 수 있음)
  prices  일봉 시세   코인=Binance, 미국·지수·환율=Yahoo 차트, 한국=네이버 차트
  macro   거시 지표   FRED (값이 처음 관측된 날짜를 함께 기록해 '발표 시점' 기록을 쌓음)
  news    뉴스 목록   GDELT (주제별 기사 제목·링크·출처)

저장 위치 data/
  prices/<그룹>/<종목>.csv      date,open,high,low,close,volume[,adj_close]
  macro/<ID>.csv                date,value                (현재 최신값)
  macro_vintages/<ID>.csv       date,value,seen_on         (값이 처음 보인 날; 수정되면 새 줄)
  news/<YYYY>/<YYYY-MM-DD>.jsonl 기사 한 줄에 하나 (seendate 기준 날짜별)
  status.json                   마지막 실행 결과

사용법
  python collector/collect.py                 # 전부
  python collector/collect.py --only prices   # 일부만 (prices,macro,news)
처음 실행하면 전체 과거 데이터를 받고, 이후에는 최근 구간만 받아 덮어씁니다.
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
# 주의: Yahoo는 상세한 브라우저 UA 문자열을 오히려 429로 막는다(직접 확인). 짧은 UA를 쓴다.
UA = "Mozilla/5.0"
TODAY = dt.datetime.now(dt.timezone.utc).date().isoformat()


# ---------------------------------------------------------------- 공통
DEAD_HOSTS = {}  # 호스트별 연속 실패 횟수: 3번 연속 실패하면 그 호스트는 이번 실행에서 건너뜀


def http_get(url, tries=4, timeout=60, headers=None, backoff=3):
    """재시도(지수 백오프)를 포함한 GET. 429/5xx/네트워크 오류만 재시도."""
    host = urllib.parse.urlparse(url).netloc
    if DEAD_HOSTS.get(host, 0) >= 3:
        raise RuntimeError(f"{host} 연속 실패로 이번 실행에서는 건너뜀")
    try:
        data = _http_get(url, tries, timeout, headers, backoff)
        DEAD_HOSTS[host] = 0
        return data
    except urllib.error.HTTPError as e:
        if e.code in (429,) or e.code >= 500:
            DEAD_HOSTS[host] = DEAD_HOSTS.get(host, 0) + 1
        raise
    except Exception:
        DEAD_HOSTS[host] = DEAD_HOSTS.get(host, 0) + 1
        raise


def _http_get(url, tries, timeout, headers, backoff):
    last = None
    for i in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
        if i < tries - 1:
            time.sleep(backoff * 2 ** i)
    raise last


def http_json(url, **kw):
    return json.loads(http_get(url, **kw))


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def merge_by_date(path, new_rows, fields):
    """기존 파일과 합치기. 같은 날짜는 새 값으로 덮어씀(수정주가·확정치 반영)."""
    by = {r["date"]: r for r in read_csv(path)}
    before = len(by)
    for r in new_rows:
        by[r["date"]] = {k: r.get(k, "") for k in fields}
    rows = [by[k] for k in sorted(by)]
    write_csv(path, rows, fields)
    return len(rows), len(rows) - before


def num(x):
    if x is None:
        return ""
    s = f"{x:.8f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x)
    return s


def safe_name(sym):
    return re.sub(r"[^A-Za-z0-9._-]", "_", sym)


# ---------------------------------------------------------------- 가격
PRICE_FIELDS = ["date", "open", "high", "low", "close", "volume"]


def fetch_binance(sym, start_ms):
    hosts = ["https://data-api.binance.vision", "https://api.binance.com"]
    now_ms = int(time.time() * 1000)
    rows, err = [], None
    for host in hosts:
        try:
            rows, cur = [], start_ms
            while True:
                q = urllib.parse.urlencode({"symbol": sym, "interval": "1d", "startTime": cur, "limit": 1000})
                k = http_json(f"{host}/api/v3/klines?{q}")
                for c in k:
                    if c[6] >= now_ms:  # 아직 끝나지 않은 오늘 봉은 버림
                        continue
                    d = dt.datetime.fromtimestamp(c[0] / 1000, dt.timezone.utc).date().isoformat()
                    rows.append({"date": d, "open": c[1], "high": c[2], "low": c[3], "close": c[4], "volume": c[5]})
                if len(k) < 1000:
                    return rows
                cur = k[-1][0] + 1
        except Exception as e:  # 지역 차단(451) 등 → 다음 호스트
            err = e
    raise err


def fetch_yahoo(sym, full):
    # range=max 는 데이터를 월봉 수준으로 줄여 돌려주므로 period1/period2 로 기간을 지정한다
    now = int(time.time())
    p1 = 0 if full else now - 100 * 86400
    q = urllib.parse.urlencode({"period1": p1, "period2": now, "interval": "1d",
                                "includeAdjustedClose": "true", "events": "div,split"})
    j = http_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?{q}")
    if j.get("chart", {}).get("error"):
        raise RuntimeError(j["chart"]["error"])
    res = j["chart"]["result"][0]
    off = res["meta"].get("gmtoffset", 0)
    ts = res.get("timestamp") or []
    qd = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or [None] * len(ts)
    out = {}
    for i, t in enumerate(ts):
        if qd["close"][i] is None:
            continue
        d = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date().isoformat()
        out[d] = {"date": d, "open": num(qd["open"][i]), "high": num(qd["high"][i]), "low": num(qd["low"][i]),
                  "close": num(qd["close"][i]), "volume": num(qd["volume"][i]), "adj_close": num(adj[i])}
    return list(out.values())


def fetch_naver(code, full):
    n = 10000 if full else 70
    raw = http_get(f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={n}&requestType=0")
    text = raw.decode("euc-kr", errors="replace")
    rows = []
    for m in re.finditer(r'data="(\d{8})\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^"]*)"', text):
        d, o, h, l, c, v = m.groups()
        if c in ("", "0"):
            continue
        rows.append({"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "open": o, "high": h, "low": l, "close": c, "volume": v})
    if not rows:
        raise RuntimeError("빈 응답 (종목코드 확인)")
    return rows


def collect_prices(cfg, status):
    for group, g in cfg["prices"].items():
        src = g["source"]
        for sym in g["symbols"]:
            path = os.path.join(DATA, "prices", group, safe_name(sym) + ".csv")
            full = not os.path.exists(path)
            key = f"prices/{group}/{sym}"
            try:
                if src == "binance":
                    start = int(dt.datetime(2017, 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
                    if not full:
                        start = int((time.time() - 90 * 86400) * 1000)
                    rows, fields = fetch_binance(sym, start), PRICE_FIELDS
                elif src == "yahoo":
                    rows, fields = fetch_yahoo(sym, full), PRICE_FIELDS + ["adj_close"]
                elif src == "naver":
                    rows, fields = fetch_naver(sym, full), PRICE_FIELDS
                else:
                    raise ValueError(f"알 수 없는 source: {src}")
                total, added = merge_by_date(path, rows, fields)
                last = rows[-1]["date"] if rows else "-"
                status[key] = {"ok": True, "rows": total, "added": added, "last": last}
                print(f"  ok   {key:32s} {total:6d}행 (+{added}) 마지막 {last}")
            except Exception as e:
                status[key] = {"ok": False, "error": repr(e)[:300]}
                print(f"  FAIL {key:32s} {e!r}"[:200])
            time.sleep(0.5)


# ---------------------------------------------------------------- 거시 (FRED)
def collect_macro(cfg, status):
    for sid in cfg["macro"]["series"]:
        key = f"macro/{sid}"
        try:
            raw = http_get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}", tries=3, timeout=45).decode("utf-8")
            rd = csv.reader(io.StringIO(raw))
            next(rd)  # 헤더 (observation_date,<ID>)
            rows = [{"date": r[0], "value": r[1]} for r in rd if len(r) >= 2 and r[1] not in ("", ".")]
            if not rows:
                raise RuntimeError("빈 응답")
            write_csv(os.path.join(DATA, "macro", sid + ".csv"), rows, ["date", "value"])

            # 빈티지: (날짜, 값) 조합이 처음 보인 날을 기록 → 나중에 '그날 알 수 있었던 값'만 쓰는 데 사용
            vpath = os.path.join(DATA, "macro_vintages", sid + ".csv")
            old = read_csv(vpath)
            first_run = not old
            latest = {}
            for r in old:
                latest[r["date"]] = r["value"]
            new = []
            for r in rows:
                if latest.get(r["date"]) != r["value"]:
                    new.append({"date": r["date"], "value": r["value"], "seen_on": "initial" if first_run else TODAY})
            if new:
                write_csv(vpath, old + new, ["date", "value", "seen_on"])
            status[key] = {"ok": True, "rows": len(rows), "new_or_revised": len(new), "last": rows[-1]["date"]}
            print(f"  ok   {key:32s} {len(rows):6d}행 신규/수정 {len(new)} 마지막 {rows[-1]['date']}")
        except Exception as e:
            status[key] = {"ok": False, "error": repr(e)[:300]}
            print(f"  FAIL {key:32s} {e!r}"[:200])
        time.sleep(1)


# ---------------------------------------------------------------- 뉴스 (GDELT)
def collect_news(cfg, status):
    by_day = {}
    for name, query in cfg["news"]["queries"].items():
        key = f"news/{name}"
        try:
            q = urllib.parse.urlencode({"query": query, "mode": "artlist", "format": "json",
                                        "maxrecords": 250, "timespan": "2d", "sort": "datedesc"})
            raw = http_get(f"https://api.gdeltproject.org/api/v2/doc/doc?{q}", tries=3, timeout=90, backoff=20).decode("utf-8", "replace")
            try:
                arts = json.loads(raw).get("articles", [])
            except json.JSONDecodeError:
                raise RuntimeError(raw.strip()[:160])
            for a in arts:
                sd = a.get("seendate", "")  # 20261204T013000Z
                if len(sd) < 8:
                    continue
                day = f"{sd[:4]}-{sd[4:6]}-{sd[6:8]}"
                by_day.setdefault(day, []).append({
                    "seendate": sd, "topic": name, "title": (a.get("title") or "").strip(),
                    "url": a.get("url"), "domain": a.get("domain"),
                    "language": a.get("language"), "country": a.get("sourcecountry")})
            status[key] = {"ok": True, "articles": len(arts)}
            print(f"  ok   {key:32s} {len(arts):6d}건")
        except Exception as e:
            status[key] = {"ok": False, "error": repr(e)[:300]}
            print(f"  FAIL {key:32s} {e!r}"[:200])
        time.sleep(10)  # GDELT 규칙: 5초에 1회 이하 (여유 있게 10초)

    for day, arts in by_day.items():
        path = os.path.join(DATA, "news", day[:4], day + ".jsonl")
        seen, rows = set(), []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    r = json.loads(line)
                    seen.add((r["url"], r["topic"]))
                    rows.append(r)
        for a in arts:
            if (a["url"], a["topic"]) not in seen:
                seen.add((a["url"], a["topic"]))
                rows.append(a)
        rows.sort(key=lambda r: (r["seendate"], r["topic"]))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 실행
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="prices,macro,news")
    args = ap.parse_args()
    with open(os.path.join(ROOT, "collector", "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    parts = [p.strip() for p in args.only.split(",") if p.strip()]
    status = {}
    for p in parts:
        print(f"[{p}]")
        {"prices": collect_prices, "macro": collect_macro, "news": collect_news}[p](cfg, status)

    spath = os.path.join(DATA, "status.json")
    prev = {}
    if os.path.exists(spath):
        with open(spath, encoding="utf-8") as f:
            prev = json.load(f).get("items", {})
    prev.update(status)
    fails = [k for k, v in status.items() if not v["ok"]]
    os.makedirs(DATA, exist_ok=True)
    with open(spath, "w", encoding="utf-8") as f:
        json.dump({"last_run_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                   "failed": fails, "items": dict(sorted(prev.items()))}, f, ensure_ascii=False, indent=1)
    print(f"\n완료: {len(status) - len(fails)}개 성공, {len(fails)}개 실패")
    if fails:
        print("실패:", ", ".join(fails))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()

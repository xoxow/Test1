"""예정 이벤트 일정 (설계 2.1, 2.3).

출처와 시각 품질(time_quality)
  official   공식 일정에 날짜가 있고, 발표 시각도 그 기관의 관행으로 확정적인 경우 (FOMC 2013년~: 14:00 ET)
  practice   공식 날짜 + 당시 관행 시각 (FOMC 2012년 이전: 12:30 또는 14:15 ET)
  detected   우리 수집기가 새 값을 처음 본 날짜 + 지표의 고정 발표 시각 (CPI·고용, 수집 시작 이후만)
  rule       발표 규칙으로 계산한 날짜 (고용보고서·실업수당 청구). 공식 일정으로 확인하지 않았다.
  day        날짜만 확실하고 시각은 모름 (FOMC 비정례 결정). 5분·1시간 반응은 재지 않는다.

BLS 웹사이트(과거 발표일 목록)는 자동 접근을 막고 있어(403, 직접 확인) 과거 CPI 발표일은 아직 없다.
"""
import calendar as cal
import datetime as dt
import os
import re

from . import common as K

MONTHS = {m.lower(): i for i, m in enumerate(cal.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(cal.month_abbr) if m})
FIELDS = ["event_id", "type", "name", "tier", "family", "scheduled_at", "precision", "time_quality", "ref_period",
          "first_value", "source"]
PATH = os.path.join(K.EV, "scheduled.csv")
FOMC_RAW = os.path.join(K.EV, "fomc_dates.csv")

# 2011~2012년 기자회견이 있던 회의는 성명이 12:30 ET에 나왔다(그 외 14:15 ET). 2013년부터 14:00 ET.
PRESS_2011_2012 = {"2011-04-27", "2011-06-22", "2011-11-02", "2012-01-25", "2012-04-25", "2012-06-20",
                   "2012-09-13", "2012-12-12"}


def _last_day(year, month_txt, days_txt):
    """'Apr/May', '30-1' → 회의 마지막 날짜."""
    months = [MONTHS.get(m.strip().lower()) or MONTHS.get(m.strip().lower()[:3]) for m in month_txt.split("/")]
    months = [m for m in months if m]
    nums = [int(x) for x in re.findall(r"\d+", days_txt)]
    if not months or not nums:
        return None
    month = months[-1]
    if len(months) == 1 and len(nums) == 2 and nums[1] < nums[0]:
        month = months[0] % 12 + 1
    year2 = year + 1 if month < months[0] else year
    try:
        return dt.date(year2, month, nums[-1]).isoformat()
    except ValueError:
        return None


def fetch_fomc():
    """연준 공식 FOMC 일정 페이지(최근 몇 년)와 연도별 과거 페이지에서 회의 마지막 날을 읽는다."""
    out = {}
    raw = K.C.http_get("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm", tries=3, timeout=40).decode("utf-8", "replace")
    years = []
    for block in re.split(r"<h4><a id=\"\d+\">", raw)[1:]:
        m = re.match(r"(\d{4}) FOMC Meetings", block)
        if not m:
            continue
        year = int(m.group(1))
        years.append(year)
        for mo, da in re.findall(r'fomc-meeting__month[^"]*"><strong>([^<]+)</strong>.*?fomc-meeting__date[^"]*">([^<]+)<', block, re.S):
            if "notation" in da.lower():
                continue
            day = _last_day(year, mo, da)
            if day:
                out[day] = {"date": day, "unscheduled": "unscheduled" in da.lower(), "sep": "*" in da, "src": "fomccalendars"}
    first_recent = min(years) if years else dt.date.today().year - 4
    for year in range(2010, first_recent):
        try:
            page = K.C.http_get(f"https://www.federalreserve.gov/monetarypolicy/fomchistorical{year}.htm",
                                tries=3, timeout=40).decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            K.log(f"  FOMC {year} 과거 페이지 실패: {e}")
            continue
        for title in re.findall(r"<h5[^>]*>([^<]+)</h5>", page):
            t = " ".join(title.split())
            m = re.match(r"([A-Za-z/]+)\s+([\d\-]+)\s*(\([^)]*\))?\s*(Meeting|Conference Call)?\s*-\s*(\d{4})$", t)
            note = (m.group(3) or "").lower() if m else ""
            if not m or m.group(4) != "Meeting" or "cancel" in note:
                continue  # 화상회의·서면 의결(notation vote)·취소된 회의는 대부분 정책 성명이 없어 제외
            day = _last_day(int(m.group(5)), m.group(1), m.group(2))
            if day:
                out[day] = {"date": day, "unscheduled": "unscheduled" in t.lower(), "sep": False, "src": f"fomchistorical{year}"}
    rows = [{"date": d, "unscheduled": int(v["unscheduled"]), "source": v["src"]} for d, v in sorted(out.items())]
    K.write_csv(FOMC_RAW, rows, ["date", "unscheduled", "source"])
    K.log(f"  FOMC 회의 {len(rows)}건 ({rows[0]['date']} ~ {rows[-1]['date']})")
    return rows


def fomc_events():
    t = K.cfg()["scheduled"]["types"]
    ev = []
    for r in K.read_csv(FOMC_RAW):
        d = r["date"]
        if r["unscheduled"] == "1":
            ev.append(_ev("FOMC_UNSCHED", d, K.parse_iso(d), "day", "day", t, "federalreserve.gov"))
            continue
        if d >= "2013-01-01":
            ts, q = K.at_local(d, "14:00", "America/New_York"), "official"
        elif d >= "2011-01-01" and d in PRESS_2011_2012:
            ts, q = K.at_local(d, "12:30", "America/New_York"), "practice"
        else:
            ts, q = K.at_local(d, "14:15", "America/New_York"), "practice"
        ev.append(_ev("FOMC", d, ts, "minute", q, t, "federalreserve.gov"))
    return ev


def _ev(typ, ref, ts, precision, quality, types, source, value=""):
    s = types[typ]
    return {"event_id": f"{typ}:{K.utc_day(ts)}", "type": typ, "name": s["name"], "tier": s["tier"], "family": s["family"],
            "scheduled_at": K.iso(ts), "precision": precision, "time_quality": quality, "ref_period": ref,
            "first_value": value, "source": source}


def _holiday_thursday(d):
    """실업수당 청구는 목요일 발표. 목요일이 연방 공휴일이면 수요일로 당겨진다(규칙 추정)."""
    if d.month == 11 and 22 <= d.day <= 28:  # 추수감사절(11월 넷째 목요일)
        return True
    return (d.month, d.day) in {(12, 25), (1, 1), (7, 4)}


def rule_claims(start, end):
    t = K.cfg()["scheduled"]["types"]
    d = dt.date.fromisoformat(start)
    d += dt.timedelta(days=(3 - d.weekday()) % 7)
    out = []
    while d.isoformat() <= end:
        rel = d - dt.timedelta(days=1) if _holiday_thursday(d) else d
        ts = K.at_local(rel.isoformat(), t["CLAIMS"]["time"], t["CLAIMS"]["tz"])
        out.append(_ev("CLAIMS", d.isoformat(), ts, "minute", "rule", t, "규칙: 매주 목요일 08:30 ET"))
        d += dt.timedelta(days=7)
    return out


def rule_nfp(start, end):
    """고용보고서: 조사 주간(12일이 든 일~토 주)이 끝난 뒤 세 번째 금요일(규칙 추정).
    실제 일정은 연말·공휴일·정부 폐쇄로 1주 이상 달라지는 달이 있다(예: 2025년 1월 발표는 이 규칙보다 1주 늦었다)."""
    t = K.cfg()["scheduled"]["types"]
    out = []
    y, m = map(int, start[:7].split("-"))
    while f"{y:04d}-{m:02d}" <= end[:7]:
        d12 = dt.date(y, m, 12)
        sat = d12 + dt.timedelta(days=(5 - d12.weekday()) % 7)
        fri = sat + dt.timedelta(days=6) + dt.timedelta(days=14)
        if start <= fri.isoformat() <= end:
            ts = K.at_local(fri.isoformat(), t["NFP"]["time"], t["NFP"]["tz"])
            out.append(_ev("NFP", f"{y:04d}-{m:02d}", ts, "minute", "rule", t, "규칙: 조사 주간 뒤 셋째 금요일 08:30 ET"))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def detected_releases():
    """macro_vintages 에 새 기준월 값이 처음 보인 날 = 발표일 (수집 시작 이후만, 'initial' 은 제외)."""
    t = K.cfg()["scheduled"]["types"]
    out = []
    for typ in ("CPI", "NFP"):
        sid = t[typ]["vintage"]
        rows = K.read_csv(os.path.join(K.DATA, "macro_vintages", sid + ".csv"))
        seen_first = {}
        for r in rows:
            if r["seen_on"] == "initial":
                seen_first.setdefault(r["date"], None)
                continue
            if r["date"] not in seen_first:
                seen_first[r["date"]] = (r["seen_on"], r["value"])
        for ref, v in sorted(seen_first.items()):
            if v is None:
                continue
            ts = K.at_local(v[0], t[typ]["time"], t[typ]["tz"])
            out.append(_ev(typ, ref[:7], ts, "minute", "detected", t, f"수집 감지({sid})", v[1]))
    return out


def build(start="2010-01-01", end=None):
    end = end or K.add_days(K.utc_day(K.now()), 0)
    ev = fomc_events() + rule_claims(start, end)
    det = detected_releases()
    det_nfp = {e["ref_period"] for e in det if e["type"] == "NFP"}
    ev += [e for e in rule_nfp(start, end) if e["ref_period"] not in det_nfp]  # 감지한 발표가 있으면 규칙 추정을 대체
    ev += det
    ev.sort(key=lambda e: (e["scheduled_at"], e["type"]))
    K.write_csv(PATH, ev, FIELDS)
    by = {}
    for e in ev:
        by[(e["type"], e["time_quality"])] = by.get((e["type"], e["time_quality"]), 0) + 1
    K.log("  예정 이벤트 " + ", ".join(f"{a}/{b} {n}" for (a, b), n in sorted(by.items())))
    return ev


def load():
    return K.read_csv(PATH)

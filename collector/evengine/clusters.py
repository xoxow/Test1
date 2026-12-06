"""기사 → 이벤트 (설계 2.2, 2.3).

GDELT 기사
  - seendate(GDELT가 기사를 처음 본 시각) 순서대로 한 건씩 처리한다(온라인 묶기).
    전체를 한 번에 보고 묶으면 나중 기사가 앞 기사의 소속을 바꾸므로 그 자체가 누출이다.
  - 예정 이벤트의 이름(CPI, payrolls, FOMC …)이 제목에 있고 공식 발표 뒤 6시간 안이면 그 예정 이벤트에 붙인다.
  - 나머지는 열린 이벤트(마지막 기사 48시간 이내)와 비교해
      엔티티 자카드 ≥ 0.5 이고 (제목 단어 자카드 ≥ 0.3 또는 같은 수치) 이면 가장 비슷한 이벤트에 붙이고, 아니면 새 이벤트.
  - known_at = 첫 기사 seendate + 15분(GDELT 갱신 주기).
  - 나중에 두 이벤트를 합치는 기능은 아직 구현하지 않았다(설계 2.2-5).

위키백과 당시 판 항목 (collector/pit_news.py 결과)
  - 항목 하나 = 이벤트 하나. 시각은 날짜만 알 수 있다(precision=day).
  - known_at = 다음 날 12:00 UTC (그 판이 확정된 시각).
"""
import glob
import json
import os
import re
import zlib

from . import common as K

STOP = set("""a an the of to in on for and or but with at by from as is are was were be been it its this that these those
after before over under into about amid against new says said say will would could may might has have had not no more
than up down out off how why what who when where which while report reports news update live""".split())
NUM = re.compile(r"\d+(?:[.,]\d+)?\s?%|\$\s?\d+(?:[.,]\d+)?\s?(?:billion|million|trillion|bn|m)?", re.I)
ALIASES = {"CPI": re.compile(r"\bCPI\b|consumer price", re.I),
           "NFP": re.compile(r"payrolls|jobs report|nonfarm|non-farm", re.I),
           "FOMC": re.compile(r"\bFOMC\b|\bFed\b|Federal Reserve|Powell", re.I),
           "CLAIMS": re.compile(r"jobless claims|unemployment claims", re.I)}


def tokens(title):
    words = re.findall(r"[A-Za-z][A-Za-z'&.-]+|[가-힣]{2,}|[一-鿿]{2,}|\d+(?:\.\d+)?", title)
    return {w.lower().strip(".'") for w in words if w.lower() not in STOP and len(w) > 1}


def entities(title):
    """대문자로 시작하는 단어 묶음(라틴 문자) + 한글·한자 단어. 문장 첫 단어는 뺀다."""
    ents = set()
    words = title.split()
    run = []
    for i, w in enumerate(words + ["."]):
        clean = w.strip(",.:;!?\"'()[]")
        if clean and (clean[0].isupper() or clean.isupper()) and i > 0 and clean.lower() not in STOP:
            run.append(clean)
            continue
        if run:
            ents.add(" ".join(run).lower())
            run = []
    ents |= {w for w in re.findall(r"[가-힣]{2,}|[一-鿿]{2,}", title)}
    return ents


def jacc(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def gdelt_articles():
    seen, out = set(), []
    for p in sorted(glob.glob(os.path.join(K.DATA, "news", "*", "*.jsonl"))):
        for a in K.read_jsonl(p):
            if not a.get("title") or a["url"] in seen:
                continue
            seen.add(a["url"])
            try:
                ts = int(K.dt.datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=K.UTC).timestamp())
            except ValueError:
                continue
            out.append({"ts": ts, "title": a["title"], "url": a["url"], "domain": a.get("domain") or "",
                        "topic": a.get("topic") or "", "lang": a.get("language") or ""})
    out.sort(key=lambda x: (x["ts"], x["url"]))
    return out


def cluster_gdelt(scheduled):
    c = K.cfg()["cluster"]
    lag = c["lag_minutes"]["gdelt"] * 60
    open_s = c["open_hours"] * 3600
    sched = sorted((K.parse_iso(e["scheduled_at"]), e["event_id"], e["type"]) for e in scheduled
                   if e["precision"] == "minute")
    attach = {}   # 예정 이벤트 id → 붙은 기사
    events, opened = [], []
    import bisect
    stimes = [s[0] for s in sched]
    for a in gdelt_articles():
        a["tok"], a["ent"], a["num"] = tokens(a["title"]), entities(a["title"]), set(NUM.findall(a["title"]))
        # 1) 예정 이벤트에 붙이기: 공식 시각 이후 6시간 안, 제목에 그 지표 이름
        i = bisect.bisect_right(stimes, a["ts"]) - 1
        hit = None
        while i >= 0 and a["ts"] - stimes[i] <= 6 * 3600:
            if ALIASES.get(sched[i][2].replace("_UNSCHED", ""), re.compile("$^")).search(a["title"]):
                hit = sched[i][1]
                break
            i -= 1
        if hit:
            attach.setdefault(hit, []).append(a)
            continue
        # 2) 열린 비예정 이벤트와 비교
        opened = [e for e in opened if a["ts"] - e["last"] <= open_s]
        best, best_s = None, 0.0
        for e in opened:
            je = max(jacc(a["ent"], m["ent"]) for m in e["m"][-20:])
            jt = max(jacc(a["tok"], m["tok"]) for m in e["m"][-20:])
            same_num = any(a["num"] & m["num"] for m in e["m"][-20:])
            if je >= c["j_ent"] and (jt >= c["j_title"] or same_num) and je + jt > best_s:
                best, best_s = e, je + jt
        if best is None:
            best = {"id": "G%08x" % (zlib.crc32(a["url"].encode()) & 0xFFFFFFFF), "first": a["ts"], "last": a["ts"], "m": []}
            events.append(best)
            opened.append(best)
        best["m"].append(a)
        best["last"] = a["ts"]
    dmin = c["diffusion_minutes"] * 60
    out = []
    for e in events:
        m = e["m"]
        early = [x for x in m if x["ts"] <= e["first"] + lag]  # 점수 시각(known_at)까지 도착한 기사만 사전 신호에 쓴다
        out.append({"id": e["id"], "kind": "gdelt", "first_report_at": K.iso(e["first"]), "known_at": K.iso(e["first"] + lag),
                    "title": m[0]["title"], "url": m[0]["url"], "topic": m[0]["topic"], "lang": m[0]["lang"],
                    "domains_known": sorted({x["domain"] for x in early}),
                    "domains": sorted({x["domain"] for x in m}),
                    "n_articles": len(m), "diffusion": len({x["domain"] for x in m if x["ts"] <= e["first"] + dmin}),
                    "text": " | ".join(x["title"] for x in early[:5]),
                    "titles_all": [x["title"] for x in m[:5]]})
    att = {k: {"n": len(v), "diffusion": len({x["domain"] for x in v if x["ts"] <= v[0]["ts"] + dmin}),
               "first_seen": K.iso(v[0]["ts"]), "titles": [x["title"] for x in v[:3]], "domains": sorted({x["domain"] for x in v})[:20]}
           for k, v in attach.items()}
    K.write_jsonl(os.path.join(K.EV, "gdelt_events.jsonl"), out)
    with open(os.path.join(K.EV, "scheduled_attached.json"), "w", encoding="utf-8") as f:
        json.dump(att, f, ensure_ascii=False, indent=0)
    K.log(f"  GDELT 기사 → 비예정 이벤트 {len(out)}개, 예정 이벤트에 붙은 기사 {sum(v['n'] for v in att.values())}건")
    return out, att


def wiki_items(start="2010-01-01"):
    out = []
    for p in sorted(glob.glob(os.path.join(K.DATA, "pit_news", "items", "*.jsonl"))):
        if os.path.basename(p)[:4] < start[:4]:
            continue
        for r in K.read_jsonl(p):
            if r["date"] < start:
                continue
            out.append(r)
    out.sort(key=lambda r: (r["date"], r.get("order", 0)))
    return out

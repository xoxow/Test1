#!/usr/bin/env python3
"""당시 기준 뉴스 엔진 (point-in-time news engine).

목표: 과거 날짜 D의 뉴스를 '오늘 아는 결과'가 아니라 'D 직후 사람들이 알고 중요하게 여긴 것' 기준으로 모은다.

후견 편향이 들어오는 경로와 이 엔진의 대응
  1. 결과로 고르기 (나중에 중요해진 뉴스만 고름)
       → 선택을 사람이 아니라 '당시 편집자'가 했다: 위키백과 Current events 일별 페이지.
  2. 나중에 고쳐진 기록 (사후 편집, 사후 작성)
       → 그 페이지의 '마감 시각(known_at) 이전 마지막 판'만 읽는다. 마감 뒤에 처음 만들어진 날은 버린다.
  3. 오늘의 키워드로 찾기 ('subprime', 'COVID' 같은 단어를 미리 아는 것)
       → 키워드 필터를 쓰지 않는다. 분류는 그 판에 적힌 편집자의 분류와 사건 묶음을 그대로 쓴다.
  4. 오늘 기준으로 중요도 매기기 (조회수, 나중에 쌓인 링크, 이후 전개, AI의 사후 지식)
       → 점수는 그날 판과 '그 이전' 판들에서만 계산한다(출처 수, 같은 사건 항목 수, 이어지는 사건, 새로움).
  5. 정보 시점 혼동
       → 모든 항목에 known_at(언제부터 알 수 있었나)을 붙인다. 백테스트는 known_at 이후에만 쓴다.

남는 한계: 영어권 위키백과 편집자의 시각, 마감 시각 선택, 2005년 말 이전 페이지는 사후 작성이라 대부분 제외.

저장 (data/pit_news/)
  days.csv            날짜별 상태: ok / created_after_cutoff / missing, 판 번호와 시각
  items/YYYY.jsonl    항목 한 줄에 하나 (당시 판 기준 내용 + 점수)
  daily.csv           날짜별 요약: 항목 수, 경제 항목 수, 주목도 지수
  audit.csv           표본 날짜의 '당시 판 vs 현재 판' 비교 (사후 편집이 얼마나 되는지)

사용법
  python collector/pit_news.py --from 2012-01-01 --to 2026-12-05   # 기간 수집 (이어받기 됨)
  python collector/pit_news.py --daily                              # 최근 며칠 + 밀린 과거 일부
  python collector/pit_news.py --score                              # 점수만 다시 계산
  python collector/pit_news.py --audit 24                           # 표본 24일 사후 편집 감사
"""
import argparse
import csv
import datetime as dt
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "pit_news")
API = "https://en.wikipedia.org/w/api.php"
UA = "pit-news-engine/1.0 (personal research script; python-urllib)"
CUTOFF_HOURS = 36          # 날짜 D 00:00 UTC + 36시간 = D+1 12:00 UTC 를 '알 수 있었던 시점'으로 봄
PAUSE = 1.2                # 위키미디어 권장: 동시 요청 없이 천천히
DAY_FIELDS = ["date", "status", "known_at", "rev_id", "rev_ts", "n_items"]
ECON = re.compile(r"business|econom|financ|market", re.I)


# ---------------------------------------------------------------- 요청
def api(params, tries=6):
    params = {**params, "format": "json", "formatversion": "2", "maxlag": "5"}
    url = API + "?" + urllib.parse.urlencode(params)
    for i in range(tries):
        try:
            headers = {"User-Agent": UA, "Accept-Encoding": "identity"}
            if os.environ.get("WIKIMEDIA_TOKEN"):  # 선택: 개인 API 토큰이 있으면 더 높은 한도
                headers["Authorization"] = "Bearer " + os.environ["WIKIMEDIA_TOKEN"]
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.loads(r.read())
            if j.get("error", {}).get("code") == "maxlag":
                raise urllib.error.URLError("maxlag")
            return j
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504):
                raise
            ra = e.headers.get("Retry-After") if e.headers else None   # 서버가 알려 준 대기 시간을 따른다
            wait = int(ra) + 1 if ra and ra.isdigit() else 30 * (i + 1)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, json.JSONDecodeError):
            wait = 10 * (i + 1)
        print(f"    잠시 대기 {wait}s", flush=True)
        time.sleep(wait)
    raise RuntimeError("위키백과 응답 없음")


def page_title(d):
    return f"Portal:Current events/{d.year} {d.strftime('%B')} {d.day}"


def known_at(d):
    t = dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc) + dt.timedelta(hours=CUTOFF_HOURS)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_revision(d, at=None):
    """마감 시각 at 이전 마지막 판. at=None 이면 현재 판. (없으면 None)"""
    p = {"action": "query", "prop": "revisions", "titles": page_title(d), "rvlimit": "1",
         "rvprop": "ids|timestamp|content", "rvslots": "main"}
    if at:
        p.update({"rvstart": at, "rvdir": "older"})
    j = api(p)
    page = j["query"]["pages"][0]
    if page.get("missing") or not page.get("revisions"):
        return None
    r = page["revisions"][0]
    return {"rev_id": r["revid"], "rev_ts": r["timestamp"], "text": r["slots"]["main"]["content"]}


def page_exists(d):
    j = api({"action": "query", "titles": page_title(d)})
    return not j["query"]["pages"][0].get("missing")


# ---------------------------------------------------------------- 위키 문법 → 항목
LINK = re.compile(r"\[\[([^\[\]|]+)(?:\|([^\[\]]*))?\]\]")
EXT = re.compile(r"\[(https?://[^\s\]]+)\s*([^\]]*)\]")


def strip_templates(s):
    for _ in range(5):
        s2 = re.sub(r"\{\{[^{}]*\}\}", "", s)
        if s2 == s:
            break
        s = s2
    return s


def clean(raw):
    s = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>|<!--.*?-->", "", raw, flags=re.S)
    s = strip_templates(s)
    s = re.sub(r"\[\[(?:File|Image):[^\]]*\]\]", "", s, flags=re.I)
    sources = [(m.group(2).strip(" ()'") or urllib.parse.urlparse(m.group(1)).netloc, m.group(1)) for m in EXT.finditer(s)]
    s = EXT.sub("", s)
    entities = []
    def link(m):
        target = m.group(1).split("#")[0].strip()
        if target and not target.lower().startswith(("category:", "wikt:")):
            entities.append(target)
        return m.group(2) if m.group(2) is not None else m.group(1)
    s = LINK.sub(link, s)
    s = re.sub(r"'{2,}", "", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\s+", " ", s).strip(" :*")
    return s, entities, sources


def parse(text):
    """반환: [{cat, story, text, entities, sources}]  (분류와 사건 묶음은 당시 편집자가 붙인 그대로)"""
    nodes, cat = [], None
    for line in text.splitlines():
        line = line.rstrip()
        m = re.match(r"^\s*'''\s*([^']+?)\s*'''\s*$", line) or re.match(r"^;\s*(.+)$", line)
        if m:
            cat = clean(m.group(1))[0] or cat
            continue
        m = re.match(r"^([:*]+)\s*(.*)$", line)
        if not m or "*" not in m.group(1):
            continue
        body = m.group(2)
        if not body.strip():
            continue
        txt, ents, srcs = clean(body)
        if not txt:
            continue
        nodes.append({"depth": len(m.group(1)), "cat": cat, "text": txt, "entities": ents, "sources": srcs})
    items, stack = [], []
    for i, n in enumerate(nodes):
        while stack and stack[-1]["depth"] >= n["depth"]:
            stack.pop()
        is_leaf = i + 1 >= len(nodes) or nodes[i + 1]["depth"] <= n["depth"]
        if is_leaf:
            story = " > ".join(h["text"][:80] for h in stack) or None
            ents = list(dict.fromkeys(sum((h["entities"] for h in stack), []) + n["entities"]))
            items.append({"cat": n["cat"], "story": story, "text": n["text"][:500], "entities": ents[:25],
                          "sources": n["sources"][:3], "n_src": len(n["sources"])})
        else:
            stack.append(n)
    return items


# ---------------------------------------------------------------- 저장
def read_days():
    path = os.path.join(OUT, "days.csv")
    if not os.path.exists(path):
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {r["date"]: r for r in csv.DictReader(f)}


def write_days(days):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "days.csv")
    with open(path + ".tmp", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, DAY_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(days[k] for k in sorted(days))
    os.replace(path + ".tmp", path)


def load_items(year):
    path = os.path.join(OUT, "items", f"{year}.jsonl")
    if not os.path.exists(path):
        return {}
    by = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            by.setdefault(r["date"], []).append(r)
    return by


def save_items(year, by):
    os.makedirs(os.path.join(OUT, "items"), exist_ok=True)
    path = os.path.join(OUT, "items", f"{year}.jsonl")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        for d in sorted(by):
            for r in by[d]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(path + ".tmp", path)


# ---------------------------------------------------------------- 수집
DEADLINE = None   # --max-minutes: 이 시각이 지나면 저장하고 멈춤 (GitHub 작업 시간 제한 대비)


def collect(start, end, refetch=False, budget=None):
    days = read_days()
    cache, dirty = {}, set()
    d, n_req = start, 0
    t0 = time.time()
    while d <= end:
        key = d.isoformat()
        if budget is not None and n_req >= budget:
            break
        if DEADLINE and time.time() > DEADLINE:
            print("  시간 한도 도달, 저장 후 종료", flush=True)
            break
        if key in days and days[key]["status"] in ("ok", "created_after_cutoff") and not refetch:
            d += dt.timedelta(days=1)
            continue
        cutoff = known_at(d)
        if dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") < cutoff:
            break  # 아직 마감 전인 날은 받지 않는다
        rev = fetch_revision(d, cutoff)
        n_req += 1
        y = d.year
        if y not in cache:
            cache[y] = load_items(y)
        if rev is None:
            exists = page_exists(d)
            n_req += 1
            status = "created_after_cutoff" if exists else "missing"
            days[key] = {"date": key, "status": status, "known_at": cutoff, "rev_id": "", "rev_ts": "", "n_items": 0}
            cache[y].pop(key, None)
        else:
            items = parse(rev["text"])
            for i, it in enumerate(items):
                it.update({"date": key, "known_at": cutoff, "rev_id": rev["rev_id"], "order": i})
            cache[y][key] = items
            days[key] = {"date": key, "status": "ok", "known_at": cutoff, "rev_id": rev["rev_id"],
                         "rev_ts": rev["rev_ts"], "n_items": len(items)}
        dirty.add(y)
        if n_req % 50 == 0:
            for yy in dirty:
                save_items(yy, cache[yy])
            write_days(days)
            dirty.clear()
            rate = n_req / max(time.time() - t0, 1)
            print(f"  {key} 까지 · 요청 {n_req} · {rate:.2f}/s", flush=True)
        time.sleep(PAUSE)
        d += dt.timedelta(days=1)
    for yy in dirty:
        save_items(yy, cache[yy])
    write_days(days)
    return n_req


# ---------------------------------------------------------------- 점수 (그날과 그 이전 정보만 사용)
def score_all():
    days = read_days()
    years = sorted({int(k[:4]) for k in days})
    recent = []          # 직전 7일: (날짜, 사건 묶음 집합, 개체 집합)
    seen_30 = []         # 직전 30일 개체 집합
    daily = []
    for y in years:
        by = load_items(y)
        for key in sorted(by):
            items = by[key]
            stories = {}
            for it in items:
                if it.get("story"):
                    stories[it["story"]] = stories.get(it["story"], 0) + 1
            today = dt.date.fromisoformat(key)
            near = lambda k, n: 0 < (today - dt.date.fromisoformat(k)).days <= n   # 직전 n일 안의 '과거'만
            recent = [r for r in recent if near(r[0], 7)]
            seen_30 = [r for r in seen_30 if near(r[0], 30)]
            past_ents_30 = set().union(*[s for _, s in seen_30]) if seen_30 else set()
            for it in items:
                ents = set(it["entities"])
                story_root = (it.get("story") or "").split(" > ")[0]
                ongoing = sum(1 for _, st, en in recent
                              if (story_root and story_root in st) or len(ents & en) >= 2)
                novelty = (len(ents - past_ents_30) / len(ents)) if ents and seen_30 else None
                size = stories.get(it.get("story"), 1)
                s = math.log1p(it["n_src"]) + 0.6 * math.log1p(size - 1) + 0.8 * ongoing / 7 \
                    + 0.5 * (novelty if novelty is not None else 0.5)
                it.update({"story_size": size, "ongoing_days": ongoing,
                           "novelty": None if novelty is None else round(novelty, 2), "score": round(s, 3),
                           "econ": bool(it.get("cat") and ECON.search(it["cat"])) if it.get("cat") else None})
            # 순위: 한 사건이 상위를 독차지하지 않도록 '사건별 대표 항목'을 먼저 세운다.
            #  사건 점수 = 그 사건 항목 점수의 합, 대표 = 사건 바로 아래(얕은) 항목 중 점수 높은 것
            root = lambda it: (it.get("story") or it["text"][:80]).split(" > ")[0]
            depth = lambda it: (it.get("story") or "").count(" > ")
            groups = {}
            for it in items:
                groups.setdefault(root(it), []).append(it)
            order = sorted(groups.values(), key=lambda g: -sum(i["score"] for i in g))
            for g in order:
                g.sort(key=lambda i: (depth(i), -i["score"], i["order"]))
            ranked, k = [], 0
            while len(ranked) < len(items):
                for g in order:
                    if k < len(g):
                        ranked.append(g[k])
                k += 1
            for rank, it in enumerate(ranked):
                it["rank"] = rank + 1
                it["rank_pct"] = round(1 - rank / max(len(items), 1), 3)
            econ = [it for it in items if it.get("econ")]
            has_cat = any(it.get("cat") for it in items)
            top = ranked[0] if ranked else None
            # 사건(묶음) 단위 중요도: 그날 그 사건에 붙은 항목 점수의 합
            st_score = {}
            for it in items:
                k = (it.get("story") or it["text"][:80]).split(" > ")[0]
                st_score[k] = st_score.get(k, 0) + it["score"]
            top3 = sorted(st_score.items(), key=lambda kv: -kv[1])[:3]
            daily.append({"date": key, "known_at": items[0]["known_at"] if items else "",
                          "n_items": len(items), "n_stories": len(stories),
                          "n_econ": len(econ) if has_cat else "",
                          "econ_attention": round(sum(i["score"] for i in econ), 3) if has_cat else "",
                          "attention": round(sum(i["score"] for i in items), 3),
                          "top_stories": " | ".join(k[:90] for k, _ in top3)})
            # 이 날의 정보를 '이후 날짜'의 비교 기준에 추가 (자기 자신·미래는 쓰지 않음)
            recent.append((key, {(it.get("story") or "").split(" > ")[0] for it in items if it.get("story")},
                           set().union(*[set(it["entities"]) for it in items]) if items else set()))
            recent = recent[-7:]
            seen_30.append((key, set().union(*[set(it["entities"]) for it in items]) if items else set()))
            seen_30 = seen_30[-30:]
        save_items(y, by)
    path = os.path.join(OUT, "daily.csv")
    fields = ["date", "known_at", "n_items", "n_stories", "n_econ", "econ_attention", "attention", "top_stories"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fields, lineterminator="\n")
        w.writeheader()
        w.writerows(daily)
    print(f"  점수 계산: {len(daily)}일")


# ---------------------------------------------------------------- 사후 편집 감사
def audit(n, seed=7):
    days = [k for k, v in read_days().items() if v["status"] == "ok"]
    if not days:
        return
    random.Random(seed + len(days)).shuffle(days)
    path = os.path.join(OUT, "audit.csv")
    old = []
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            old = list(csv.DictReader(f))
    done = {r["date"] for r in old}
    rows = list(old)
    for key in [k for k in days if k not in done][:n]:
        d = dt.date.fromisoformat(key)
        pit = load_items(d.year).get(key, [])
        cur = fetch_revision(d)
        time.sleep(PAUSE)
        if not cur:
            continue
        now_items = parse(cur["text"])
        norm = lambda t: re.sub(r"\W+", " ", t.lower()).strip()[:90]
        a, b = {norm(i["text"]) for i in pit}, {norm(i["text"]) for i in now_items}
        rows.append({"date": key, "pit_items": len(a), "current_items": len(b), "added_later": len(b - a),
                     "removed_later": len(a - b), "current_rev_ts": cur["rev_ts"]})
        print(f"  감사 {key}: 당시 {len(a)} · 현재 {len(b)} · 나중에 추가 {len(b - a)}", flush=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["date", "pit_items", "current_items", "added_later", "removed_later", "current_rev_ts"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: r["date"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start")
    ap.add_argument("--to", dest="end")
    ap.add_argument("--daily", action="store_true", help="최근 10일 + 밀린 과거 일부")
    ap.add_argument("--backfill-from", default="2006-01-01")
    ap.add_argument("--budget", type=int, default=None, help="이번 실행의 최대 요청 수")
    ap.add_argument("--refetch", action="store_true")
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--audit", type=int, default=0)
    ap.add_argument("--max-minutes", type=float, default=None)
    a = ap.parse_args()
    global DEADLINE
    if a.max_minutes:
        DEADLINE = time.time() + a.max_minutes * 60
    today = dt.datetime.now(dt.timezone.utc).date()
    if a.daily:
        collect(today - dt.timedelta(days=10), today)
        # 밀린 과거: 가장 최근 쪽부터 거꾸로 채운다 (최근 데이터가 백테스트에 먼저 쓰이도록)
        days = read_days()
        first = dt.date.fromisoformat(a.backfill_from)
        missing_end = today - dt.timedelta(days=11)
        d = missing_end
        while d >= first and d.isoformat() in days:
            d -= dt.timedelta(days=1)
        if d >= first:
            collect(max(first, d - dt.timedelta(days=a.budget or 400)), d)
        a.score = True
    elif a.start:
        collect(dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end) if a.end else today,
                refetch=a.refetch, budget=a.budget)
        a.score = True
    if a.audit:
        audit(a.audit)
    if a.score:
        score_all()


if __name__ == "__main__":
    sys.exit(main())

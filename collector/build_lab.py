#!/usr/bin/env python3
"""data/ 폴더의 수집 데이터를 묶어 분석 화면(lab.html)을 만든다.

출력
  lab/lab-data.js   데이터 묶음 (window.LAB = {...})
  lab.html          데이터를 안에 넣은 단일 파일 (내려받아 더블클릭으로 열기)
  lab/artifact.html 데이터 파일을 옆에 두고 읽는 버전 (claude.ai 페이지 게시용)
"""
import csv
import datetime as dt
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
START = "2012-01-01"      # 화면에 넣는 가격 시작일 (파일 크기 때문에)
NEWS_DAYS = 30            # 화면에 넣는 최근 뉴스 기간
NEWS_PER_TOPIC_DAY = 40
PIT_PER_DAY = 4            # 당시 기준 뉴스: 날짜별 상위 항목 수

NAMES = {
    "BTCUSDT": "비트코인", "ETHUSDT": "이더리움", "SOLUSDT": "솔라나", "BNBUSDT": "BNB", "XRPUSDT": "리플",
    "DOGEUSDT": "도지코인", "AAPL": "애플", "NVDA": "엔비디아", "MSFT": "마이크로소프트", "TSLA": "테슬라",
    "AMZN": "아마존", "GOOGL": "알파벳", "META": "메타", "SPY": "S&P 500 ETF", "QQQ": "나스닥 100 ETF",
    "TLT": "미국 장기국채 ETF", "GLD": "금 ETF", "^GSPC": "S&P 500", "^IXIC": "나스닥 종합", "^NDX": "나스닥 100",
    "^DJI": "다우존스", "^VIX": "VIX", "^TNX": "미국 10년 금리", "^KS11": "코스피", "^KQ11": "코스닥",
    "KRW=X": "달러/원", "EURUSD=X": "유로/달러", "JPY=X": "달러/엔", "DX-Y.NYB": "달러 인덱스", "GC=F": "금 선물",
    "CL=F": "WTI 원유 선물", "005930": "삼성전자", "000660": "SK하이닉스", "035420": "NAVER", "005380": "현대차",
    "035720": "카카오", "373220": "LG에너지솔루션", "068270": "셀트리온", "105560": "KB금융",
}
GROUPS = {"crypto": "코인", "us": "미국 주식·ETF", "index": "지수", "fx_commodity": "환율·원자재", "kr": "한국 주식"}


def sig(x, n=6):
    """유효숫자 n자리로 줄여 파일 크기를 줄인다."""
    if x == 0:
        return 0
    v = float(f"{x:.{n}g}")
    return int(v) if v == int(v) and abs(v) < 1e15 else v


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def day_num(s):
    return (dt.date.fromisoformat(s) - dt.date(1970, 1, 1)).days


def _f(x, nd=2):
    return None if x in ("", None) else round(float(x), nd)


def build_events(lab_syms):
    """중요도 엔진 결과(data/events) → 화면용 묶음.
    pairs[종목] = [일(1970 기준), 이벤트 번호, 사전 점수 p_init, 학습 점수(시험 구간만), z5m, z1h, z1d, 1일 동시 이벤트 수, 표시 플래그]
    표시 플래그: 1=1일 반응이 일봉 근사(P0가 이벤트 전 종가), 2=휴장 중 이벤트(다음 개장 기준)."""
    edir = os.path.join(DATA, "events")
    pp, mp = os.path.join(edir, "pairs.csv"), os.path.join(edir, "events_meta.json")
    if not (os.path.exists(pp) and os.path.exists(mp)):
        return {}
    meta = json.load(open(mp, encoding="utf-8"))
    rep = json.load(open(os.path.join(edir, "report.json"), encoding="utf-8")) if os.path.exists(os.path.join(edir, "report.json")) else {}
    oos = {(r["event_id"], r["asset"]): float(r["lrn"]) for r in read_csv(os.path.join(edir, "scores_oos.csv"))} \
        if os.path.exists(os.path.join(edir, "scores_oos.csv")) else {}
    rows = [r for r in read_csv(pp) if r["asset"] in lab_syms and r["tau"] and dt.datetime.fromtimestamp(int(r["tau"]), dt.timezone.utc).date().isoformat() >= START]
    # 위키 항목은 많으므로 자산·날짜마다 사전 점수 상위 3개만 화면에 넣는다
    wiki = {}
    for r in rows:
        if r["kind"] == "wiki":
            wiki.setdefault((r["asset"], r["tau"]), []).append(r)
    keep_wiki = set()
    for g in wiki.values():
        for r in sorted(g, key=lambda r: -float(r["p_init"] or 0))[:3]:
            keep_wiki.add((r["event_id"], r["asset"]))
    idx, evs, pairs = {}, [], {}
    for r in rows:
        if r["kind"] == "wiki" and (r["event_id"], r["asset"]) not in keep_wiki:
            continue
        eid = r["event_id"]
        if eid not in idx:
            m = meta.get(eid, {})
            idx[eid] = len(evs)
            ex = m.get("extra") or {}
            evs.append([m.get("kind"), m.get("type"), (m.get("title") or "")[:200], m.get("tau"), m.get("precision"),
                        m.get("quality"), m.get("url") or "", (ex.get("story") or "")[:80] if isinstance(ex, dict) else ""])
        day = int(r["tau"]) // 86400
        flag = (1 if r.get("1d_approx") == "1" else 0) | (2 if r.get("1d_mode") == "gap" else 0)
        lr = oos.get((eid, r["asset"]))
        pairs.setdefault(r["asset"], []).append([day, idx[eid], _f(r["p_init"]), None if lr is None else round(lr, 3),
                                                  _f(r["5m_z"]), _f(r["1h_z"]), _f(r["1d_z"]), int(r["1d_conc"] or 0) or None, flag])
    for v in pairs.values():
        v.sort()
    summ = {}
    if rep:
        solo = rep.get("solo", {})
        summ = {"built": rep.get("built"), "counts": rep.get("counts"), "null": rep.get("null_rate"), "trials": rep.get("trials"),
                "pooled": solo.get("pooled"), "adopt": solo.get("adopt"), "cond": solo.get("adopt_conditions"),
                "won": solo.get("folds_won"), "ci": solo.get("bootstrap_LRN_minus_B1"), "n_test": solo.get("n_test"),
                "calib": solo.get("calibration"), "final": solo.get("final_model"), "seal": solo.get("seal_from"),
                "folds": [{k: f.get(k) for k in ("quarter", "train", "train_pos", "test", "status")} |
                          {"l": (f.get("LRN") or {}).get("spearman"), "b": (f.get("B1") or {}).get("spearman")} for f in solo.get("folds", [])]}
    return {"ev": evs, "pairs": pairs, "report": summ}


def build():
    cfg = json.load(open(os.path.join(ROOT, "collector", "config.json"), encoding="utf-8"))
    symbols = []
    for group, g in cfg["prices"].items():
        for sym in g["symbols"]:
            path = os.path.join(DATA, "prices", group, "".join(c if c.isalnum() or c in "._-" else "_" for c in sym) + ".csv")
            if not os.path.exists(path):
                continue
            rows = [r for r in read_csv(path) if r["date"] >= START and r["close"]]
            if len(rows) < 30:
                continue
            t, o, h, l, c, v = [], [], [], [], [], []
            prev = 0
            for r in rows:
                close = float(r["close"])
                # 배당·분할 반영: 수정종가 비율로 시가·고가·저가도 함께 조정 (총수익 기준)
                k = float(r["adj_close"]) / close if r.get("adj_close") and close else 1.0
                d = day_num(r["date"])
                t.append(d - prev)
                prev = d
                o.append(sig(float(r["open"] or close) * k))
                h.append(sig(float(r["high"] or close) * k))
                l.append(sig(float(r["low"] or close) * k))
                c.append(sig(close * k))
                v.append(sig(float(r["volume"] or 0), 4))
            symbols.append({"s": sym, "n": NAMES.get(sym, sym), "g": group, "src": g["source"],
                            "t": t, "o": o, "h": h, "l": l, "c": c, "v": v})

    macro = []
    for sid, label in cfg["macro"]["series"].items():
        fpath = os.path.join(DATA, "macro", sid + ".csv")
        vpath = os.path.join(DATA, "macro_vintages", sid + ".csv")
        if not os.path.exists(fpath):
            continue
        fin = [r for r in read_csv(fpath) if r["date"] >= "2000-01-01"]
        vin = [r for r in read_csv(vpath) if r["date"] >= "2000-01-01"] if os.path.exists(vpath) else []
        macro.append({"id": sid, "n": label,
                      "d": [r["date"] for r in fin], "x": [sig(float(r["value"])) for r in fin],
                      "vin": [[r["date"], sig(float(r["value"])), r["seen_on"]] for r in vin]})

    # 당시 기준 뉴스 엔진 결과: 날짜별 주목도 지수를 거시 지표처럼 쓰고, 날짜별 상위 항목을 화면에 넣는다
    pdir = os.path.join(DATA, "pit_news")
    pit = []
    dpath = os.path.join(pdir, "daily.csv")
    if os.path.exists(dpath):
        drows = [r for r in read_csv(dpath) if r["date"] >= START]
        for sid, col, label in [("NEWS_ATT", "attention", "뉴스 주목도 (당시 판 기준)"),
                                ("NEWS_N", "n_items", "주요 뉴스 항목 수 (당시 판 기준)"),
                                ("NEWS_ECON", "econ_attention", "경제 뉴스 주목도 (당시 판 기준, 편집자 분류가 있는 시기만)")]:
            rr = [r for r in drows if r[col] != ""]
            if rr:
                macro.append({"id": sid, "n": label, "lag": 1, "d": [r["date"] for r in rr],
                              "x": [sig(float(r[col]), 4) for r in rr], "vin": []})
        for root, _, fs in os.walk(os.path.join(pdir, "items")):
            for fn in sorted(fs):
                if not fn.endswith(".jsonl") or fn[:4] < START[:4]:
                    continue
                by = {}
                with open(os.path.join(root, fn), encoding="utf-8") as f:
                    for line in f:
                        r = json.loads(line)
                        by.setdefault(r["date"], []).append(r)
                for d, items in by.items():
                    for r in sorted(items, key=lambda x: x.get("rank", 99))[:PIT_PER_DAY]:
                        src = r["sources"][0] if r["sources"] else ["", ""]
                        pit.append([d.replace("-", ""), r.get("rank", 0), r.get("score", 0), r.get("cat") or "",
                                    (r.get("story") or "")[:90], r["text"][:200], src[0][:40], src[1]])
        pit.sort()

    news = []
    ndir = os.path.join(DATA, "news")
    files = []
    for root, _, fs in os.walk(ndir):
        files += [os.path.join(root, f) for f in fs if f.endswith(".jsonl")]
    for path in sorted(files)[-NEWS_DAYS:]:
        per = {}
        seen = set()
        with open(path, encoding="utf-8") as f:
            for line in f:
                a = json.loads(line)
                if a["url"] in seen or not a.get("title"):
                    continue
                if per.get(a["topic"], 0) >= NEWS_PER_TOPIC_DAY:
                    continue
                per[a["topic"]] = per.get(a["topic"], 0) + 1
                seen.add(a["url"])
                news.append([a["seendate"], a["topic"], a["title"][:200], a["url"], a.get("domain") or "",
                             a.get("language") or ""])

    ev = build_events({x["s"] for x in symbols})

    status = {}
    sp = os.path.join(DATA, "status.json")
    if os.path.exists(sp):
        status = json.load(open(sp, encoding="utf-8"))
    lab = {"built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
           "lastRun": status.get("last_run_utc"), "failed": status.get("failed", []),
           "groups": GROUPS, "topics": list(cfg["news"]["queries"].keys()),
           "symbols": symbols, "macro": macro, "news": news}
    js = "window.LAB=" + json.dumps(lab, ensure_ascii=False, separators=(",", ":")) + ";\n"
    pjs = "window.LAB_PIT=" + json.dumps(pit, ensure_ascii=False, separators=(",", ":")) + ";\n"
    ejs = "window.LAB_EV=" + json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + ";\n"

    os.makedirs(os.path.join(ROOT, "lab"), exist_ok=True)
    with open(os.path.join(ROOT, "lab", "lab-data.js"), "w", encoding="utf-8") as f:
        f.write(js)
    tpl = open(os.path.join(ROOT, "lab", "app.html"), encoding="utf-8").read()
    marker = "<!--LAB-DATA-->"
    assert marker in tpl
    with open(os.path.join(ROOT, "lab", "lab-pit.js"), "w", encoding="utf-8") as f:
        f.write(pjs)
    with open(os.path.join(ROOT, "lab", "lab-ev.js"), "w", encoding="utf-8") as f:
        f.write(ejs)
    with open(os.path.join(ROOT, "lab", "artifact.html"), "w", encoding="utf-8") as f:
        f.write(tpl.replace(marker, '<script src="lab-data.js"></script><script src="lab-pit.js"></script><script src="lab-ev.js"></script>'))
    inline = tpl.replace(marker, "".join("<script>" + x.replace("</", "<\\/") + "</script>" for x in (js, pjs, ejs)))
    with open(os.path.join(ROOT, "lab.html"), "w", encoding="utf-8") as f:
        f.write('<!DOCTYPE html>\n<html lang="ko">\n<head>\n<meta charset="UTF-8">\n'
                '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
                '<style>html,body{margin:0}[hidden]{display:none!important}</style>\n</head>\n<body>\n'
                + inline + "\n</body>\n</html>\n")
    print(f"lab.html {len(inline) / 1e6:.1f}MB · 종목 {len(symbols)} · 거시 {len(macro)} · 뉴스 {len(news)} · 당시 기준 뉴스 {len(pit)}"
          f" · 이벤트 쌍 {sum(len(v) for v in ev.get('pairs', {}).values())}")


if __name__ == "__main__":
    build()

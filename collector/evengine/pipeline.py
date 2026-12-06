"""이벤트를 모으고 (이벤트, 자산) 쌍마다 사전·사후 점수를 계산해 data/events/pairs.csv 로 저장한다."""
import json
import os

from . import calendar, clusters, common as K, post, pre, prices

WINDOWS = ["5m", "1h", "1d"]
PAIR_FIELDS = (["event_id", "kind", "type", "asset", "tau", "precision", "time_quality", "t_score", "rel",
                "f1", "f2", "f3", "f4", "f6", "f7", "p_init", "p30_init"]
               + [f"{w}_{k}" for w in WINDOWS for k in ("z", "r", "tp", "mode", "src", "approx", "nsig", "conc")]
               + ["val_z", "val_tp", "val_end", "val_conc", "v30_1h_z", "v30_1d_z", "v30_1d_end"])


def collect_events():
    sched = calendar.load()
    tv = K.cfg()["scheduled"]
    nowt = K.now()
    gd, att = clusters.cluster_gdelt(sched)
    surp = pre.surprises(sched)
    evs = []
    for e in sched:
        tau = K.parse_iso(e["scheduled_at"])
        if tau > nowt:
            continue
        a = att.get(e["event_id"], {})
        minute = e["precision"] == "minute"
        f1 = tv["tier_value"][str(e["tier"])] if e["scheduled_at"][:10] >= tv["tiers_valid_from"] else None
        evs.append({"id": e["event_id"], "kind": "scheduled", "type": e["type"], "title": e["name"], "tau": tau,
                    "precision": e["precision"], "quality": e["time_quality"], "family": e["family"], "tier": e["tier"],
                    # 날짜만 아는 이벤트는 그날이 끝난 뒤에 알려진 것으로 본다(누출 점검 L6)
                    "t_score": tau if minute else tau + 86400,
                    "f": {"f1": f1, "f2": (surp.get(e["event_id"]) or {}).get("f2"), "f3": 1.0, "f4": 1.0,
                          "f6": pre.diffusion_f(a.get("diffusion")) if a else None, "f7": None},
                    "url": "", "extra": {"attached": a.get("titles", []), "surprise": surp.get(e["event_id"])}})
    nov = pre.novelty_gdelt(gd)
    for g in gd:
        tau = K.parse_iso(g["first_report_at"])
        evs.append({"id": g["id"], "kind": "gdelt", "type": "G:" + g["topic"], "title": g["title"], "tau": tau,
                    "precision": "minute", "quality": "seendate", "family": None, "tier": 0,
                    "t_score": K.parse_iso(g["known_at"]), "text": g["text"],
                    "f": {"f1": 0.0, "f2": None, "f3": pre.credibility(g["domains_known"]), "f4": nov.get(g["id"]),
                          "f6": pre.diffusion_f(g["diffusion"]), "f7": None},
                    "url": g["url"], "extra": {"n": g["n_articles"], "domains": g["domains"][:8]}})
    items = clusters.wiki_items()
    novw = pre.novelty_wiki(items)
    for r in items:
        tau = K.parse_iso(r["date"])
        text = " ".join([r.get("story") or "", r["text"], " ".join(r.get("entities") or [])])
        doms = [K.C.urllib.parse.urlparse(s[1]).netloc for s in r.get("sources") or [] if len(s) > 1]
        evs.append({"id": f"W{r['date']}#{r.get('order', 0)}", "kind": "wiki", "type": "W:" + (r.get("cat") or "?"),
                    "title": r["text"][:160], "tau": tau, "precision": "day", "quality": "pit_day", "family": None, "tier": 0,
                    "t_score": K.parse_iso(r["known_at"]), "text": text,
                    "f": {"f1": 0.0, "f2": None, "f3": pre.credibility(doms), "f4": novw.get((r["date"], r.get("order", 0))),
                          "f6": None, "f7": r.get("rank_pct")},
                    "url": (r.get("sources") or [["", ""]])[0][1], "extra": {"story": r.get("story"), "rank": r.get("rank")}})
    return evs


def build_pairs(evs, assets):
    tier1 = [e["tau"] for e in evs if e["kind"] == "scheduled" and e["tier"] == 1]
    P = post.Post(assets, tier1)
    rows = []
    for e in evs:
        for key, a in assets.items():
            rel = pre.relevance(e, a)
            if rel <= 0:
                continue
            f = e["f"]
            row = {"event_id": e["id"], "kind": e["kind"], "type": e["type"], "asset": key, "tau": e["tau"],
                   "precision": e["precision"], "time_quality": e["quality"], "t_score": e["t_score"], "rel": rel,
                   **f, "p_init": None, "p30_init": None}
            pi = pre.p_init(f, False)
            row["p_init"] = rel * pi if pi is not None else None
            if f.get("f6") is not None:
                row["p30_init"] = rel * pre.p_init(f, True)
            for w in WINDOWS:
                if w != "1d" and e["precision"] != "minute":
                    continue  # 날짜만 아는 이벤트는 5분·1시간 반응을 재지 않는다
                r = P.reaction(key, e["tau"], w)
                if r:
                    row.update({f"{w}_z": r["z"], f"{w}_r": r["r"], f"{w}_tp": r["tp"], f"{w}_end": r["end"],
                                f"{w}_mode": r["mode"], f"{w}_src": r["src"], f"{w}_approx": int(r["approx"]),
                                f"{w}_nsig": r["n"]})
            # 검증용 반응: 점수를 매긴 시각부터 다시 잰다(설계 6.3)
            r = P.reaction(key, e["t_score"], "1d") if e["t_score"] != e["tau"] else (
                {"z": row.get("1d_z"), "tp": row.get("1d_tp"), "end": row.get("1d_end")} if row.get("1d_tp") else None)
            if r:
                row.update({"val_z": r["z"], "val_tp": r["tp"], "val_end": r["end"]})
            if row["p30_init"] is not None:
                t30 = e["t_score"] + 1800
                r1, r2 = P.reaction(key, t30, "1h"), P.reaction(key, t30, "1d")
                row["v30_1h_z"] = r1["z"] if r1 else None
                if r2:
                    row["v30_1d_z"], row["v30_1d_end"] = r2["z"], r2["end"]
            rows.append(row)
    # 동시 이벤트 (자산·창별)
    for key in assets:
        mine = [i for i, r in enumerate(rows) if r["asset"] == key]
        for w in WINDOWS:
            items = [(rows[i][f"{w}_tp"], rows[i][f"{w}_end"], i) for i in mine if rows[i].get(f"{w}_tp")]
            for i, (g, n) in post.concurrency(items).items():
                rows[i][f"{w}_conc"] = n
                rows[i][f"{w}_grp"] = f"{key}:{w}:{g}"
        items = [(rows[i]["val_tp"], rows[i]["val_end"], i) for i in mine if rows[i].get("val_tp")]
        for i, (g, n) in post.concurrency(items).items():
            rows[i]["val_conc"] = n
    return rows


def save(evs, rows):
    out = []
    for r in rows:
        o = {}
        for k in PAIR_FIELDS + ["1d_end", "1d_grp", "5m_grp", "1h_grp"]:
            v = r.get(k)
            o[k] = K.fnum(v, 5) if isinstance(v, float) else ("" if v is None else v)
        out.append(o)
    K.write_csv(os.path.join(K.EV, "pairs.csv"), out, PAIR_FIELDS + ["1d_end", "1d_grp", "5m_grp", "1h_grp"])
    meta = {e["id"]: {"kind": e["kind"], "type": e["type"], "title": e["title"], "tau": K.iso(e["tau"]),
                      "precision": e["precision"], "quality": e["quality"], "url": e["url"], "extra": e["extra"]}
            for e in evs}
    with open(os.path.join(K.EV, "events_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))


def run():
    assets = prices.load_assets()
    evs = collect_events()
    K.log(f"  이벤트 {len(evs)}개 (예정 {sum(e['kind'] == 'scheduled' for e in evs)}, GDELT {sum(e['kind'] == 'gdelt' for e in evs)}, "
          f"위키 {sum(e['kind'] == 'wiki' for e in evs)})")
    rows = build_pairs(evs, assets)
    save(evs, rows)
    have = sum(1 for r in rows if r.get("1d_z") is not None)
    K.log(f"  (이벤트, 자산) 쌍 {len(rows)}개, 1일 반응 z 계산 {have}개")
    return evs, rows, assets

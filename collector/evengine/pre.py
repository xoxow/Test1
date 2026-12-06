"""사전 중요도 점수 P (설계 4절).

P(e, a, t) = 관련성 S5(e, a) × 이벤트 강도(e, t),  이벤트 강도 = Σ wᵢ fᵢ (있는 신호만으로 다시 정규화)

  f1  예정 일정 중요도   등급표(tiers_valid_from 이전에는 쓰지 않음)
  f2  서프라이즈        |(최초 발표치 − 예상치)/σ_s| / 3. 예상치가 없어 '직전 3회 평균'을 예상치로 쓴다(누출 점검 L3 대안)
  f3  출처 신뢰도       고정 등급표
  f4  새로움            과거 30일만 본다
  f6  확산 정도         첫 보도 후 30분 안 서로 다른 출처 수 → 이 신호를 쓴 점수는 τ+30분에 매겨진 것
  f7  편집자 선정 순위  위키백과 당시 판에서의 순위 백분위(설계 9절 8번 질문의 구현)
"""
import math
import os

from . import common as K


def credibility(domains):
    c = K.cfg()["credibility"]
    best = None
    for d in domains:
        d = (d or "").lower()
        if not d:
            continue
        cls = "other"
        if any(d.endswith(x) or x in d for x in c["social"]):
            cls = "social"
        for k in ("official", "wire", "major"):
            if any(d.endswith(x) or (not x.startswith(".") and x in d) for x in c[k]):
                cls = k
                break
        v = c["value"][cls]
        best = v if best is None else max(best, v)
    return best


def diffusion_f(n):
    return None if n is None else min(1.0, math.log(1 + n) / math.log(51))


def relevance(ev, asset):
    rc = K.cfg()["relevance"]
    if ev.get("family"):
        return rc[ev["family"]].get(asset.cls, 0.0)
    text = ev.get("text") or ""
    if any(k in text for k in asset.spec.get("keywords", [])):
        return 1.0
    if any(k in text for k in rc["macro_keywords"]):
        return rc["macro_keyword_factor"] * rc["us_macro"].get(asset.cls, 0.0)
    return 0.0


def p_init(f, with_f6):
    w = K.cfg()["weights_initial"]
    keys = ["f1", "f2", "f3", "f4", "f7"] + (["f6"] if with_f6 else [])
    num = den = 0.0
    for k in keys:
        if f.get(k) is not None:
            num += w[k] * f[k]
            den += w[k]
    return num / den if den else None


def surprises(scheduled):
    """감지한 발표(time_quality=detected)의 최초 발표치로 직전 3회 평균 대비 서프라이즈를 계산한다."""
    t = K.cfg()["scheduled"]["types"]
    out = {}
    for typ, transform in (("CPI", "pct"), ("NFP", "diff")):
        vin = K.read_csv(os.path.join(K.DATA, "macro_vintages", t[typ]["vintage"] + ".csv"))
        evs = [e for e in scheduled if e["type"] == typ and e["time_quality"] == "detected"]
        actuals, surps = [], []
        for e in evs:
            rel_day = e["scheduled_at"][:10]
            ref = e["ref_period"] + "-01"
            prev_ref = K.add_days(ref, -1)[:7] + "-01"
            known = [r for r in vin if r["date"] == prev_ref and (r["seen_on"] == "initial" or r["seen_on"] <= rel_day)]
            if not known or not e["first_value"]:
                continue
            v, pv = float(e["first_value"]), float(known[-1]["value"])
            act = (v / pv - 1) * 100 if transform == "pct" else v - pv
            if len(actuals) >= 3:
                s = act - sum(actuals[-3:]) / 3
                if len(surps) >= 6:
                    m = sum(surps) / len(surps)
                    sd = math.sqrt(sum((x - m) ** 2 for x in surps) / (len(surps) - 1))
                    if sd > 0:
                        out[e["event_id"]] = {"actual": act, "forecast": sum(actuals[-3:]) / 3, "z": s / sd,
                                              "f2": min(1.0, abs(s / sd) / 3)}
                surps.append(s)
            actuals.append(act)
    return out


def novelty_wiki(items):
    """같은 사건(이야기 뿌리)이 직전 7일 안에 있었으면 0.2(이어지는 사건), 30일 안이면 0.5, 없으면 1.0.
    같은 날의 다른 항목은 보지 않는다(그날 판 안에서는 순서가 시각을 뜻하지 않는다)."""
    last, out, day, todays = {}, {}, None, set()
    for r in items:
        if r["date"] != day:
            for root in todays:
                last[root] = day
            day, todays = r["date"], set()
        root = (r.get("story") or "").split(" > ")[0].strip()
        key = (r["date"], r.get("order", 0))
        if not root:
            out[key] = None
            continue
        todays.add(root)
        prev = last.get(root)
        gap = (K.dt.date.fromisoformat(day) - K.dt.date.fromisoformat(prev)).days if prev else None
        out[key] = 1.0 if gap is None or gap > 30 else (0.5 if gap > 7 else 0.2)
    return out


def novelty_gdelt(events):
    from .clusters import entities, jacc
    out, hist = {}, []
    for e in sorted(events, key=lambda x: x["first_report_at"]):
        t = K.parse_iso(e["first_report_at"])
        ent = entities(e["title"])
        hist = [h for h in hist if t - h[0] <= 30 * 86400]
        known = K.parse_iso(e["known_at"])
        # 비교 대상은 이 이벤트의 점수 시각 전에 이미 알려진(known_at ≤) 이벤트만
        out[e["id"]] = 0.5 if any(jacc(ent, h[1]) >= 0.5 for h in hist if h[2] <= known) else 1.0
        hist.append((t, ent, K.parse_iso(e["known_at"])))
    return out

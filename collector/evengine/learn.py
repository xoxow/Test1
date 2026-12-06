"""가중치 학습과 검증 (설계 6절).

라벨      y = 1[|z| ≥ 2], z = 점수 시각부터 잰 1일 반응(val_z). 라벨 창은 미리 1일로 고정(설계 3.2).
학습      분기마다: 시험 분기 시작 전에 라벨이 확정된(val_end ≤ 분기 시작) 단독 이벤트(val_conc = 1)로만 학습.
          L2 규제 로지스틱 회귀. 규제 강도는 학습 데이터 안의 시간순 75/25 분할로 고른다.
f1b       '같은 종류 이벤트가 과거에 큰 반응을 낸 비율' (점수 시각 이전에 라벨이 확정된 것만). 등급표를
          오늘 기준으로 과거에 적용하는 누출(설계 4.2 S1 주의)을 피하려고 과거 반응에서 배우는 등급.
기준선    B0 관련성만, B1 1등급 예정 지표만, B2 손 설정 가중치, B3 확산만
지표      스피어만 ρ(자산별 → 표본 수 가중 평균), 주별 상위 k 적중률·재현율, AUC, 보정표, 무작위 시각의 큰 반응 비율
채택      학습 모델이 B1보다 (1) 합친 지표가 높고 (2) 주 단위 블록 부트스트랩 95% 구간이 0을 넘고
          (3) 시험 분기 절반 이상에서 B1 이상일 때만
봉인      마지막 1년은 --unseal 없이는 평가하지 않는다(설계 6.5)
"""
import datetime as dt
import json
import os
import random
import zlib

import numpy as np

from . import common as K

FEATS = ["f1", "f1b", "f2", "f3", "f4", "f6", "f7"]
MISS = ["f1b", "f2", "f4", "f6", "f7"]


def _f(x):
    return None if x in ("", None) else float(x)


def load_rows(rows=None):
    if rows is None:
        rows = K.read_csv(os.path.join(K.EV, "pairs.csv"))
    out = []
    for r in rows:
        z = _f(r.get("val_z"))
        if z is None or r.get("val_end") in ("", None):
            continue
        o = {"id": r["event_id"], "kind": r["kind"], "type": r["type"], "asset": r["asset"], "t": int(float(r["t_score"])),
             "end": int(float(r["val_end"])), "conc": int(float(r.get("val_conc") or 1)), "rel": float(r["rel"]),
             "az": abs(z), "tier": 1 if r["type"] in ("FOMC", "NFP", "CPI") else 0, "p_init": _f(r.get("p_init"))}
        for k in FEATS:
            o[k] = _f(r.get(k))
        out.append(o)
    out.sort(key=lambda o: (o["t"], o["asset"], o["id"]))
    return out


def add_f1b(rows, big):
    """f1b: 같은 (종류, 자산)의 과거 이벤트 중 큰 반응 비율. 라벨 확정 시각(end) ≤ 점수 시각(t) 인 것만."""
    by_end = sorted(range(len(rows)), key=lambda i: rows[i]["end"])
    stat, j = {}, 0
    for i in sorted(range(len(rows)), key=lambda i: rows[i]["t"]):
        r = rows[i]
        while j < len(by_end) and rows[by_end[j]]["end"] <= r["t"]:
            q = rows[by_end[j]]
            s = stat.setdefault((q["type"], q["asset"]), [0, 0])
            s[0] += 1
            s[1] += q["az"] >= big
            j += 1
        s = stat.get((r["type"], r["asset"]))
        r["f1b"] = (s[1] + 0.5) / (s[0] + 1.0) if s and s[0] >= 5 else None


def vec(r):
    x = [r["rel"] * (r[k] if r[k] is not None else 0.0) for k in FEATS] + [r["rel"]]
    x += [1.0 if r[k] is None else 0.0 for k in MISS]
    return x


# ------------------------------------------------------------------ 로지스틱 회귀 (numpy)
def fit(X, y, lam, iters=30):
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1.0
    Z = np.hstack([np.ones((len(X), 1)), (X - mu) / sd])
    w = np.zeros(Z.shape[1])
    R = np.eye(Z.shape[1]) * lam
    R[0, 0] = 0.0  # 절편은 규제하지 않음
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(Z @ w, -30, 30)))
        g = Z.T @ (p - y) + R @ w
        H = (Z * (p * (1 - p) + 1e-9)[:, None]).T @ Z + R
        step = np.linalg.solve(H, g)
        w -= step
        if np.abs(step).max() < 1e-7:
            break
    return {"w": w.tolist(), "mu": mu.tolist(), "sd": sd.tolist(), "lam": lam}


def predict_many(m, X):
    X = np.asarray(X, float)
    s = m["w"][0] + ((X - np.asarray(m["mu"])) / np.asarray(m["sd"])) @ np.asarray(m["w"][1:])
    return 1 / (1 + np.exp(-np.clip(s, -30, 30)))


def logloss(m, X, y):
    p = np.clip(predict_many(m, X), 1e-6, 1 - 1e-6)
    y = np.asarray(y, float)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def train(rows, big, lambdas):
    X, y = [vec(r) for r in rows], [1 if r["az"] >= big else 0 for r in rows]
    cut = int(len(rows) * 0.75)
    best = None
    if cut >= 50 and len(rows) - cut >= 20 and 0 < sum(y[:cut]) < cut:
        for lam in lambdas:
            ll = logloss(fit(X[:cut], y[:cut], lam), X[cut:], y[cut:])
            if best is None or ll < best[0]:
                best = (ll, lam)
    lam = best[1] if best else lambdas[len(lambdas) // 2]
    return fit(X, y, lam)


# ------------------------------------------------------------------ 지표 (numpy)
def jitter(r):
    return (zlib.crc32(f"{r['id']}|{r['asset']}".encode()) % 1000) / 1e9  # 동점은 결정적인 무작위 순서로


def week(t):
    d = dt.datetime.fromtimestamp(t, K.UTC).isocalendar()
    return f"{d[0]}-W{d[1]:02d}"


def period(t, kind):
    d = dt.datetime.fromtimestamp(t, K.UTC)
    return d.strftime("%Y-%m") if kind == "month" else week(t)


class Frame:
    """시험 행을 배열로 바꿔 지표·부트스트랩을 빠르게 계산한다."""

    def __init__(self, rows, keys, big, k, topk_period):
        self.az = np.array([r["az"] for r in rows])
        self.y = self.az >= big
        self.k = k
        self.s = {key: np.array([r[key] + jitter(r) for r in rows]) for key in keys}
        assets = sorted({r["asset"] for r in rows})
        self.asset = np.array([assets.index(r["asset"]) for r in rows])
        groups = {}
        self.group = np.array([groups.setdefault((r["asset"], period(r["t"], topk_period)), len(groups)) for r in rows])
        weeks = {}
        self.week = np.array([weeks.setdefault(week(r["t"]), len(weeks)) for r in rows])
        self.nweeks = len(weeks)

    def metrics(self, key, idx=None):
        idx = np.arange(len(self.az)) if idx is None else idx
        s, az, y, asset, grp = self.s[key][idx], self.az[idx], self.y[idx], self.asset[idx], self.group[idx]
        rho_s = rho_n = auc_s = auc_n = 0.0
        for a in np.unique(asset):
            m = asset == a
            n = int(m.sum())
            if n >= 10:
                rs, rz = _rank(s[m]), _rank(az[m])
                c = np.corrcoef(rs, rz)[0, 1]
                if np.isfinite(c):
                    rho_s += c * n
                    rho_n += n
            npos, nneg = int(y[m].sum()), int(n - y[m].sum())
            if npos and nneg:
                r = _rank(s[m])
                auc_s += ((r[y[m]].sum() - npos * (npos + 1) / 2) / (npos * nneg)) * n
                auc_n += n
        order = np.lexsort((-s, grp))
        g = grp[order]
        first = np.r_[True, g[1:] != g[:-1]]
        start = np.maximum.accumulate(np.where(first, np.arange(len(g)), 0))
        top = order[(np.arange(len(g)) - start) < self.k]
        npos = int(y.sum())
        return {"n": int(len(idx)), "spearman": float(rho_s / rho_n) if rho_n else None,
                "precision_at_k": float(y[top].mean()) if len(top) else None,
                "recall_at_k": float(y[top].sum() / npos) if npos else None,
                "auc": float(auc_s / auc_n) if auc_n else None, "base_rate": float(y.mean()) if len(y) else None}


def _rank(v):
    r = np.empty(len(v))
    r[np.argsort(v, kind="mergesort")] = np.arange(1, len(v) + 1)
    return r


def calibration(rows, key, big, bins=10):
    rs = sorted(rows, key=lambda r: r[key] + jitter(r))
    out = []
    for b in range(bins):
        part = rs[len(rs) * b // bins: len(rs) * (b + 1) // bins]
        if part:
            out.append({"bin": b + 1, "n": len(part), "score_mean": sum(r[key] for r in part) / len(part),
                        "absz_mean": sum(r["az"] for r in part) / len(part), "big_rate": sum(r["az"] >= big for r in part) / len(part)})
    return out


def bootstrap_diff(F, a, b, reps, seed):
    rnd = np.random.default_rng(seed)
    by_week = [np.where(F.week == w)[0] for w in range(F.nweeks)]
    d_rho, d_prec = [], []
    for _ in range(reps):
        idx = np.concatenate([by_week[i] for i in rnd.integers(0, F.nweeks, F.nweeks)])
        ma, mb = F.metrics(a, idx), F.metrics(b, idx)
        if ma["spearman"] is not None and mb["spearman"] is not None:
            d_rho.append(ma["spearman"] - mb["spearman"])
        if ma["precision_at_k"] is not None and mb["precision_at_k"] is not None:
            d_prec.append(ma["precision_at_k"] - mb["precision_at_k"])

    def ci(v):
        return [float(np.quantile(v, 0.025)), float(np.quantile(v, 0.975))] if len(v) >= 20 else None
    return {"spearman": ci(d_rho), "precision_at_k": ci(d_prec)}


def quarter_start(t):
    d = dt.datetime.fromtimestamp(t, K.UTC)
    q = (d.month - 1) // 3 * 3 + 1
    return int(dt.datetime(d.year, q, 1, tzinfo=K.UTC).timestamp())


def next_quarter(qs):
    d = dt.datetime.fromtimestamp(qs, K.UTC)
    m = d.month + 3
    return int(dt.datetime(d.year + (m > 12), (m - 1) % 12 + 1, 1, tzinfo=K.UTC).timestamp())


# ------------------------------------------------------------------ 워크포워드
def walk_forward(rows, unseal=False, variant="solo"):
    c = K.cfg()
    L, big = c["learn"], c["post"]["big"]
    add_f1b(rows, big)
    for r in rows:
        r["B0"] = r["rel"]
        r["B1"] = r["rel"] * r["tier"]
        r["B2"] = r["p_init"] if r["p_init"] is not None else 0.0
        r["B3"] = r["rel"] * (r["f6"] or 0.0)
    if not rows:
        return {"folds": [], "note": "검증할 행이 없음"}
    last = max(r["end"] for r in rows)
    seal_from = last - L["seal_days"] * 86400
    folds, test_all = [], []
    qs = quarter_start(rows[0]["t"])
    while qs <= last:
        qe = next_quarter(qs)
        sealed = qs >= seal_from and not unseal
        train_rows = [r for r in rows if r["end"] <= qs and (r["conc"] == 1 if variant == "solo" else True)]
        test = [r for r in rows if qs <= r["t"] < qe and (r["conc"] == 1 if variant == "solo" else True)]
        npos = sum(r["az"] >= big for r in train_rows)
        f = {"quarter": dt.datetime.fromtimestamp(qs, K.UTC).strftime("%Y-Q") + str((dt.datetime.fromtimestamp(qs, K.UTC).month - 1) // 3 + 1),
             "train": len(train_rows), "train_pos": npos, "test": len(test), "sealed": sealed}
        if sealed:
            f["status"] = "봉인"
        elif len(train_rows) < L["min_train"] or npos < L["min_pos"] or not test:
            f["status"] = "표본 부족"
        else:
            m = train(train_rows, big, L["lambdas"])
            for r, p in zip(test, predict_many(m, [vec(r) for r in test])):
                r["LRN"] = float(p)
            f["status"] = "평가"
            f["lambda"] = m["lam"]
            Ff = Frame(test, ("LRN", "B1", "B2"), big, L["k"], L["topk_period"])
            for key in ("LRN", "B1", "B2"):
                f[key] = Ff.metrics(key)
            test_all += test
        folds.append(f)
        qs = qe
    res = {"variant": variant, "folds": folds, "n_test": len(test_all), "seal_from": K.iso(seal_from), "unsealed": unseal,
           "_oos": [(r["id"], r["asset"], r["LRN"]) for r in test_all]}
    if test_all:
        F = Frame(test_all, ("LRN", "B0", "B1", "B2", "B3"), big, L["k"], L["topk_period"])
        res["pooled"] = {key: F.metrics(key) for key in ("LRN", "B0", "B1", "B2", "B3")}
        res["calibration"] = calibration(test_all, "LRN", big)
        res["bootstrap_LRN_minus_B1"] = bootstrap_diff(F, "LRN", "B1", L["bootstrap"], L["seed"])
        ev = [f for f in folds if f["status"] == "평가" and f["LRN"]["spearman"] is not None and f["B1"]["spearman"] is not None]
        res["folds_won"] = [int(sum(f["LRN"]["spearman"] >= f["B1"]["spearman"] for f in ev)), len(ev)]
        p, b = res["pooled"]["LRN"], res["pooled"]["B1"]
        ci = res["bootstrap_LRN_minus_B1"]
        cond = [p["spearman"] is not None and b["spearman"] is not None and p["spearman"] > b["spearman"],
                ci["spearman"] is not None and ci["spearman"][0] > 0,
                res["folds_won"][1] > 0 and res["folds_won"][0] * 2 >= res["folds_won"][1]]
        res["adopt"] = all(cond)
        res["adopt_conditions"] = cond
    # 최종 가중치: 봉인 전까지의 라벨로 학습(보고용)
    final = [r for r in rows if r["end"] <= seal_from and (r["conc"] == 1 if variant == "solo" else True)]
    if len(final) >= L["min_train"] and sum(r["az"] >= big for r in final) >= L["min_pos"]:
        m = train(final, big, L["lambdas"])
        names = [f"rel×{k}" for k in FEATS] + ["rel"] + [f"{k} 없음" for k in MISS]
        res["final_model"] = {"n": len(final), "lambda": m["lam"], "coef_standardized": dict(zip(names, [round(x, 4) for x in m["w"][1:]])),
                              "intercept": round(m["w"][0], 4)}
        pos = {n: max(0.0, w / sd) for n, w, sd in zip(names[:len(FEATS)], m["w"][1:len(FEATS) + 1], m["sd"][:len(FEATS)])}
        tot = sum(pos.values())
        res["final_model"]["weights_nonneg"] = {k: round(v / tot, 3) for k, v in pos.items()} if tot else {}
        res["final_model"]["negative"] = [n for n, w in zip(names, m["w"][1:]) if w < 0]
        res["_model"] = m
    return res


def null_rate(post_obj, assets, big, n=300, seed=7):
    """무작위 시각에 |z| ≥ 2 가 나오는 비율(귀무 비율, 설계 3.2·6.3)."""
    rnd = random.Random(seed)
    out = {}
    for key, a in assets.items():
        days = a.session.dates
        if len(days) < 200:
            continue
        lo, hi = K.parse_iso(days[130]), K.parse_iso(days[-3])
        zs = []
        for _ in range(n):
            r = post_obj.reaction(key, rnd.randint(lo, hi), "1d")
            if r and r["z"] is not None:
                zs.append(abs(r["z"]))
        if zs:
            out[key] = {"n": len(zs), "big_rate": sum(z >= big for z in zs) / len(zs)}
    return out


def trials_log(res):
    """설정이 바뀐 채로 다시 돌린 횟수(시도 횟수)를 기록한다(설계 6.5)."""
    p = os.path.join(K.EV, "trials.json")
    log = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else []
    h = K.cfg_hash("learn", "post", "weights_initial", "relevance", "credibility", "scheduled") + ":" + CODE_VERSION
    if not log or log[-1]["config"] != h:
        log.append({"config": h, "at": K.iso(K.now()),
                    "spearman_LRN": ((res.get("pooled") or {}).get("LRN") or {}).get("spearman"),
                    "spearman_B1": ((res.get("pooled") or {}).get("B1") or {}).get("spearman")})
        with open(p, "w", encoding="utf-8") as f:
            json.dump(log, f, ensure_ascii=False, indent=1)
    return len({x["config"] for x in log})


CODE_VERSION = "v1"

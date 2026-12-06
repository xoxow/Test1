"""사후 반응 점수 R (설계 3절).

reaction(asset, t, w) 은 시각 t 에 나온 정보에 대한 자산 반응을 잰다.
  1) 시작 τ′: 장이 열려 있으면 t, 닫혀 있으면 다음 개장 시각
  2) P0 = τ′ 이전에 끝난 마지막 봉 종가 (휴장 중이었다면 직전 세션 종가 → 시초가 갭 포함)
  3) P1 = τ′+w 이전에 끝난 마지막 봉 종가 (1d 는 그 거래일 마감, 24시간 시장은 τ′+24h)
  4) r = ln(P1/P0),  σ = 같은 시간대 버킷의 과거 60개 수익률(τ 이전만, 1등급 예정 이벤트일 제외)의 1.4826×MAD
  5) z = r/σ
"""
import math

from . import common as K

WIN = {"5m": 300, "1h": 3600, "1d": None}


def _median(xs):
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def lr(p0, p1):
    """로그 수익률. 가격이 0 이하(예: 2020-04-20 WTI 선물)면 정의되지 않으므로 None."""
    return math.log(p1 / p0) if p0 and p1 and p0 > 0 and p1 > 0 else None


def robust_sigma(rets):
    if not rets:
        return None
    m = _median(rets)
    mad = _median([abs(x - m) for x in rets])
    return 1.4826 * mad if mad > 0 else None


class Post:
    def __init__(self, assets, tier1_events):
        p = K.cfg()["post"]
        self.assets = assets
        self.ndays, self.nmin, self.scan = p["sigma_days"], p["sigma_min"], p["sigma_scan_days"]
        self.memo = {}
        # 자산별 '1등급 예정 이벤트가 있던 거래일' (σ 추정에서 제외, 설계 3.1-5)
        self.t1 = {}
        for k, a in assets.items():
            days = set()
            for ts in tier1_events:
                if a.session.kind == "24x7":
                    days.add(K.utc_day(ts))
                else:
                    tp = ts if a.session.is_open(ts) else a.session.next_open(ts)
                    if tp:
                        days.add(a.session.trading_day(tp))
            self.t1[k] = days

    # ------------------------------------------------------------ 공개 함수
    def reaction(self, key, t, w):
        a = self.assets[key]
        if t > K.now():
            return None
        first = None  # σ를 못 구한 결과는 더 굵은 봉으로 다시 시도하고, 끝까지 없으면 이것을 돌려준다
        if w in ("5m", "1h"):
            wsec = WIN[w]
            for s in a.series:
                if s.iv <= wsec and s.covers(t - 3 * 86400, t + wsec):
                    r = self._intraday(a, s, t, w, wsec)
                    if r and r["z"] is not None:
                        return r
                    first = first or r
            return first
        for s in a.series:
            if s.covers(t - 3 * 86400, t + 3600):
                r = self._intraday(a, s, t, "1d", None)
                if r and r["z"] is not None:
                    return r
                first = first or r
        r = self._daily(a, t)
        return r if r and r["z"] is not None else (first or r)

    # ------------------------------------------------------------ 분봉
    def _intraday(self, a, s, t, w, wsec):
        sess = a.session
        if s.open_at(t):
            tp, mode = t, "in"
        else:
            tp, mode = s.next_start(t), "gap"
            if tp is None or tp - t > 5 * 86400:
                return None
        if w == "1d":
            end = tp + 86400 if sess.kind == "24x7" else sess.close_ts(sess.trading_day(tp))
        else:
            end = tp + wsec
        if end <= tp or end > s.ends[-1]:
            return None
        p0 = s.price_at(tp)
        p1 = s.price_at(end, after=tp)
        r = lr(p0, p1)
        if r is None:
            return None
        sig, n = self._sigma_intraday(a, s, tp, end - tp, mode, w)
        return {"z": r / sig if sig else None, "r": r, "sigma": sig, "n": n, "tp": tp, "end": end, "mode": mode,
                "src": s.name, "approx": False}

    def _sigma_intraday(self, a, s, tp, dur, mode, w):
        sess = a.session
        if sess.kind == "24x7":
            key = (a.key, s.name, w, mode, tp)
        else:
            day = sess.trading_day(tp)
            delta = sess.close_ts(day) - tp
            key = (a.key, s.name, w, mode, delta, day)
        if key in self.memo:
            return self.memo[key]
        rets = []
        t1 = self.t1[a.key]
        if sess.kind == "24x7":
            # 24시간 시장: 같은 요일·같은 시각(주 168칸 버킷). 1일 창이 주말로 넘어가는 경우까지 같은 조건끼리 비교된다.
            for j in range(1, self.ndays * 2):
                tk = tp - j * 7 * 86400
                if tk < s.starts[0]:
                    break
                if K.utc_day(tk) in t1:
                    continue
                x = lr(s.price_at(tk), s.price_at(tk + dur, after=tk))
                if x is not None:
                    rets.append(x)
                if len(rets) >= self.ndays:
                    break
        else:
            for k in sess.prev_days(day, self.scan):
                if k in t1:
                    continue
                tk = sess.close_ts(k) - delta
                if tk < s.starts[0]:
                    break
                if mode == "in" and not s.open_at(tk):
                    continue
                x = lr(s.price_at(tk), s.price_at(tk + dur, after=tk))
                if x is not None:
                    rets.append(x)
                if len(rets) >= self.ndays:
                    break
        out = (robust_sigma(rets), len(rets)) if len(rets) >= self.nmin else (None, len(rets))
        self.memo[key] = out
        return out

    # ------------------------------------------------------------ 일봉(분봉이 없는 기간)
    def _daily(self, a, t):
        sess = a.session
        if sess.kind == "24x7":
            day = K.utc_day(t)
            mode = "gap" if t == K.parse_iso(day) else "in"
            tp = t
        elif sess.is_open(t):
            tp, mode = t, "in"
            day = sess.trading_day(t)
        else:
            tp, mode = sess.next_open(t), "gap"
            if tp is None:
                return None
            day = sess.trading_day(tp)
        prev = sess.prev_days(day, 1)
        if not prev or a.daily_close(day) is None:
            return None
        p0, p1 = a.daily_close(prev[0]), a.daily_close(day)
        r = lr(p0, p1)
        if r is None or sess.close_ts(day) > K.now():
            return None
        key = (a.key, "daily", day)
        if key not in self.memo:
            rets = []
            t1 = self.t1[a.key]
            days = sess.prev_days(day, self.scan + 1)
            for i in range(len(days) - 1):
                k, kp = days[i], days[i + 1]
                if k in t1:
                    continue
                x = lr(a.daily_close(kp), a.daily_close(k))
                if x is not None:
                    rets.append(x)
                if len(rets) >= self.ndays:
                    break
            self.memo[key] = (robust_sigma(rets), len(rets)) if len(rets) >= self.nmin else (None, len(rets))
        sig, n = self.memo[key]
        # 장중에 나온 이벤트인데 일봉밖에 없으면 P0 이 이벤트보다 이른 가격(전일 종가)이다 → approx 표시
        return {"z": r / sig if sig else None, "r": r, "sigma": sig, "n": n, "tp": tp, "end": sess.close_ts(day),
                "mode": mode, "src": "daily", "approx": mode == "in"}


def concurrency(items):
    """items: [(tp, end, idx)] 한 자산·한 창. 반응 창이 겹치면 같은 묶음. 반환 {idx: (group_id, size)}."""
    items = sorted(items)
    out, group, gid, max_end = {}, [], 0, None
    for tp, end, idx in items:
        if group and tp <= max_end:
            group.append(idx)
            max_end = max(max_end, end)
            continue
        for g in group:
            out[g] = (gid, len(group))
        gid += 1
        group, max_end = [idx], end
    for g in group:
        out[g] = (gid, len(group))
    return out

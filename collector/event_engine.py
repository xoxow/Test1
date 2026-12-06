#!/usr/bin/env python3
"""뉴스·지표 중요도 엔진 실행기 (설계: docs/news-filter-design.md).

  python collector/event_engine.py --fetch     분봉·FOMC 일정 받기
  python collector/event_engine.py --build     이벤트 모으기 → 사전·사후 점수 → 워크포워드 검증 → 보고서
  python collector/event_engine.py --daily     위 둘 다 (GitHub Actions 매일 실행)
  옵션 --unseal   마지막 1년(봉인 구간)까지 평가. 설계를 확정한 뒤 한 번만 쓴다.

결과 data/events/
  scheduled.csv        예정 이벤트 (시각 품질 포함)
  gdelt_events.jsonl   GDELT 기사를 묶은 비예정 이벤트
  pairs.csv            (이벤트, 자산) 쌍마다 사전 신호·점수, 5분·1시간·1일 반응 z, 동시 이벤트 수
  report.json / .md    워크포워드 검증 결과, 기준선 비교, 채택 여부
  trials.json          설정을 바꿔 다시 돌린 기록(시도 횟수)
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from evengine import calendar, common as K, intraday, learn, pipeline, post  # noqa: E402


def fetch(max_minutes):
    intraday.ensure_daily()
    fails = intraday.fetch_all(max_minutes=max_minutes)
    raw = calendar.FOMC_RAW
    if not os.path.exists(raw) or time.time() - os.path.getmtime(raw) > 6 * 86400:
        try:
            calendar.fetch_fomc()
        except Exception as e:  # noqa: BLE001
            fails.append(f"FOMC 일정: {e}")
    return fails


def pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def num(x, nd=3):
    return "—" if x is None else f"{x:.{nd}f}"


def write_report(res_solo, res_all, nulls, trials, counts):
    big = K.cfg()["post"]["big"]
    k = K.cfg()["learn"]["k"]
    rep = {"built": K.iso(K.now()), "counts": counts, "null_rate": nulls, "trials": trials,
           "solo": {a: b for a, b in res_solo.items() if not a.startswith("_")},
           "all_weighted": {a: b for a, b in res_all.items() if a in ("pooled", "n_test", "adopt", "folds_won")}}
    rep["solo"].pop("_oos", None)
    with open(os.path.join(K.EV, "report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)

    L = ["# 중요도 엔진 검증 보고서", "", f"생성 {rep['built']} · 설계 문서 `docs/news-filter-design.md`", ""]
    L += ["## 데이터 범위", "", "| 항목 | 수 |", "|---|---|"] + [f"| {a} | {b} |" for a, b in counts.items()] + [""]
    L += ["## 결론", ""]
    p = res_solo.get("pooled")
    if not p:
        L += ["시험할 수 있는 분기가 아직 없다(학습 표본 부족 또는 전부 봉인). 아래 분기표의 '상태'를 보라.", ""]
    else:
        ok = res_solo.get("adopt")
        c = res_solo.get("adopt_conditions")
        L += [f"- 학습 가중치 **{'채택' if ok else '미채택'}** — 조건: B1보다 합친 ρ가 높음 {'✔' if c[0] else '✘'}, "
              f"부트스트랩 95% 구간이 0 초과 {'✔' if c[1] else '✘'}, 분기 절반 이상에서 B1 이상 {'✔' if c[2] else '✘'}"
              f" ({res_solo['folds_won'][0]}/{res_solo['folds_won'][1]})",
              f"- 미채택이면 화면 필터는 **B1(1등급 예정 지표만)** 또는 B2(손 설정 가중치)를 쓴다.",
              f"- 시험 행 {res_solo['n_test']}개 (단독 이벤트만, 라벨 = 점수 시각부터 1일 반응 |z| ≥ {big:g})", ""]
        L += ["| 점수 | 스피어만 ρ | 월별 상위 %d 적중률 | 월별 상위 %d 재현율 | AUC | 큰 반응 비율 |" % (k, k), "|---|---|---|---|---|---|"]
        names = {"LRN": "학습 가중치", "B0": "B0 관련성만", "B1": "B1 1등급 예정 지표만", "B2": "B2 손 설정 가중치", "B3": "B3 확산만"}
        for key, nm in names.items():
            m = p[key]
            L.append(f"| {nm} | {num(m['spearman'])} | {pct(m['precision_at_k'])} | {pct(m['recall_at_k'])} | {num(m['auc'])} | {pct(m['base_rate'])} |")
        ci = res_solo["bootstrap_LRN_minus_B1"]
        L += ["", f"학습 − B1 차이의 95% 구간(주 단위 블록 부트스트랩): ρ {ci['spearman'] and [round(x, 3) for x in ci['spearman']]}, "
                  f"적중률 {ci['precision_at_k'] and [round(x, 3) for x in ci['precision_at_k']]}", ""]
        pa = res_all.get("pooled")
        if pa:
            L += [f"참고(동시 이벤트 포함, 시험 {res_all['n_test']}행): 학습 ρ {num(pa['LRN']['spearman'])}, B1 ρ {num(pa['B1']['spearman'])}", ""]
        L += ["### 보정표 (학습 점수 10분위)", "", "| 분위 | 행 | 평균 점수 | 평균 \\|z\\| | 큰 반응 비율 |", "|---|---|---|---|---|"]
        L += [f"| {b['bin']} | {b['n']} | {b['score_mean']:.3f} | {b['absz_mean']:.2f} | {pct(b['big_rate'])} |" for b in res_solo["calibration"]]
        L += [""]
    fm = res_solo.get("final_model")
    if fm:
        L += ["## 최종 가중치 (봉인 구간 전까지의 라벨로 학습)", "",
              f"학습 행 {fm['n']}, 규제 λ {fm['lambda']}. 음수 계수(무시하고 0으로 둠): {', '.join(fm['negative']) or '없음'}", "",
              "| 신호 | 표준화 계수 | 음수 제외 정규화 가중치 |", "|---|---|---|"]
        for n, v in fm["coef_standardized"].items():
            L.append(f"| {n} | {v} | {fm['weights_nonneg'].get(n, '')} |")
        L += [""]
    L += ["## 무작위 시각의 큰 반응 비율 (귀무 비율)", "", "적중률이 이 값보다 높아야 의미가 있다.", "", "| 자산 | 표본 | \\|z\\|≥2 비율 |", "|---|---|---|"]
    L += [f"| {a} | {v['n']} | {pct(v['big_rate'])} |" for a, v in nulls.items()] + [""]
    L += ["## 분기별 (워크포워드)", "", "| 분기 | 학습 행(양성) | 시험 행 | 상태 | 학습 ρ | B1 ρ | 학습 적중률 | B1 적중률 |", "|---|---|---|---|---|---|---|---|"]
    for f in res_solo["folds"]:
        a, b = f.get("LRN") or {}, f.get("B1") or {}
        L.append(f"| {f['quarter']} | {f['train']}({f['train_pos']}) | {f['test']} | {f['status']} | {num(a.get('spearman'))} | "
                 f"{num(b.get('spearman'))} | {pct(a.get('precision_at_k'))} | {pct(b.get('precision_at_k'))} |")
    L += ["", f"시도 횟수(설정이 바뀐 실행 수): **{trials}**. 봉인 시작 {res_solo.get('seal_from')}.", ""]
    L += ["## 해석할 때 주의", "",
          "- 사후 반응은 시간상 가깝다는 사실일 뿐 원인이라는 증거가 아니다(설계 3.4).",
          "- 고용보고서·실업수당 청구 날짜는 규칙 추정이다(time_quality=rule). 실제 일정과 다른 달이 있다.",
          "- 과거 CPI 발표일은 없다(BLS 웹사이트가 자동 접근을 막음). 수집기가 새 값을 처음 본 날부터만 감지한다.",
          "- 서프라이즈(f2)는 최초 발표치가 쌓인 뒤에야 계산된다. 그 전에는 결측이다.",
          "- 확산(f6)은 GDELT를 수집하기 시작한 뒤의 이벤트에만 있다(누출 점검 L5).", ""]
    with open(os.path.join(K.EV, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L))


def build(unseal):
    calendar.build()
    evs, rows, assets = pipeline.run()
    lr = learn.load_rows()
    import copy
    res_solo = learn.walk_forward(copy.deepcopy(lr), unseal=unseal, variant="solo")
    res_all = learn.walk_forward(copy.deepcopy(lr), unseal=unseal, variant="all")
    tier1 = [e["tau"] for e in evs if e["kind"] == "scheduled" and e["tier"] == 1]
    nulls = learn.null_rate(post.Post(assets, tier1), assets, K.cfg()["post"]["big"])
    trials = learn.trials_log(res_solo)
    counts = {"예정 이벤트": sum(e["kind"] == "scheduled" for e in evs), "GDELT 비예정 이벤트": sum(e["kind"] == "gdelt" for e in evs),
              "위키백과 당시 판 항목": sum(e["kind"] == "wiki" for e in evs), "(이벤트, 자산) 쌍": len(rows),
              "1일 반응 z 있음": sum(r.get("1d_z") is not None for r in rows),
              "1시간 반응 z 있음": sum(r.get("1h_z") is not None for r in rows),
              "5분 반응 z 있음": sum(r.get("5m_z") is not None for r in rows),
              "검증 라벨 있음": len(lr), "검증 라벨 중 단독 이벤트": sum(r["conc"] == 1 for r in lr)}
    write_report(res_solo, res_all, nulls, trials, counts)
    # 화면용: 워크포워드 시험 구간에서 나온 학습 점수(그 시점 이전 데이터로만 학습한 모델의 예측)
    oos = {(i, a): p for i, a, p in res_all.get("_oos", [])}
    oos.update({(i, a): p for i, a, p in res_solo.get("_oos", [])})
    K.write_csv(os.path.join(K.EV, "scores_oos.csv"), [{"event_id": i, "asset": a, "lrn": f"{p:.4f}"} for (i, a), p in sorted(oos.items())],
                ["event_id", "asset", "lrn"])
    K.log("  보고서 data/events/report.md")
    return res_solo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--daily", action="store_true")
    ap.add_argument("--unseal", action="store_true")
    ap.add_argument("--max-minutes", type=float, default=20)
    a = ap.parse_args()
    os.makedirs(K.EV, exist_ok=True)
    fails = []
    if a.fetch or a.daily:
        fails = fetch(a.max_minutes)
    if a.build or a.daily:
        build(a.unseal)
    if fails:
        K.log("실패: " + "; ".join(fails))


if __name__ == "__main__":
    main()

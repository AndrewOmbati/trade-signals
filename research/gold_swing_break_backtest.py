"""4H swing-break setup (the daily brief's discretionary "idea 1", 30 Nov 2026), turned into fixed rules.

    python research/gold_swing_break_backtest.py h1.csv [more_h1.csv ...]

Every weekday at 07:00 UTC (the brief's run time), using completed bars only:
  - daily trend from the 50/200-day EMAs (down -> look for sells, up -> buys)
  - latest confirmed 4H swing low (fractal, 2 bars each side, last 60 bars), price still above it (a bounce)
  - SELL STOP at that swing low, valid 24h
  - stop: just above max(1H EMA20, 4H EMA50)  ["ema", as in the brief]  or above the latest 4H swing high ["swing"]
  - target: the next 4H swing low below the entry ["swing", as in the brief], else the 20-day low; or 2R ["2r"]
  - the brief's own checks: reward:risk >= 1.5, stop 0.2-2.5 daily ATR, entry within 1.5 daily ATR of price
Buys mirror this in an uptrend. 1H bars give the path: stop before target, the fill bar can only stop out,
120h time exit (as the journal grades). One trade at a time. R = profit / initial risk after $0.60/oz.

Result (30 Nov 2026, 1H data Jan 2020 - Nov 2026): NO EDGE SHOWN. The brief's exact rules (sells, EMA stop, swing
target) fired only 14 times: 43% win, +0.07R avg, +1.0R total, PF 1.12 (0.97 at 2.5x costs); lost in 2021 and
2022, won in 2026. Too few trades to call it an edge. No variant was positive both before and after the cut on
the sell side. Treat these ideas as untested guesses, not a system.
"""
import itertools
import sys
from dataclasses import dataclass

import numpy as np
import pandas as pd

sys.path.insert(0, ".")
from gold_agent import indicators as ind  # noqa: E402
from signals.gold_pullback import clean, summary  # noqa: E402


@dataclass
class P:
    stop: str = "ema"        # "ema" | "swing"
    target: str = "swing"    # "swing" | "2r"
    sides: str = "both"      # "both" | "short" | "long"
    buffer: float = 0.05     # stop buffer in daily ATRs
    expiry_h: int = 24
    max_hold_h: int = 120
    cost: float = 0.60


def fractals(h4: pd.DataFrame, k: int = 2):
    hi, lo = h4.high.to_numpy(), h4.low.to_numpy()
    n = len(h4)
    is_h = np.zeros(n, bool)
    is_l = np.zeros(n, bool)
    for i in range(k, n - k):
        is_h[i] = hi[i] == hi[i - k:i + k + 1].max()
        is_l[i] = lo[i] == lo[i - k:i + k + 1].min()
    return is_h, is_l


def plans(h1: pd.DataFrame, p: P) -> pd.DataFrame:
    d1 = h1.groupby(h1.index.normalize()).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                              close=("close", "last"))
    d1 = d1[d1.index.dayofweek < 5]
    de50, de200, datr = ind.ema(d1.close, 50), ind.ema(d1.close, 200), ind.atr(d1, 14)
    lo20 = d1.low.rolling(20).min()
    hi20 = d1.high.rolling(20).max()
    h4 = h1.resample("4h").agg({"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
    h4e50 = ind.ema(h4.close, 50)
    h1e20 = ind.ema(h1.close, 20)
    is_h, is_l = fractals(h4)
    h4_end = h4.index + pd.Timedelta(hours=4)
    rows = []
    for d in d1.index[220:]:
        t = d + pd.Timedelta(hours=7)
        prev = d1.index[d1.index < d]
        if not len(prev):
            continue
        pd_ = prev[-1]
        e50, e200, atr = de50[pd_], de200[pd_], datr[pd_]
        side = -1 if e50 < e200 else 1
        if (p.sides == "short" and side > 0) or (p.sides == "long" and side < 0):
            continue
        n4 = int(np.searchsorted(h4_end, t, side="right"))  # completed 4H bars
        if n4 < 70:
            continue
        lo0 = max(0, n4 - 60)
        # a fractal at bar i is confirmed once bars i+1, i+2 are complete -> i <= n4 - 3
        cand = range(lo0 + 2, n4 - 2)
        sl = [h4.low.iloc[i] for i in cand if is_l[i]]
        sh = [h4.high.iloc[i] for i in cand if is_h[i]]
        if not sl or not sh:
            continue
        n1 = int(np.searchsorted(h1.index, t, side="left"))  # 1H bars that started before t
        if n1 < 30:
            continue
        price = h1.close.iloc[n1 - 1]
        e20, h4m = h1e20.iloc[n1 - 1], h4e50.iloc[n4 - 1]
        if side < 0:
            entry = sl[-1]
            if price <= entry:
                continue  # already broken: not a bounce
            stop = (max(e20, h4m) if p.stop == "ema" else sh[-1]) + p.buffer * atr
            below = [x for x in sl if x < entry - 0.05 * atr]
            tgt = max(below) if below else (lo20[pd_] if lo20[pd_] < entry - 0.05 * atr else np.nan)
        else:
            entry = sh[-1]
            if price >= entry:
                continue
            stop = (min(e20, h4m) if p.stop == "ema" else sl[-1]) - p.buffer * atr
            above = [x for x in sh if x > entry + 0.05 * atr]
            tgt = min(above) if above else (hi20[pd_] if hi20[pd_] > entry + 0.05 * atr else np.nan)
        risk = side * (entry - stop)
        if risk <= 0:
            continue
        if p.target == "2r":
            tgt = entry + side * 2 * risk
        if np.isnan(tgt):
            continue
        rr = side * (tgt - entry) / risk
        if rr < 1.5 or not (0.2 * atr <= risk <= 2.5 * atr) or abs(entry - price) > 1.5 * atr:
            continue
        rows.append({"t": t, "side": side, "entry": entry, "stop": stop, "target": tgt, "price": price, "atr": atr})
    return pd.DataFrame(rows)


def run(h1: pd.DataFrame, p: P) -> pd.DataFrame:
    pl = plans(h1, p)
    idx = h1.index
    o, h, l, c = (h1[k].to_numpy() for k in ("open", "high", "low", "close"))
    trades, free_at = [], idx[0]
    for _, r in pl.iterrows():
        if r.t < free_at:
            continue
        a = int(np.searchsorted(idx, r.t, side="left"))
        b = int(np.searchsorted(idx, r.t + pd.Timedelta(hours=p.expiry_h), side="left"))
        s, e0, st, tg = int(r.side), r.entry, r.stop, r.target
        fill = None
        for i in range(a, min(b, len(idx))):
            if (l[i] <= e0) if s < 0 else (h[i] >= e0):
                fill, entry = i, (min(o[i], e0) if s < 0 else max(o[i], e0))
                break
        if fill is None:
            continue
        risk = s * (entry - st)
        if risk <= 0:
            continue  # gapped through the stop
        end = int(np.searchsorted(idx, idx[fill] + pd.Timedelta(hours=p.max_hold_h), side="left"))
        end = min(end, len(idx) - 1)
        exit_px, why, j = c[end], "time", end
        for j in range(fill, end + 1):
            if (h[j] >= st) if s < 0 else (l[j] <= st):
                exit_px, why = ((max(o[j], st) if s < 0 else min(o[j], st)) if j > fill else st), "stop"
                break
            if j > fill and ((l[j] <= tg) if s < 0 else (h[j] >= tg)):
                exit_px, why = ((min(o[j], tg) if s < 0 else max(o[j], tg))), "target"
                break
        else:
            j = end
        trades.append({"signal_time": idx[fill], "exit_time": idx[j], "side": s, "entry": entry, "stop": st,
                       "target": tg, "exit": exit_px, "why": why, "risk": risk,
                       "R": (s * (exit_px - entry) - p.cost) / risk})
        free_at = idx[j]
    return pd.DataFrame(trades)


def stats(t: pd.DataFrame, t0, t1) -> dict:
    s = summary(t, max((t1 - t0).days / 7, 1))
    return {k: s.get(k) for k in ("trades", "win_%", "avg_R", "total_R", "PF", "max_DD_R", "worst_streak", "longs", "shorts")}


if __name__ == "__main__":
    h1 = pd.concat([pd.read_csv(f, index_col=0, parse_dates=True) for f in sys.argv[1:]]).sort_index()
    h1 = clean(h1[~h1.index.duplicated(keep="last")])
    t0, t1 = h1.index[0] + pd.Timedelta(days=320), h1.index[-1]
    cut = t0 + (t1 - t0) * 0.6
    print(f"1H {h1.index[0]:%Y-%m-%d} .. {t1:%Y-%m-%d}; trades from {t0:%Y-%m-%d}; tune before {cut:%Y-%m-%d}, test after\n")

    rows = []
    for stp, tgt, sd in itertools.product(["ema", "swing"], ["swing", "2r"], ["short", "long", "both"]):
        t = run(h1, P(stop=stp, target=tgt, sides=sd))
        i, o = t[t.signal_time < cut], t[t.signal_time >= cut]
        si, so, sa = stats(i, t0, cut), stats(o, cut, t1), stats(t, t0, t1)
        rows.append({"stop": stp, "target": tgt, "sides": sd, "n_in": si["trades"], "avgR_in": si.get("avg_R"),
                     "PF_in": si.get("PF"), "n_out": so["trades"], "avgR_out": so.get("avg_R"), "PF_out": so.get("PF"),
                     "n_all": sa["trades"], "avgR_all": sa.get("avg_R"), "total_R": sa.get("total_R"),
                     "maxDD": sa.get("max_DD_R")})
    print(pd.DataFrame(rows).to_string(index=False))

    p = P(stop="ema", target="swing", sides="short")  # the brief's idea exactly, sells only
    t = run(h1, p)
    print(f"\nTHE BRIEF'S RULES, SELLS ONLY {p}:\n ", stats(t, t0, t1))
    t["year"] = t.signal_time.dt.year
    print(t.groupby("year").R.agg(["count", "mean", "sum"]).round(2).T.to_string())
    print(t.groupby("why").R.agg(["count", "mean"]).round(2).to_string())
    for k in (2.5,):
        print(f"  at {k}x costs:", stats(run(h1, P(**{**p.__dict__, "cost": 0.6 * k})), t0, t1))
    print("\nlast 8 sells:")
    print(t.tail(8)[["signal_time", "entry", "stop", "target", "exit", "why", "R"]].to_string(index=False))

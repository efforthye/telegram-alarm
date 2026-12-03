#!/usr/bin/env python3
"""단타 타점 (RichClub 0618_2 메모: 스토캐스틱 slow 3개 매매법).

스토캐스틱 slow 5 / 10 / 20 (K는 3봉 평활, D는 K의 3봉 평균)
매수 (모두 만족):
  1번 선(5)  K >= 80 (과열)
  2번 선(10) K > D (정배열)
  3번 선(20) 이번 봉에서 골든크로스 (K가 D를 위로 돌파)
  캔들이 이평선(20) 위, 양봉
"확실한 것만" 추가 필터 (메모 0625_1, 0617):
  RSI(9)가 최근 3봉 안에 70 위에서 꺾여 내려오지 않음, RSI 고점이 낮아지는 중이 아님
  거래량이 20봉 평균 이상
  일봉: 침체 아님(선행스팬 역배열+구름 아래 아님), 종가가 일봉 20일선 위
매도: 3번 선(20) 데드크로스 (또는 손절: 진입 직전 5봉 저점 -0.5% 이탈)
"""


def sma(x, n):
    out = [None] * len(x)
    s = 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def sma_opt(x, n):
    out = [None] * len(x)
    for i in range(len(x)):
        w = x[max(0, i - n + 1):i + 1]
        if len(w) == n and None not in w:
            out[i] = sum(w) / n
    return out


def stoch(h, lo, c, n):
    raw = [None] * len(c)
    for t in range(n - 1, len(c)):
        hh, ll = max(h[t - n + 1:t + 1]), min(lo[t - n + 1:t + 1])
        raw[t] = (c[t] - ll) / (hh - ll) * 100 if hh > ll else 50
    k = sma_opt(raw, 3)
    return k, sma_opt(k, 3)


def rsi(c, n=9):
    out = [None] * len(c)
    if len(c) <= n:
        return out
    g = sum(max(c[i] - c[i - 1], 0) for i in range(1, n + 1)) / n
    l = sum(max(c[i - 1] - c[i], 0) for i in range(1, n + 1)) / n  # noqa: E741
    for i in range(n, len(c)):
        if i > n:
            d = c[i] - c[i - 1]
            g = (g * (n - 1) + max(d, 0)) / n
            l = (l * (n - 1) + max(-d, 0)) / n  # noqa: E741
        out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def indicators(rows):
    o = [r[1] for r in rows]
    h = [r[2] for r in rows]
    lo = [r[3] for r in rows]
    c = [r[4] for r in rows]
    v = [r[5] for r in rows]
    return {"o": o, "h": h, "lo": lo, "c": c, "v": v,
            "s5": stoch(h, lo, c, 5), "s10": stoch(h, lo, c, 10), "s20": stoch(h, lo, c, 20),
            "ma20": sma(c, 20), "vma": sma(v, 20), "rsi": rsi(c, 9)}


def check_bar(ind, i, daily_ok=True):
    """i번째 봉의 매수 조건. (모두 통과, [(조건, 통과)])"""
    k5, _ = ind["s5"]
    k10, d10 = ind["s10"]
    k20, d20 = ind["s20"]
    c, o, r = ind["c"], ind["o"], ind["rsi"]
    if i < 30 or None in (k5[i], k10[i], d10[i], k20[i], d20[i], k20[i - 1], d20[i - 1], ind["ma20"][i], r[i]):
        return False, []
    rs = r[i - 12:i + 1]
    peaks = [rs[j] for j in range(1, len(rs) - 1) if rs[j] and rs[j - 1] and rs[j + 1] and rs[j] >= rs[j - 1] and rs[j] >= rs[j + 1]]
    checks = [
        ("1번 선(5) 과열 80 이상", k5[i] >= 80),
        ("2번 선(10) 정배열", k10[i] > d10[i]),
        ("3번 선(20) 골든크로스", k20[i - 1] <= d20[i - 1] and k20[i] > d20[i]),
        ("캔들이 20선 위", c[i] > ind["ma20"][i]),
        ("양봉", c[i] > o[i]),
        ("RSI 70 하방이탈 없음", not any(r[t - 1] and r[t] and r[t - 1] >= 70 > r[t] for t in range(i - 2, i + 1))),
        ("RSI 고점 하락 아님", not (len(peaks) >= 2 and peaks[-1] < peaks[-2] and peaks[-2] >= 65)),
        ("거래량 20봉 평균 이상", ind["v"][i] >= (ind["vma"][i] or 0)),
        ("일봉 추세 양호 (침체 아님, 20일선 위)", daily_ok),
    ]
    return all(ok for _, ok in checks), checks


def exit_index(ind, i):
    """i에서 산 뒤 매도 봉 (3번 선 데드크로스 또는 손절)."""
    k20, d20 = ind["s20"]
    stop = min(ind["lo"][i - 4:i + 1]) * 0.995
    for t in range(i + 1, len(ind["c"])):
        if ind["lo"][t] <= stop:
            return t, stop, "손절"
        if k20[t - 1] is not None and k20[t - 1] >= d20[t - 1] and k20[t] < d20[t]:
            return t, ind["c"][t], "3번 선 데드크로스"
    return None, ind["c"][-1], "보유 중"


# ------------------------------------------------------------------ 봇에서 쓰는 감시 (4시간봉)
# 과거 검증 (2026-12, 코인 45개, 4시간봉 약 330일):
#   메모 5조건 + 60선 위·상승 + RSI·거래량 필터 + 10선 이탈 매도 -> 79건, 승률 39%, 평균 +1.76%
#   1시간봉은 어떤 조합도 평균 손실이라 쓰지 않음
import json  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "scalp.json")


def _rows_4h(X, sym):
    k = X.binance_get(f"/api/v3/klines?symbol={sym}USDT&interval=4h&limit=200")
    now_ms = time.time() * 1000
    return [(datetime.fromtimestamp(x[0] / 1000, timezone.utc).strftime("%m-%d %H시"), float(x[1]), float(x[2]),
             float(x[3]), float(x[4]), float(x[5])) for x in k if x[6] < now_ms]   # 마감된 봉만


def strict_check(ind, i):
    ok, checks = check_bar(ind, i, True)
    if not checks:
        return False, []
    checks = checks[:8]                                     # 일봉 조건 대신 4시간봉 60선 추세
    ma60 = sma(ind["c"], 60)
    trend = bool(ma60[i] and ma60[i - 5] and ind["c"][i] > ma60[i] > ma60[i - 5])
    checks.append(("60선 위, 60선 상승 중", trend))
    return all(v for _, v in checks), checks


def run(notify, HD, X, universe):
    """4시간봉 마감 후 신호 확인 + 보유 중 신호의 매도 확인."""
    try:
        st = json.load(open(STATE))
    except Exception:  # noqa: BLE001
        st = {}
    if not HD.load().get("scalp_on", True):
        return "scalp 꺼짐"
    opened = st.setdefault("open", {})
    seen = st.setdefault("seen", {})
    new, closed = [], []
    # 확실할 때만: BTC 일봉이 60일선 위이고 60일선이 오르는 중일 때만 새 매수 신호
    try:
        bc = [float(r[4]) for r in X.binance_rows("BTC", 200)][:-1]
        gate = len(bc) > 65 and bc[-1] > sum(bc[-60:]) / 60 > sum(bc[-65:-5]) / 60
    except Exception:  # noqa: BLE001
        gate = False
    for sym in universe:
        try:
            rows = _rows_4h(X, sym)
        except Exception:  # noqa: BLE001
            continue
        if len(rows) < 80:
            continue
        ind = indicators(rows)
        i = len(rows) - 1
        last_key = rows[i][0]
        # 보유 중이면 매도 확인
        if sym in opened:
            o = opened[sym]
            ma10 = sma(ind["c"], 10)
            if ind["lo"][i] <= o["stop"]:
                closed.append((sym, o, o["stop"], "손절선 이탈", rows, ind))
            elif ma10[i] and ind["c"][i] < ma10[i]:
                closed.append((sym, o, ind["c"][i], "10선 종가 이탈", rows, ind))
            continue
        if not gate or seen.get(sym) == last_key:
            continue
        seen[sym] = last_key
        ok, checks = strict_check(ind, i)
        if ok:
            stop = min(ind["lo"][i - 4:i + 1]) * 0.995
            opened[sym] = {"entry": ind["c"][i], "stop": stop, "bar": last_key}
            new.append((sym, rows, ind, checks, stop))
    for sym, rows, ind, checks, stop in new:
        c = ind["c"][-1]
        ma10 = sma(ind["c"], 10)[-1]
        body = (f"<b>{sym}</b> 4시간봉 {rows[-1][0]} 마감 {HD.fmt_px({'kind': 'coin'}, c)}\n"
                f"매도선: 10선 {HD.fmt_px({'kind': 'coin'}, ma10)} 종가 이탈\n"
                f"손절: {HD.fmt_px({'kind': 'coin'}, stop)} ({(stop / c - 1) * 100:+.1f}%)\n"
                "조건 9개 모두 통과 (메모: 스토캐스틱 5/10/20 매매법)\n"
                "참고: 과거 330일 검증 승률 39%, 평균 +1.76% (확정 수익 아님)")
        notify(f"단타 타점: {sym}", body,
               photo=HD.make_chart(rows, sym, "4시간봉", note="단타 매수 자리", show=80,
                                   extra_lines={"손절": stop, "10일선": ma10}, mark=(len(rows) - 1, "매수"),
                                   checks=checks) if hasattr(HD, "make_chart") else None)
    for sym, o, px, why, rows, ind in closed:
        r = (px / o["entry"] - 1) * 100
        notify(f"단타 매도: {sym}",
               f"<b>{sym}</b> {why}\n매수 {HD.fmt_px({'kind': 'coin'}, o['entry'])} ({o['bar']}) -> "
               f"{HD.fmt_px({'kind': 'coin'}, px)}, {r:+.1f}%",
               photo=HD.make_chart(rows, sym, "4시간봉", note=why, show=80, mark=(len(rows) - 1, "매도")))
        opened.pop(sym, None)
    json.dump(st, open(STATE, "w"), ensure_ascii=False)
    return f"scalp 신호 {len(new)}, 매도 {len(closed)}, 보유 {len(opened)}"

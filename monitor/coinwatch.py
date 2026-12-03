#!/usr/bin/env python3
"""여러 코인 지지선 감시 (5분마다 bot.py 가 호출).

대상: 업비트/빗썸 원화 마켓에 있고 바이낸스 24시간 거래대금 500만 달러 이상인 코인
지지선: 최근 20개 확정 일봉의 저점 중 가장 낮은 값 (최근 2일 제외)
신호 (코인별, 신호별 하루 1번):
  지지 이탈: 현재가가 지지선보다 0.5% 이상 아래
  지지 회복: 이탈했던 코인이 지지선보다 0.5% 이상 위로 회복  (메모: 다시 볼 자리)
  쌍바닥 확인: 일봉 기준 (하루 1번, 09:10 KST 이후)
일봉은 6시간마다 다시 받고, 현재가는 5분마다 한 번에 받는다.
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import holdings as HD  # noqa: E402

X, S = HD.X, HD.S
KST = timezone(timedelta(hours=9))
STATE = os.path.join(HERE, "coinwatch.json")
MIN_QV = 5_000_000
EXCLUDE = {"USDC", "FDUSD", "TUSD", "DAI", "USDE", "USDP", "EUR", "PAXG", "XAUT", "WBTC", "WBETH", "USD1",
           "RLUSD", "PYUSD", "BFUSD", "XUSD", "AEUR", "EURI"}
_cache = {"universe": None, "uni_t": 0, "daily": {}, "daily_t": {}}


def _get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "monitor"}), timeout=20) as r:
        return json.load(r)


def universe():
    if _cache["universe"] and time.time() - _cache["uni_t"] < 6 * 3600:
        return _cache["universe"]
    kr = set(HD.upbit_markets())
    try:
        kr |= {m["market"].split("-")[1] for m in _get("https://api.bithumb.com/v1/market/all")
               if m["market"].startswith("KRW-")}
    except Exception:  # noqa: BLE001
        pass
    tick = X.binance_get("/api/v3/ticker/24hr")
    out = []
    for t in tick:
        s = t["symbol"]
        if not s.endswith("USDT"):
            continue
        base = s[:-4]
        if base in EXCLUDE or base.endswith(("UP", "DOWN")) or not base.isascii() or base not in kr:
            continue
        if float(t["quoteVolume"]) >= MIN_QV:
            out.append(base)
    _cache["universe"], _cache["uni_t"] = out, time.time()
    return out


def daily(sym):
    if sym in _cache["daily"] and time.time() - _cache["daily_t"].get(sym, 0) < 6 * 3600:
        return _cache["daily"][sym]
    rows = X.binance_rows(sym, 200)
    cut = datetime.now(timezone.utc).timestamp()
    conf = [(datetime.fromtimestamp(int(r[0]) / 1000, timezone.utc).strftime("%Y-%m-%d"),) + tuple(r[1:])
            for r in rows if int(r[0]) / 1000 + 86400 < cut]
    _cache["daily"][sym], _cache["daily_t"][sym] = conf, time.time()
    return conf


def support(rows):
    w = rows[-22:-2]
    return min(r[3] for r in w) if len(w) >= 15 else None


def link(sym):
    return f'<a href="https://upbit.com/exchange?code=CRIX.UPBIT.KRW-{sym}">{sym}</a>'


def fmt(x):
    return f"${x:,.6g}"


def run(notify):
    try:
        st = json.load(open(STATE))
    except Exception:  # noqa: BLE001
        st = {}
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    coins = st.setdefault("coins", {})
    syms = universe()
    prices = {p["symbol"][:-4]: float(p["price"]) for p in X.binance_get("/api/v3/ticker/price")
              if p["symbol"].endswith("USDT")}
    btc = daily("BTC")
    bc = [r[4] for r in btc]
    gate = len(bc) > 65 and bc[-1] > sum(bc[-60:]) / 60 > sum(bc[-65:-5]) / 60
    broke, recovered, dbl = [], [], []
    for sym in syms:
        px = prices.get(sym)
        if not px:
            continue
        try:
            rows = daily(sym)
        except Exception:  # noqa: BLE001
            continue
        sup = support(rows)
        if not sup:
            continue
        c = coins.setdefault(sym, {})
        sent = c.setdefault("sent", {})
        sent = {k: v for k, v in sent.items() if v == today}
        c["sent"] = sent
        if "below" not in c:                       # 처음 본 코인은 상태만 기록
            c["below"] = px < sup * 0.995
        elif not c["below"] and px < sup * 0.995:
            c["below"], c["broke_at"] = True, sup
            if sent.get("broke") != today:
                sent["broke"] = today
                broke.append((sym, px, sup))
        elif c["below"] and px > c.get("broke_at", sup) * 1.02:
            c["below"] = False
            if sent.get("recover") != today:
                sent["recover"] = today
                recovered.append((sym, px, c.get("broke_at", sup)))
        # 쌍바닥: 하루 1번 (09:10 이후)
        if now.hour * 100 + now.minute >= 910 and c.get("dbl_day") != today and len(rows) >= 130:
            c["dbl_day"] = today
            try:
                a = S.analyze(rows, fast=True)
                if a and "쌍바닥 확인" in a.get("domain_hits", []):
                    dbl.append((sym, rows[-1][4], a))
            except Exception:  # noqa: BLE001
                pass
    # 알림 줄이기: 하락장(BTC 60일선 아래)에는 회복/쌍바닥 안 보냄 (메모: 침체 구간은 매매 X)
    # 지지 이탈은 보유/관심 코인만
    h = HD.load()
    mine = {x.get("symbol") for x in h.get("coins", [])} | {(w.get("symbol") or w.get("code") or "").upper() for w in h.get("watch", [])}
    if not gate:
        recovered, dbl = [], []
    broke = [b for b in broke if b[0] in mine]
    tag = ""
    if recovered:
        lines = [f"{n}. {link(s)}  {fmt(p)}  (지지 {fmt(lv)} 회복, {(p / lv - 1) * 100:+.1f}%)"
                 for n, (s, p, lv) in enumerate(sorted(recovered, key=lambda x: -(x[1] / x[2])), 1)]
        s0, p0, l0 = sorted(recovered, key=lambda x: -(x[1] / x[2]))[0]
        notify(f"코인 지지 회복 {len(recovered)}개", "깨졌던 지지선을 다시 위로 회복 (메모: 다시 볼 자리)\n\n"
               + "\n".join(lines[:15]) + tag,
               photo=HD.make_chart(daily(s0), s0, "일봉", note="지지선 회복. 메모: 다시 볼 자리",
                                   extra_lines={"지지": l0, "알림 현재가": p0}, mark=(len(daily(s0)) - 1, "지지 회복")))
    if dbl:
        lines = [f"{n}. {link(s)}  {fmt(p)}  (6조건 {a['buy_ok']}/6, 침체 {'예' if a['stagnant'] else '아님'})"
                 for n, (s, p, a) in enumerate(dbl, 1)]
        s0, p0, a0 = dbl[0]
        notify(f"코인 쌍바닥 {len(dbl)}개", "일봉 쌍바닥 확인 (오른쪽 저점이 더 높고 넥라인 돌파, 거래량 동반)\n\n"
               + "\n".join(lines[:15]) + tag,
               photo=HD.make_chart(daily(s0), s0, "일봉", a0, note="쌍바닥 확인", mark=(len(daily(s0)) - 1, "쌍바닥")))
    if broke:
        lines = [f"{n}. {link(s)}  {fmt(p)}  (지지 {fmt(lv)} 이탈, {(p / lv - 1) * 100:+.1f}%)"
                 for n, (s, p, lv) in enumerate(sorted(broke, key=lambda x: x[1] / x[2]), 1)]
        notify(f"코인 지지 이탈 {len(broke)}개", "최근 20일 저점(지지선) 아래로 이탈 (메모: 깨지면 그 아래까지 갈 수 있음)\n\n"
               + "\n".join(lines[:15]) + (f"\n외 {len(lines) - 15}개" if len(lines) > 15 else ""), 3,
               photo=HD.make_chart(daily(broke[0][0]) if False else daily(sorted(broke, key=lambda x: x[1] / x[2])[0][0]),
                                   sorted(broke, key=lambda x: x[1] / x[2])[0][0], "일봉",
                                   note="지지선 이탈. 메모: 깨지면 그 아래까지 갈 수 있음",
                                   extra_lines={"지지": sorted(broke, key=lambda x: x[1] / x[2])[0][2]},
                                   mark=(len(daily(sorted(broke, key=lambda x: x[1] / x[2])[0][0])) - 1, "지지 이탈")))
    json.dump(st, open(STATE, "w"), ensure_ascii=False)
    return f"coinwatch {len(syms)}개, 이탈 {len(broke)}, 회복 {len(recovered)}, 쌍바닥 {len(dbl)}"

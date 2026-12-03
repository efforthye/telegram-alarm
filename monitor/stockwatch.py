#!/usr/bin/env python3
"""국내 주식 지지선 감시 (평일 장중 5분마다 bot.py 가 호출).

대상: 코스피200 + 코스닥150 + 관심 종목
지지선: 최근 20개 확정 일봉 저점 중 가장 낮은 값 (최근 2일 제외)
현재가: 네이버 실시간 시세 (한 번에 여러 종목)
신호 (종목별, 신호별 하루 1번):
  지지 이탈 / 지지 회복 (메모: 다시 볼 자리) / 쌍바닥 확인 (장 마감 후 하루 1번)
"""
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import holdings as HD  # noqa: E402

S = HD.S
KST = timezone(timedelta(hours=9))
STATE = os.path.join(HERE, "stockwatch.json")
_cache = {"daily": {}, "t": 0}


def market_open(now):
    hm = now.hour * 100 + now.minute
    return now.weekday() < 5 and 900 <= hm <= 1530


def targets():
    uni = list(HD.UNIVERSE)
    codes = {u["code"] for u in uni}
    uni += [w for w in HD.load().get("watch", []) if w["code"] not in codes]
    return uni


def load_daily(uni, today):
    """확정 일봉 (오늘 봉 제외). 6시간마다 새로."""
    if _cache["daily"] and time.time() - _cache["t"] < 6 * 3600:
        return _cache["daily"]

    def one(u):
        try:
            rows = S.yahoo(u["yahoo"], "1y")
            return u["code"], [r for r in rows if r[0] < today]
        except Exception:  # noqa: BLE001
            return u["code"], []
    with ThreadPoolExecutor(max_workers=5) as ex:
        _cache["daily"] = dict(ex.map(one, uni))
    _cache["t"] = time.time()
    return _cache["daily"]


def live_prices(codes):
    out = {}
    for i in range(0, len(codes), 80):
        q = ",".join(codes[i:i + 80])
        url = f"https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:{q}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=20) as r:
                d = json.loads(r.read().decode("euc-kr", "ignore"))
            for a in d["result"]["areas"][0]["datas"]:
                if a.get("nv"):
                    out[a["cd"]] = float(a["nv"])
        except Exception:  # noqa: BLE001
            continue
    return out


def link(u):
    return f'<a href="https://alphasquare.co.kr/home/stock-summary?code={u["code"]}">{u["name"]}</a>'


def run(notify, force=False):
    now = datetime.now(KST)
    hm = now.hour * 100 + now.minute
    after_close = now.weekday() < 5 and 1540 <= hm <= 1700
    if not (market_open(now) or after_close or force):
        return "stockwatch 장 시간 아님"
    try:
        st = json.load(open(STATE))
    except Exception:  # noqa: BLE001
        st = {}
    today = now.strftime("%Y-%m-%d")
    uni = targets()
    daily = load_daily(uni, today)
    px = live_prices([u["code"] for u in uni])
    k = [r[4] for r in S.yahoo("^KS11", "1y") if r[0] < today]
    gate = len(k) > 65 and k[-1] > sum(k[-60:]) / 60 > sum(k[-65:-5]) / 60
    items = st.setdefault("stocks", {})
    broke, recovered, dbl = [], [], []
    for u in uni:
        rows = daily.get(u["code"]) or []
        p = px.get(u["code"])
        w = rows[-22:-2]
        if not p or len(w) < 15:
            continue
        sup = min(r[3] for r in w)
        c = items.setdefault(u["code"], {})
        sent = {kk: v for kk, v in c.get("sent", {}).items() if v == today}
        c["sent"] = sent
        if market_open(now) or force:
            if "below" not in c:
                c["below"] = p < sup * 0.995
            elif not c["below"] and p < sup * 0.995:
                c["below"], c["broke_at"] = True, sup
                if sent.get("broke") != today:
                    sent["broke"] = today
                    broke.append((u, p, sup))
            elif c["below"] and p > c.get("broke_at", sup) * 1.02:
                c["below"] = False
                if sent.get("recover") != today:
                    sent["recover"] = today
                    recovered.append((u, p, c.get("broke_at", sup)))
        # 쌍바닥: 장 마감 후 하루 1번 (오늘 봉까지 포함해서)
        if after_close and c.get("dbl_day") != today:
            c["dbl_day"] = today
            try:
                full = S.yahoo(u["yahoo"])
                a = S.analyze(full, fast=True) if len(full) >= 130 else None
                if a and "쌍바닥 확인" in a.get("domain_hits", []):
                    dbl.append((u, full[-1][4], a))
            except Exception:  # noqa: BLE001
                pass
    # 알림 줄이기: 코스피 하락 추세면 회복/쌍바닥 안 보냄, 지지 이탈은 보유/관심 종목만
    h = HD.load()
    mine = {x.get("code") for x in h.get("stocks", [])} | {w.get("code") for w in h.get("watch", [])}
    if not gate:
        recovered, dbl = [], []
    broke = [b for b in broke if b[0]["code"] in mine]
    tag = ""
    if recovered:
        lines = [f"{n}. {link(u)}  {p:,.0f}원  (지지 {lv:,.0f} 회복, {(p / lv - 1) * 100:+.1f}%)"
                 for n, (u, p, lv) in enumerate(recovered, 1)]
        u0, p0, l0 = recovered[0]
        r0 = daily.get(u0["code"]) or []
        notify(f"주식 지지 회복 {len(recovered)}종목", "깨졌던 지지선을 다시 위로 회복 (메모: 다시 볼 자리)\n\n"
               + "\n".join(lines[:15]) + (f"\n외 {len(lines) - 15}종목" if len(lines) > 15 else "") + tag,
               photo=HD.make_chart(r0, u0["name"], "일봉 (어제까지)", note="지지선 회복. 메모: 다시 볼 자리",
                                   extra_lines={"지지": l0, "알림 현재가": p0}) if r0 else None)
    if dbl:
        lines = [f"{n}. {link(u)}  {p:,.0f}원  (6조건 {a['buy_ok']}/6, 침체 {'예' if a['stagnant'] else '아님'})"
                 for n, (u, p, a) in enumerate(dbl, 1)]
        u0, p0, a0 = dbl[0]
        notify(f"주식 쌍바닥 {len(dbl)}종목", "일봉 쌍바닥 확인 (오른쪽 저점이 더 높고 넥라인 돌파, 거래량 동반)\n\n"
               + "\n".join(lines[:15]) + tag,
               photo=HD.make_chart(S.yahoo(u0["yahoo"]), u0["name"], "일봉", a0, note="쌍바닥 확인"))
    if broke:
        lines = [f"{n}. {link(u)}  {p:,.0f}원  (지지 {lv:,.0f} 이탈, {(p / lv - 1) * 100:+.1f}%)"
                 for n, (u, p, lv) in enumerate(sorted(broke, key=lambda x: x[1] / x[2]), 1)]
        notify(f"주식 지지 이탈 {len(broke)}종목", "최근 20일 저점(지지선) 아래로 이탈 (메모: 깨지면 그 아래까지 갈 수 있음)\n\n"
               + "\n".join(lines[:15]) + (f"\n외 {len(lines) - 15}종목" if len(lines) > 15 else ""), 3,
               photo=HD.make_chart(daily.get(sorted(broke, key=lambda x: x[1] / x[2])[0][0]["code"]) or [],
                                   sorted(broke, key=lambda x: x[1] / x[2])[0][0]["name"], "일봉 (어제까지)",
                                   note="지지선 이탈. 메모: 깨지면 그 아래까지 갈 수 있음",
                                   extra_lines={"지지": sorted(broke, key=lambda x: x[1] / x[2])[0][2],
                                                "알림 현재가": sorted(broke, key=lambda x: x[1] / x[2])[0][1]}))
    json.dump(st, open(STATE, "w"), ensure_ascii=False)
    return f"stockwatch {len(uni)}종목, 시세 {len(px)}, 이탈 {len(broke)}, 회복 {len(recovered)}, 쌍바닥 {len(dbl)}"

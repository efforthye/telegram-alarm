#!/usr/bin/env python3
"""보유 종목 관리 + 텔레그램 명령 + 매도 신호.

텔레그램 봇 채팅(TELEGRAM_CHAT_ID와 같은 채팅에서 온 메시지만)으로 보내면 반영된다.
  보유 한미사이언스 55200      (매수가 생략하면 현재가로 등록)
  보유 008930 55200
  보유 SOL 85.2               (코인은 심볼)
  삭제 한미사이언스            (또는: 매도완료 한미사이언스)
  목록
  도움말
결과는 알림 주제로 답장한다.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import exits as X  # noqa: E402

S = X.S
KST = timezone(timedelta(hours=9))
HOLD = os.path.join(HERE, "holdings.json")
UNIVERSE = json.load(open(os.path.join(os.path.dirname(S.__file__), "universe.json")))
HELP = ("입력창에 / 를 치면 명령 메뉴가 나와요. 그룹에서는 / 명령만 읽을 수 있어요.\n"
        "\n"
        "<b>종목 검색</b>\n"
        "/search 현대차  (또는 /검색 현대차, 검색 현대차)\n"
        "/search 005380\n"
        "/search SOL\n"
        "/search 팔란티어  (미국 주식: 한글 이름이나 티커 PLTR)\n"
        "\n"
        "<b>보유 종목</b> (매도 신호 감시)\n"
        "/hold 한미사이언스 55200\n"
        "/hold SOL 85.2\n"
        "/del 한미사이언스\n"
        "/list  (보유 종목별 지금 판정)\n"
        "\n"
        "<b>관심 종목</b> (매수 신호 감시)\n"
        "/watch 제닉스로보틱스\n"
        "/unwatch 제닉스로보틱스\n"
        "/watchlist\n"
        "\n"
        "<b>가격 알림</b> (일봉 종가 기준)\n"
        "/alert SOL 69.7\n"
        "/alert 삼성전자 190000\n"
        "/alerts\n"
        "/unalert SOL\n"
        "\n"
        "매수가를 빼면 현재가로 등록돼요.\n"
        "보통 10초 안에 답장이 와요.")


def load():
    try:
        return json.load(open(HOLD))
    except Exception:  # noqa: BLE001
        return {"stocks": [], "coins": [], "watch": [], "subscribers": [], "pending": {}}


def save(h):
    json.dump(h, open(HOLD, "w"), ensure_ascii=False, indent=1)


# ------------------------------------------------------------------ 종목 찾기
KRX = os.path.join(HERE, "krx_all.json")


def krx_all():
    """KRX 전체 상장 종목 (코스피+코스닥). 7일마다 새로 받는다."""
    import time
    try:
        if time.time() - os.path.getmtime(KRX) < 7 * 86400:
            return json.load(open(KRX))
    except Exception:  # noqa: BLE001
        pass
    out = []
    for mk, suf in (("stockMkt", ".KS"), ("kosdaqMkt", ".KQ")):
        url = f"https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&marketType={mk}"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            html = r.read().decode("euc-kr", "ignore")
        for row in re.findall(r"<tr>(.*?)</tr>", html, re.S):
            c = [x.strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
            if len(c) > 3:
                out.append({"code": c[2], "name": c[0], "yahoo": c[2] + suf})
    if out:
        json.dump(out, open(KRX, "w"), ensure_ascii=False)
        return out
    return json.load(open(KRX)) if os.path.exists(KRX) else []


def find_stock(q):
    q = q.strip()
    norm = norm_name
    for src in (UNIVERSE, krx_all()):
        for u in src:
            names = [u["name"]] + ([u["alias"]] if u.get("alias") else [])
            if q == u["code"] or any(q == n or norm(q) == norm(n) for n in names):
                return {"code": u["code"], "name": u["name"], "yahoo": u["yahoo"]}
    if re.fullmatch(r"[0-9A-Z]{6}", q):
        for suf in (".KS", ".KQ"):
            if S.yahoo(q + suf, "1mo"):
                return {"code": q, "name": q, "yahoo": q + suf}
    return None


KO_EN = [("에스케이", "SK"), ("엘지", "LG"), ("케이티", "KT"), ("씨제이", "CJ"), ("엘에스", "LS"),
         ("에이치디", "HD"), ("지에스", "GS"), ("케이비", "KB"), ("디비", "DB"), ("에이치엘", "HL")]


def norm_name(x):
    t = x.replace(" ", "").upper()
    for ko, en in KO_EN:
        t = t.replace(ko, en)
    return t


def similar_stocks(q, limit=8):
    """철자가 비슷한 종목 (오타 대비)."""
    import difflib
    key = norm_name(q)
    pool = {}
    for src in (UNIVERSE, krx_all()):
        for u in src:
            for n in [u["name"]] + ([u["alias"]] if u.get("alias") else []):
                pool.setdefault(norm_name(n), {"code": u["code"], "name": u["name"], "yahoo": u["yahoo"]})
    hits = difflib.get_close_matches(key, list(pool), n=limit, cutoff=0.6)
    out, seen = [], set()
    for h in hits:
        if pool[h]["code"] not in seen:
            seen.add(pool[h]["code"])
            out.append(pool[h])
    return out


def stock_candidates(q, limit=15):
    """이름 일부로 후보 찾기. 코스피200/코스닥150 종목을 먼저, 그다음 나머지."""
    key = norm_name(q)
    if len(key) < 1:
        return [], 0
    seen, out = set(), []
    for src in (UNIVERSE, krx_all()):
        for u in src:
            names = [u["name"]] + ([u["alias"]] if u.get("alias") else [])
            if any(key in norm_name(n) for n in names) and u["code"] not in seen:
                seen.add(u["code"])
                out.append({"code": u["code"], "name": u["name"], "yahoo": u["yahoo"]})
    out.sort(key=lambda x: (not norm_name(x["name"]).startswith(key), len(x["name"])))
    return out[:limit], len(out)


def upbit_markets():
    """업비트 원화 마켓 {심볼: 한글이름}."""
    try:
        with urllib.request.urlopen(urllib.request.Request("https://api.upbit.com/v1/market/all",
                                                           headers={"User-Agent": "monitor"}), timeout=15) as r:
            return {m["market"][4:]: m["korean_name"] for m in json.load(r) if m["market"].startswith("KRW-")}
    except Exception:  # noqa: BLE001
        return {}


def upbit_rows(sym, count=200):
    url = f"https://api.upbit.com/v1/candles/days?market=KRW-{sym}&count={count}"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "monitor"}), timeout=20) as r:
        k = json.load(r)
    return [(x["candle_date_time_kst"][:10], x["opening_price"], x["high_price"], x["low_price"],
             x["trade_price"], x["candle_acc_trade_volume"]) for x in reversed(k)]


def coin_symbol(q):
    """심볼(SOL) 또는 업비트 한글 이름(솔라나)으로 심볼 찾기."""
    t = q.strip()
    up = upbit_markets()
    if t.upper() in up:
        return t.upper()
    key = t.replace(" ", "")
    for sym, ko in up.items():
        if key == ko.replace(" ", ""):
            return sym
    if not t.isascii() and len(key) >= 2:
        # '엑스알피(리플)' 처럼 괄호 안 이름이나 일부로 찾기 (하나만 맞을 때)
        paren = [sym for sym, ko in up.items() if key in re.findall(r"\(([^)]*)\)", ko)]
        if len(paren) == 1:
            return paren[0]
        hits = [sym for sym, ko in up.items() if key in re.sub(r"[()\s]", "", ko)]
        if len(hits) == 1:
            return hits[0]
    return t.upper() if t.isascii() and find_coin(t) else None


def find_coin(q):
    sym = q.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{2,12}", sym):
        return None
    try:
        X.binance_rows(sym, 2)
        return {"symbol": sym}
    except Exception:  # noqa: BLE001
        return None


def current_price(item):
    if "yahoo" in item:
        rows = S.yahoo(item["yahoo"], "5d")
        return rows[-1][4] if rows else None
    return X.binance_rows(item["symbol"], 1)[-1][4]


# ------------------------------------------------------------------ 차트
CHART = {"path": None}


def make_chart(rows, title, tf, a=None, ex=None, note=None, extra_lines=None, mark=None, checks=None, show=60):
    """조건 목록과 기준선이 들어간 차트 PNG. 실패하면 None."""
    try:
        import charts
    except Exception:  # noqa: BLE001
        return None
    try:
        checks, lines = list(checks or []), {}
        if a:
            checks = list(a["buy_checks"].items()) + [("침체 아님", not a["stagnant"]),
                                                      (f"도메인 점수 3 이상 ({a['domain_score']})", a["domain_score"] >= 3)]
            if a.get("strong_hits"):
                checks += [("강한 자리: " + h, True) for h in a["strong_hits"]]
            lv = a["levels"]
            lines["목표"] = lv["target1"]["price"]
            lines["손절"] = lv["stop"]["price"]
        if ex and ex.get("lines"):
            lines["10일선"] = ex["lines"]["ma10"]
            lines["60일선"] = ex["lines"]["ma60"]
        lines.update(extra_lines or {})
        box = charts.find_box(rows)
        return charts.draw(rows, title, tf, lines, box, mark, checks, note, show=show)
    except Exception:  # noqa: BLE001
        return None


def take_chart():
    p, CHART["path"] = CHART["path"], None
    return p


# ------------------------------------------------------------------ 종목 검색
def _p(x):
    return f"{x:+.1f}%"


def naver_live(rows, code):
    """네이버 실시간 시세로 오늘 일봉을 덮어씀 (야후는 국내 주식이 늦음)."""
    try:
        url = f"https://polling.finance.naver.com/api/realtime?query=SERVICE_ITEM:{code}"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
            d = json.loads(r.read().decode("euc-kr", "ignore"))["result"]["areas"][0]["datas"][0]
        if not d.get("nv") or not d.get("aq"):
            return rows
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone(timedelta(hours=9)))
        if now.weekday() >= 5 or now.hour * 100 + now.minute < 900:
            return rows
        today = now.strftime("%Y-%m-%d")
        bar = (today, float(d["ov"]), float(d["hv"]), float(d["lv"]), float(d["nv"]), float(d["aq"]))
        rows = list(rows)
        if rows and rows[-1][0] == today:
            rows[-1] = bar + tuple(rows[-1][6:])
        else:
            rows.append(bar)
        return rows
    except Exception:  # noqa: BLE001
        return rows


def search_stock(item):
    rows = naver_live(S.yahoo(item["yahoo"]), item["code"])
    a = S.analyze(rows)
    if not a:
        return f"<b>{item['name']}</b>\n데이터가 부족해서 판정할 수 없어요 (상장 기간이 짧음)."
    ex = X.check(rows)
    mk = S.market()
    lv = a["levels"]
    url = f"https://alphasquare.co.kr/home/stock-summary?code={item['code']}"
    core = (not a["stagnant"]) and (a["domain_score"] >= 3 or a["macd_zero_cross"])
    a_pass = a["buy_ok"] == 6 and core
    b_pass = a["bb_ok"] == 3 and not a["stagnant"]
    ok = (a_pass or b_pass) and not a["blockers"]
    if a["stagnant"]:
        verdict = "침체 구간, 매수 대상 아님"
    elif ok and mk["gate_ok"]:
        verdict = "매수 조건 통과"
    elif ok:
        verdict = "종목 조건 통과, 시장 하락 추세라 대기"
    elif a["buy_ok"] >= 5 or a["bb_ok"] >= 2:
        verdict = "근접 (조건 일부 미충족)"
    else:
        verdict = "매수 조건 미충족"
    miss = [k for k, v in a["buy_checks"].items() if not v]
    L = [f'<b><a href="{url}">{item["name"]}</a></b> ({item["code"]})',
         f"{a['date']} 종가 {a['close']:,.0f}원 ({_p(a['chg_pct'])}), 거래대금 {a['trade_value_eok']:,.0f}억",
         "",
         "<b>판정</b>",
         verdict,
         "시장: " + ("상승 추세" if mk["gate_ok"] else "하락 추세 (코스피 60일선 아래 또는 하락 중)"),
         "",
         "<b>조건</b>",
         f"6조건 {a['buy_ok']}/6" + (f" (빠짐: {', '.join(miss)})" if miss else ""),
         f"볼린저/OBV {a['bb_ok']}/3",
         f"도메인 점수 {a['domain_score']}" + (f" ({', '.join(a['domain_hits'])})" if a["domain_hits"] else ""),
         f"RSI {a['indicators']['rsi9']}, 거래량 {a['indicators']['vol_ratio_20']}배"]
    if a.get("strong_hits"):
        L.append("강한 자리: " + ", ".join(a["strong_hits"]))
    if a["warnings"]:
        L += ["", "<b>주의</b>"] + a["warnings"]
    t = lv.get("time", {})
    L += ["", "<b>가격</b>",
          f"목표 {lv['target1']['price']:,} ({lv['target1']['pct']:+.0f}%)",
          f"손절 {lv['stop']['price']:,} ({lv['stop']['pct']:+.0f}%, {lv['stop']['basis']})",
          f"10일선 {lv['exit_line_ma10']['price']:,} ({lv['exit_line_ma10']['pct']:+.0f}%)"]
    if t:
        L.append(f"10일 내 목표 {t['target1']['hit_10d']}%, 손절 {t['stop']['hit_10d']}%")
    L += ["", "<b>보유 중이라면</b>", f"{ex['verdict']}: " + ", ".join(ex["reasons"][:3])]
    CHART["path"] = make_chart(rows, item["name"], "일봉", a, ex, verdict)
    return "\n".join(L)


def search_coin(sym):
    up = upbit_markets()
    name = f"{sym} ({up[sym]})" if sym in up else sym
    src, cur, rows = "바이낸스", "$", []
    try:
        rows = X.binance_rows(sym)
    except Exception:  # noqa: BLE001
        rows = []
    if len(rows) < 90 and sym in up:
        try:
            u = upbit_rows(sym)
            if len(u) > len(rows):
                src, cur, rows = "업비트", "₩", u
        except Exception:  # noqa: BLE001
            pass
    if not rows:
        return f"<b>{name}</b>\n시세를 가져오지 못했어요."
    c = [r[4] for r in rows]
    fmt = (lambda x: f"₩{x:,.0f}" if x >= 100 else f"₩{x:,.4g}") if cur == "₩" else (lambda x: f"${x:,.6g}")
    L = [f"<b>{name}</b>", f"현재가 {fmt(c[-1])}  ({src} 기준)" + ("  업비트 상장" if sym in up else "")]
    if len(c) >= 8:
        L.append(f"7일 {_p((c[-1] / c[-8] - 1) * 100)}" + (f", 30일 {_p((c[-1] / c[-31] - 1) * 100)}" if len(c) >= 31 else ""))
    btc = [r[4] for r in X.binance_rows("BTC", 80)]
    btc_gate = btc[-1] > sum(btc[-60:]) / 60 > sum(btc[-65:-5]) / 60
    L += ["", "<b>판정</b>", "코인 시장: " + ("상승 추세" if btc_gate else "하락 추세 (BTC 60일선 아래 또는 하락 중)")]
    if len(rows) < 90:
        L += [f"상장 {len(rows)}일이라 데이터가 부족해서 차트 판정은 못 해요."]
        return "\n".join(L)
    ex = X.check(rows)
    ma60 = sum(c[-60:]) / 60
    ma60_prev = sum(c[-65:-5]) / 60
    r7 = (c[-1] / c[-8] - 1) * 100
    b7 = (btc[-1] / btc[-8] - 1) * 100
    ln = ex["lines"]
    L += [f"60일선 {fmt(ma60)} (" + ("위" if c[-1] > ma60 else "아래") + ", " + ("상승" if ma60 > ma60_prev else "하락") + " 중)",
          f"BTC 대비 7일 {r7 - b7:+.1f}%p",
          f"RSI {ex['rsi9']}",
          "", "<b>가격</b>",
          f"전고점 {fmt(ln['prev_high'])} ({_p((ln['prev_high'] / c[-1] - 1) * 100)})",
          f"10일선 {fmt(ln['ma10'])} ({_p((ln['ma10'] / c[-1] - 1) * 100)})",
          f"78.6% {fmt(ln['fib786'])} ({_p((ln['fib786'] / c[-1] - 1) * 100)})",
          "", "<b>보유 중이라면</b>", f"{ex['verdict']}: " + ", ".join(ex["reasons"][:3])]
    try:
        a2 = S.analyze([(str(r[0]) if not str(r[0]).isdigit() else
                         __import__("datetime").datetime.utcfromtimestamp(int(r[0]) / 1000).strftime("%Y-%m-%d"),)
                        + tuple(r[1:]) for r in rows], fast=True)
    except Exception:  # noqa: BLE001
        a2 = None
    CHART["path"] = make_chart([(str(r[0]) if not str(r[0]).isdigit() else
                                 __import__("datetime").datetime.utcfromtimestamp(int(r[0]) / 1000).strftime("%Y-%m-%d"),)
                                + tuple(r[1:]) for r in rows], sym, f"일봉, {src}", a2, ex, ex["verdict"])
    return "\n".join(L)


US_KO = {
    "스페이스x": "SPCX", "스페이스X": "SPCX", "스페이스엑스": "SPCX", "팔란티어": "PLTR", "앤트로픽": "ANT", "엔비디아": "NVDA", "테슬라": "TSLA", "애플": "AAPL",
    "마이크로소프트": "MSFT", "마소": "MSFT", "구글": "GOOGL", "알파벳": "GOOGL", "아마존": "AMZN",
    "메타": "META", "넷플릭스": "NFLX", "브로드컴": "AVGO", "에이엠디": "AMD", "AMD": "AMD",
    "인텔": "INTC", "퀄컴": "QCOM", "마이크론": "MU", "TSMC": "TSM", "티에스엠씨": "TSM",
    "코인베이스": "COIN", "마이크로스트래티지": "MSTR", "스트래티지": "MSTR", "로빈후드": "HOOD",
    "써클": "CRCL", "서클": "CRCL", "스페이스엑스": "SPCX", "스페이스X": "SPCX", "오라클": "ORCL",
    "세일즈포스": "CRM", "에스에이피": "SAP", "어도비": "ADBE", "우버": "UBER", "에어비앤비": "ABNB",
    "쇼피파이": "SHOP", "버크셔": "BRK-B", "제이피모건": "JPM", "일라이릴리": "LLY", "노보노디스크": "NVO",
    "유나이티드헬스": "UNH", "월마트": "WMT", "코스트코": "COST", "디즈니": "DIS", "나이키": "NKE",
    "보잉": "BA", "아이온큐": "IONQ", "리게티": "RGTI", "소파이": "SOFI", "스노우플레이크": "SNOW",
    "크라우드스트라이크": "CRWD", "ARM": "ARM", "암홀딩스": "ARM", "슈퍼마이크로": "SMCI",
    "QQQ": "QQQ", "SPY": "SPY",
}
US_EXCH = {"NMS", "NYQ", "NGM", "NCM", "ASE", "PCX", "BTS", "NAS", "NYS"}


def find_us(q):
    """한글 이름 매핑 또는 야후 검색으로 미국 상장 종목 티커."""
    t = q.strip()
    if t in US_KO:
        return US_KO[t]
    if not t.isascii():
        return None
    # 1) 티커 그대로 시세 조회 (미국 거래소면 바로 채택)
    if re.fullmatch(r"[A-Za-z.\-]{1,6}", t):
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{t.upper()}?range=5d&interval=1d"
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=15) as r:
                meta = json.load(r)["chart"]["result"][0]["meta"]
            if meta.get("exchangeName") in US_EXCH or meta.get("fullExchangeName", "").upper().startswith(("NASDAQ", "NYSE")):
                return t.upper()
        except Exception:  # noqa: BLE001
            pass
    # 2) 이름으로 야후 검색 (실패하면 한 번 더)
    qs = []
    for _ in range(2):
        try:
            url = ("https://query1.finance.yahoo.com/v1/finance/search?quotesCount=6&newsCount=0&q="
                   + urllib.parse.quote(t))
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                        timeout=15) as r:
                qs = json.load(r).get("quotes", [])
            break
        except Exception:  # noqa: BLE001
            time.sleep(1)
    for x in qs:
        if x.get("symbol", "").upper() == t.upper() and x.get("exchange") in US_EXCH:
            return x["symbol"]
    for x in qs:
        if x.get("quoteType") in ("EQUITY", "ETF") and x.get("exchange") in US_EXCH:
            return x["symbol"]
    return None


def search_us(ticker):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range=5d&interval=1d"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                    timeout=15) as r:
            meta = json.load(r)["chart"]["result"][0]["meta"]
    except Exception:  # noqa: BLE001
        meta = {}
    name = meta.get("longName") or meta.get("shortName") or ticker
    link = f'<a href="https://finance.yahoo.com/quote/{ticker}">{name}</a>'
    rows = S.yahoo(ticker)
    if not rows:
        return f"<b>{link}</b> ({ticker})\n시세를 가져오지 못했어요."
    spx = [r[4] for r in S.yahoo("^GSPC", "1y")]
    gate = spx[-1] > sum(spx[-60:]) / 60 > sum(spx[-65:-5]) / 60
    c = [r[4] for r in rows]
    L = [f"<b>{link}</b> ({ticker})",
         f"{rows[-1][0]} 종가 ${c[-1]:,.2f}" + (f" ({_p((c[-1] / c[-2] - 1) * 100)})" if len(c) > 1 else ""),
         "", "<b>판정</b>"]
    a = S.analyze(rows) if len(rows) >= 130 else None
    if not a:
        hi, lo = max(r[2] for r in rows), min(r[3] for r in rows)
        L += [f"상장 {len(rows)}거래일째라 차트 판정을 못 해요 (메모: 신규상장주는 관망).",
              f"상장 후 고가 ${hi:,.2f} ({_p((c[-1] / hi - 1) * 100)}), 저가 ${lo:,.2f} ({_p((c[-1] / lo - 1) * 100)})",
              f"상장일 종가 ${c[0]:,.2f} 대비 {_p((c[-1] / c[0] - 1) * 100)}",
              "시장(S&P500): " + ("상승 추세" if gate else "하락 추세 (60일선 아래 또는 하락 중)")]
        return "\n".join(L)
    ex = X.check(rows)
    lv = a["levels"]
    core = (not a["stagnant"]) and (a["domain_score"] >= 3 or a["macd_zero_cross"])
    ok = ((a["buy_ok"] == 6 and core) or (a["bb_ok"] == 3 and not a["stagnant"])) and not a["blockers"]
    verdict = ("침체 구간, 매수 대상 아님" if a["stagnant"] else
               "매수 조건 통과" if ok and gate else
               "종목 조건 통과, 시장 하락 추세라 대기" if ok else
               "근접 (조건 일부 미충족)" if a["buy_ok"] >= 5 or a["bb_ok"] >= 2 else "매수 조건 미충족")
    miss = [k for k, v in a["buy_checks"].items() if not v]
    t = lv.get("time", {})
    L += [verdict,
          "시장(S&P500): " + ("상승 추세" if gate else "하락 추세 (60일선 아래 또는 하락 중)"),
          "", "<b>조건</b>",
          f"6조건 {a['buy_ok']}/6" + (f" (빠짐: {', '.join(miss)})" if miss else ""),
          f"볼린저/OBV {a['bb_ok']}/3",
          f"도메인 점수 {a['domain_score']}" + (f" ({', '.join(a['domain_hits'])})" if a["domain_hits"] else ""),
          f"RSI {a['indicators']['rsi9']}, 거래량 {a['indicators']['vol_ratio_20']}배"]
    if a.get("strong_hits"):
        L.append("강한 자리: " + ", ".join(a["strong_hits"]))
    if a["warnings"]:
        L += ["", "<b>주의</b>"] + a["warnings"]
    L += ["", "<b>가격</b>",
          f"목표 ${lv['target1']['price']:,} ({lv['target1']['pct']:+.0f}%)",
          f"손절 ${lv['stop']['price']:,} ({lv['stop']['pct']:+.0f}%, {lv['stop']['basis']})",
          f"10일선 ${lv['exit_line_ma10']['price']:,} ({lv['exit_line_ma10']['pct']:+.0f}%)",
          f"60일선 ${ex['lines']['ma60']:,.2f} ({'하락' if ex['lines']['ma60_falling'] else '상승'} 중)"]
    if t:
        L.append(f"10일 내 목표 {t['target1']['hit_10d']}%, 손절 {t['stop']['hit_10d']}%")
    L += ["", "<b>보유 중이라면</b>", f"{ex['verdict']}: " + ", ".join(ex["reasons"][:3])]
    CHART["path"] = make_chart(rows, f"{name} ({ticker})", "일봉", a, ex, verdict)
    return "\n".join(L)


# ------------------------------------------------------------------ 명령 처리
def handle(text, notify):
    t = text.strip()
    if alert_command(t, notify):
        return
    m = re.match(r"^단타\s*(켜기|끄기|on|off)?$", t)
    if m:
        h = load()
        if m.group(1) in ("켜기", "on"):
            h["scalp_on"] = True
        elif m.group(1) in ("끄기", "off"):
            h["scalp_on"] = False
        save(h)
        notify("단타 알림", ("켜져 있어요" if h.get("scalp_on", True) else "꺼져 있어요")
               + "\n4시간봉 마감 때 메모 단타 조건 9개를 모두 통과한 코인만 보내요.\n"
               "과거 330일 검증: 승률 39%, 평균 +1.76%\n/scalp on 켜기, /scalp off 끄기")
        return
    m = re.match(r"^(검색|분석|조회)\s+(.+)$", t)
    if m:
        q = m.group(2).strip()
        item = find_stock(q)
        if item:
            notify(f"종목 검색: {item['name']}", search_stock(item), photo=take_chart())
            return
        csym = coin_symbol(q)
        if csym and (q.upper() == csym or not q.isascii()):
            notify(f"코인 검색: {csym}", search_coin(csym), photo=take_chart())
            return
        if q.strip() in US_KO:
            us = US_KO[q.strip()]
            notify(f"미국 주식: {us}", search_us(us), photo=take_chart())
            return
        cands, total = stock_candidates(q)
        if not cands and q.isascii():
            us = find_us(q)
            if us:
                notify(f"미국 주식: {us}", search_us(us), photo=take_chart())
                return
        if len(cands) == 1:
            notify(f"종목 검색: {cands[0]['name']}", search_stock(cands[0]), photo=take_chart())
            return
        if cands:
            lines = [f"'{q}' 검색 결과 {total}개" + (f" (상위 {len(cands)}개)" if total > len(cands) else ""), ""]
            lines += [f'<a href="https://alphasquare.co.kr/home/stock-summary?code={c["code"]}">{c["name"]}</a>  /search {c["code"]}'
                      for c in cands]
            lines += ["", "분석할 종목을 이름 전체나 코드로 다시 보내주세요."]
            notify("종목 후보", "\n".join(lines))
            return
        if csym:
            notify(f"코인 검색: {csym}", search_coin(csym), photo=take_chart())
            return
        sim = similar_stocks(q)
        if len(sim) == 1:
            notify(f"종목 검색: {sim[0]['name']}", f"'{q}' 대신 '{sim[0]['name']}'(으)로 찾았어요.\n\n" + search_stock(sim[0]), photo=take_chart())
            return
        if sim:
            lines = [f"'{q}'은(는) 없어요. 혹시 이 종목인가요?", ""]
            lines += [f'<a href="https://alphasquare.co.kr/home/stock-summary?code={c["code"]}">{c["name"]}</a>  /search {c["code"]}'
                      for c in sim]
            notify("비슷한 종목", "\n".join(lines))
            return
        notify("검색 실패", f"'{q}'을(를) 찾지 못했어요.\n종목명, 6자리 코드, 코인 심볼로 보내주세요.")
        return
    h = load()
    m = re.match(r"^(보유|추가|매수)\s+(.+?)(?:\s+([\d.,]+))?$", t)
    if m:
        name, price = m.group(2), m.group(3)
        item = find_stock(name) or find_coin(name)
        if not item:
            notify("보유 등록 실패", f"'{name}'을(를) 찾지 못했어요.\n주식은 종목명이나 6자리 코드, 코인은 심볼로 보내주세요.")
            return
        p = float(price.replace(",", "")) if price else current_price(item)
        item["buy_price"] = p
        item["added"] = datetime.now(KST).strftime("%Y-%m-%d")
        key = "stocks" if "yahoo" in item else "coins"
        idk = "code" if key == "stocks" else "symbol"
        h[key] = [x for x in h[key] if x[idk] != item[idk]] + [item]
        save(h)
        label = item.get("name") or item["symbol"]
        notify("보유 등록 완료", f"{label} 매수가 {p:,.6g}로 등록했어요.\n이제 매도 규칙을 30분~1시간마다 확인하고, 매도 조건이 되면 바로 알려줘요.")
        return
    m = re.match(r"^(관심삭제|관심제거|관심해제)\s+(.+)$", t)
    if m:
        q = m.group(2).strip()
        before = len(h.get("watch", []))
        h["watch"] = [x for x in h.get("watch", []) if q not in (x["code"], x["name"])]
        save(h)
        ok = before != len(h["watch"])
        notify("관심 종목 삭제" if ok else "관심 삭제 실패", f"{q} {'관심 종목에서 뺐어요' if ok else '관심 목록에 없어요'}")
        return
    if t in ("관심목록", "관심 목록"):
        w = h.get("watch", [])
        notify("관심 종목 목록", "\n".join(f"{x['name']} ({x['code']})" for x in w) if w else "관심 종목이 없어요.")
        return
    m = re.match(r"^관심\s+(.+)$", t)
    if m:
        q = m.group(1).strip()
        item = find_stock(q)
        if not item:
            notify("관심 등록 실패", f"'{q}'을(를) 찾지 못했어요.\n종목명이나 6자리 코드로 보내주세요.")
            return
        in_uni = any(u["code"] == item["code"] for u in UNIVERSE)
        h["watch"] = [x for x in h.get("watch", []) if x["code"] != item["code"]] + [item]
        save(h)
        notify("관심 종목 등록", f"{item['name']} ({item['code']}) 등록했어요."
               + ("\n이미 기본 감시 대상(코스피200/코스닥150)이에요." if in_uni
                  else "\n장중 30분마다 매수 조건을 확인하고, 통과하면 매수 신호를 보내요 (코스피 상승 추세일 때)."))
        return
    m = re.match(r"^(삭제|매도완료|제거)\s+(.+)$", t)
    if m:
        q = m.group(2).strip()
        before = len(h["stocks"]) + len(h["coins"])
        h["stocks"] = [x for x in h["stocks"] if q not in (x["code"], x["name"])]
        h["coins"] = [x for x in h["coins"] if x["symbol"] != q.upper()]
        save(h)
        ok = before != len(h["stocks"]) + len(h["coins"])
        notify("보유 삭제" if ok else "보유 삭제 실패", f"{q} {'삭제했어요' if ok else '보유 목록에 없어요'}")
        return
    if t in ("목록", "보유목록", "리스트", "보유", "점검", "보유점검"):
        items = [(x["name"], x, x.get("code")) for x in h["stocks"]] + [(x["symbol"], x, None) for x in h["coins"]]
        if not items:
            notify("보유 점검", "보유 종목이 없어요.\n'보유 종목명 매수가'로 등록해 주세요.")
            return
        lines = []
        for label, x, code in items:
            try:
                rows = S.yahoo(x["yahoo"]) if "yahoo" in x else X.binance_rows(x["symbol"])
                r = X.check(rows, x.get("buy_price"))
                name = (f'<a href="https://alphasquare.co.kr/home/stock-summary?code={code}">{label}</a>'
                        if code else label)
                lines += [f"<b>{name}</b>  {r['close']:,.6g}  (매수가 {x['buy_price']:,.6g} 대비 {r['pnl_pct']:+.1f}%)",
                          f"판정: {r['verdict']}",
                          "이유: " + ", ".join(r["reasons"][:3]),
                          f"10일선 {r['lines']['ma10']:,.6g}, 78.6% {r['lines']['fib786']:,.6g}", ""]
            except Exception:  # noqa: BLE001
                lines += [f"{label}  확인 실패", ""]
        lines.append("판정 기준: 매도(바로 정리), 분할매도(일부 정리), 버티기(손실 중이지만 78.6% 위), 정상")
        notify("보유 점검", "\n".join(lines))
        return
    notify("명령 안내", HELP)


def poll_commands(st, notify, timeout=0):
    """텔레그램 봇으로 온 새 메시지 처리.
    주인(TELEGRAM_CHAT_ID): 모든 명령 가능.
    다른 사람: /start 를 보내면 주인에게 구독 요청이 간다. 주인이 '승인 ID' 하면 알림을 받는다.
    """
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    owner = (os.environ.get("TELEGRAM_CHAT_ID") or "").split(",")[0].strip()
    if not token or not owner:
        return 0
    set_bot_commands(token, st)
    offset = st.get("tg_offset", 0)
    url = f"https://api.telegram.org/bot{token}/getUpdates?timeout={timeout}&offset={offset}"
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout + 20) as r:
        ups = json.load(r).get("result", [])
    to_owner = lambda t, b, *a, **k: notify(t, b, 4, "owner", **k)  # noqa: E731
    n = 0
    for u in ups:
        st["tg_offset"] = u["update_id"] + 1
        m = u.get("message") or u.get("edited_message") or u.get("my_chat_member") or {}
        cid = str(m.get("chat", {}).get("id", ""))
        text = normalize(m.get("text") or "")
        ctype = m.get("chat", {}).get("type")
        pcmd = from_prompt(m) if text else None
        waiting = st.setdefault("awaiting", {})
        w = waiting.get(cid)
        if not pcmd and w and text and not text.startswith("/") and time.time() - w["t"] < 180 \
                and text.split()[0] not in ALIASES.values():
            pcmd = w["cmd"]                        # 방금 입력을 물어본 채팅의 다음 메시지
        if pcmd:                                   # 입력창에 쓴 답 -> 명령으로
            waiting.pop(cid, None)
            text = f"{pcmd} {text}"
        elif text in PROMPTS and cid:              # 인자 없이 누른 메뉴 -> 입력창 열기
            try:
                ask_input(token, cid, text)
                waiting[cid] = {"cmd": text, "t": time.time()}
            except Exception:  # noqa: BLE001
                pass
            continue
        if cid and cid != owner and ctype in ("group", "supergroup"):
            # 아직 연결 안 된 그룹: 주인에게 그룹 ID를 한 번 알려준다
            told = st.setdefault("groups_told", [])
            if cid not in told:
                told.append(cid)
                notify("그룹 발견", f"그룹: {m['chat'].get('title', '')}\n그룹 ID: {cid}\n\n"
                       "이 그룹으로 알림을 받으려면 깃허브 Secrets의 TELEGRAM_CHAT_ID 값을 위 그룹 ID로 바꾸세요.",
                       4, "owner")
            continue
        if not cid or not text:
            continue
        n += 1
        if cid != owner and ctype == "private" and owner.startswith("-") and is_group_member(token, owner, cid):
            # 알림 그룹의 멤버가 개인 채팅으로 보낸 명령: 처리하고 개인 채팅으로 답장
            if text in ("/start", "/help"):
                text = "도움말"
            reply = lambda t, b, *a, **k: notify(t, b, 4, [cid], **k)  # noqa: E731
            try:
                if not handle_subs(text, reply):
                    handle(text, reply)
            except Exception as e:  # noqa: BLE001
                reply("명령 처리 실패", f"{text}\n{str(e)[:100]}")
            continue
        if cid != owner:
            who = m.get("from", {})
            name = (who.get("first_name", "") + " " + who.get("last_name", "")).strip() or who.get("username", "")
            h = load()
            if any(str(x["id"]) == cid for x in h.get("subscribers", [])):
                notify("안내", "이미 알림을 받고 있어요.\n시장 신호와 브리핑이 이 채팅으로 와요.", 3, [cid])
                continue
            notify("구독 요청", f"{name} (@{who.get('username', '-')})\nID: {cid}\n\n승인하려면 이렇게 보내세요:\n승인 {cid}",
                   4, "owner")
            notify("요청 보냄", "알림 받기 요청을 보냈어요.\n승인되면 이 채팅으로 알림이 와요.", 3, [cid])
            h.setdefault("pending", {})[cid] = name
            save(h)
            continue
        if text in ("/start", "/help"):
            text = "도움말"
        try:
            if not handle_subs(text, notify):
                handle(text, to_owner)
        except Exception as e:  # noqa: BLE001
            to_owner("명령 처리 실패", f"{text}\n{str(e)[:100]}")
    return n


ALIASES = {
    "search": "검색", "s": "검색", "hold": "보유", "buy": "보유", "del": "삭제", "sold": "삭제",
    "list": "목록", "check": "목록", "watch": "관심", "unwatch": "관심삭제", "watchlist": "관심목록",
    "help": "도움말", "start": "도움말", "subs": "구독자", "approve": "승인",
    "alert": "가격알림", "alerts": "가격알림목록", "unalert": "가격알림삭제", "scalp": "단타",
}
BOT_COMMANDS = [
    ("search", "종목/코인 검색. 예: /search 현대차"),
    ("list", "보유 종목 지금 판정 (매도/버티기)"),
    ("hold", "보유 등록. 예: /hold 한미사이언스 55200"),
    ("del", "보유 삭제. 예: /del 한미사이언스"),
    ("watch", "관심 종목 등록. 예: /watch 제닉스로보틱스"),
    ("unwatch", "관심 종목 삭제"),
    ("watchlist", "관심 종목 목록"),
    ("alert", "가격 알림. 예: /alert SOL 69.7"),
    ("alerts", "가격 알림 목록"),
    ("unalert", "가격 알림 삭제. 예: /unalert SOL"),
    ("scalp", "단타 타점 알림 켜기/끄기. 예: /scalp on"),
    ("help", "명령 안내"),
]


PROMPTS = {
    "검색": "검색할 종목이나 코인을 입력하세요",
    "보유": "보유 종목과 매수가를 입력하세요 (예: 한미사이언스 55200)",
    "삭제": "보유에서 뺄 종목을 입력하세요",
    "관심": "관심 종목으로 등록할 종목을 입력하세요",
    "관심삭제": "관심 종목에서 뺄 종목을 입력하세요",
    "가격알림": "알림 받을 종목과 가격을 입력하세요 (예: SOL 69.7)",
    "가격알림삭제": "가격 알림을 지울 종목을 입력하세요",
}


def ask_input(token, chat_id, cmd):
    """입력창을 바로 열어주는 질문 메시지 (ForceReply)."""
    data = json.dumps({"chat_id": chat_id, "text": PROMPTS[cmd],
                       "reply_markup": {"force_reply": True, "selective": True,
                                        "input_field_placeholder": "예: 현대차" if cmd != "보유" else "예: 한미사이언스 55200"}}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15):
        pass


def from_prompt(m):
    """봇의 입력 요청 메시지에 대한 답장이면 해당 명령 이름을 돌려준다."""
    rt = m.get("reply_to_message") or {}
    if not rt.get("from", {}).get("is_bot"):
        return None
    for cmd, q in PROMPTS.items():
        if rt.get("text", "").startswith(q):
            return cmd
    return None


def normalize(text):
    """'/search@봇 현대차' -> '검색 현대차', '/검색 현대차' -> '검색 현대차'"""
    t = text.strip()
    if not t.startswith("/"):
        return t
    head, _, rest = t[1:].partition(" ")
    head = head.split("@")[0]
    head = ALIASES.get(head.lower(), head)
    return (head + " " + rest).strip()


def set_bot_commands(token, st):
    if st.get("cmds_v") == 3:
        return
    try:
        data = json.dumps({"commands": [{"command": c, "description": d} for c, d in BOT_COMMANDS]}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/setMyCommands", data=data,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15):
            st["cmds_v"] = 3
    except Exception:  # noqa: BLE001
        pass


def is_group_member(token, group_id, user_id):
    try:
        url = f"https://api.telegram.org/bot{token}/getChatMember?chat_id={group_id}&user_id={user_id}"
        with urllib.request.urlopen(urllib.request.Request(url), timeout=15) as r:
            st = json.load(r).get("result", {}).get("status")
        return st in ("creator", "administrator", "member", "restricted")
    except Exception:  # noqa: BLE001
        return False


def handle_subs(text, notify):
    """주인의 구독자 관리 명령. 처리했으면 True."""
    h = load()
    m = re.match(r"^승인\s+(-?\d+)$", text)
    if m:
        cid = m.group(1)
        name = h.get("pending", {}).pop(cid, cid)
        h["subscribers"] = [x for x in h.get("subscribers", []) if str(x["id"]) != cid] + [{"id": cid, "name": name}]
        save(h)
        notify("구독 승인", f"{name} ({cid}) 님이 이제 알림을 받아요.", 4, "owner")
        notify("알림 시작", "승인됐어요. 이제 시장 신호와 아침/마감 브리핑이 이 채팅으로 와요.", 4, [cid])
        return True
    m = re.match(r"^(구독해제|구독삭제)\s+(.+)$", text)
    if m:
        q = m.group(2).strip()
        before = len(h.get("subscribers", []))
        gone = [x for x in h.get("subscribers", []) if q in (str(x["id"]), x["name"])]
        h["subscribers"] = [x for x in h.get("subscribers", []) if x not in gone]
        save(h)
        notify("구독 해제", f"{q} {'해제했어요' if len(h['subscribers']) != before else '구독자 목록에 없어요'}", 4, "owner")
        for x in gone:
            notify("알림 종료", "알림 받기가 해제됐어요.", 3, [x["id"]])
        return True
    if text in ("구독자", "구독자목록"):
        subs = h.get("subscribers", [])
        pend = h.get("pending", {})
        lines = ["<b>구독자</b>"] + ([f"{x['name']} ({x['id']})" for x in subs] or ["없음"])
        if pend:
            lines += ["", "<b>승인 대기</b>"] + [f"{v} ({k})  승인 {k}" for k, v in pend.items()]
        notify("구독자 목록", "\n".join(lines), 4, "owner")
        return True
    return False


# ------------------------------------------------------------------ 매도 신호
def fmt_sell(label, res, buy_price, item_code=None):
    ln = res["lines"]
    code = (item_code or "")
    name = (f'<a href="https://alphasquare.co.kr/home/stock-summary?code={code}">{label}</a>' if code else label)
    out = [f"<b>{name}</b> 현재가: {res['close']:,.6g}"
           + (f" (매수가 {buy_price:,.6g} 대비 {res['pnl_pct']:+.1f}%)" if buy_price else ""),
           f"판정: {res['verdict']}",
           "이유: " + ", ".join(res["reasons"]),
           f"기준선: 78.6% {ln['fib786']:,.6g}, 10일선 {ln['ma10']:,.6g}, "
           f"60일선 {ln['ma60']:,.6g} ({'하락' if ln['ma60_falling'] else '상승'} 중)"]
    if ln.get("stop"):
        out.append(f"손절선: {ln['stop']:,.6g}")
    out.append("※ 장중 판정, 종가로 확정")
    return "\n".join(out)


def check_positions(st, notify, stock_hours_now):
    """보유 종목(직접 등록) + 매수 신호 종목(자동 추적)의 매도 판정. 판정이 올라갈 때 알림."""
    h = load()
    items = []
    if stock_hours_now:
        items += [("보유", x["name"], x, None, None) for x in h["stocks"]]
        items += [("신호", t["name"], t, t.get("stop"), t.get("strategy"))
                  for t in st.get("tracked_stocks", {}).values()]
    items += [("보유", x["symbol"], x, None, None) for x in h["coins"]]
    items += [("신호", t["symbol"], t, t.get("stop"), t.get("strategy"))
              for t in st.get("tracked_coins", {}).values()]
    last = st.setdefault("sell_state", {})
    done = []
    for kind, label, item, stop, strat in items:
        key = f"{kind}:{label}"
        try:
            rows = S.yahoo(item["yahoo"]) if "yahoo" in item else X.binance_rows(item["symbol"])
            res = X.check(rows, item.get("buy_price") or item.get("entry"), stop, strat)
        except Exception as e:  # noqa: BLE001
            done.append(f"{label}=ERR")
            continue
        lv = X.LEVEL.get(res["verdict"], 0)
        s = last.setdefault(key, {"lv": 0, "pend": 0, "cnt": 0})
        if lv > s["lv"]:
            s["cnt"] = s["cnt"] + 1 if s["pend"] == lv else 1
            s["pend"] = lv
            if s["cnt"] >= 2 and lv >= 2:          # 분할매도/매도만 알림, 2번 연속 확인
                title = f"{'보유 종목' if kind == '보유' else '신호 종목'} {res['verdict']} 신호: {label}"
                notify(title, fmt_sell(label, res, item.get("buy_price") or item.get("entry"), item.get("code")))
                s["lv"], s["pend"], s["cnt"] = lv, 0, 0
                if kind == "신호" and lv == 3:     # 신호 종목은 매도 알림 후 추적 종료
                    st.get("tracked_stocks", {}).pop(item.get("code", ""), None)
                    st.get("tracked_coins", {}).pop(item.get("symbol", ""), None)
                    last.pop(key, None)
            elif s["cnt"] >= 2:
                s["lv"], s["pend"], s["cnt"] = lv, 0, 0
        else:
            s["pend"], s["cnt"] = 0, 0
            if lv < s["lv"]:
                s["lv"] = lv                       # 회복하면 다음 악화 때 다시 알림
        done.append(f"{label}={res['verdict']}")
    return ",".join(done) or "없음"


# ------------------------------------------------------------------ 가격 알림 / 쌍바닥 알림
KST_ = None


def _kst_now():
    from datetime import datetime, timedelta, timezone
    return datetime.now(timezone(timedelta(hours=9)))


def resolve(q):
    """종목/코인 이름 -> 알림 대상 dict."""
    it = find_stock(q)
    if it:
        return {"kind": "kr", "sym": it["name"], "code": it["code"], "yahoo": it["yahoo"]}
    if q.strip() in US_KO:
        return {"kind": "us", "sym": US_KO[q.strip()], "yahoo": US_KO[q.strip()]}
    cs = coin_symbol(q)
    if cs:
        return {"kind": "coin", "sym": cs}
    us = find_us(q) if q.isascii() else None
    if us:
        return {"kind": "us", "sym": us, "yahoo": us}
    return None


def confirmed_closes(t):
    """확정된 일봉 종가 목록 (진행 중인 오늘 봉 제외)."""
    from datetime import datetime, timezone
    now = _kst_now()
    if t["kind"] == "coin":
        try:
            rows = X.binance_rows(t["sym"], 120)
            cut = datetime.now(timezone.utc).timestamp()
            return [(datetime.fromtimestamp(int(r[0]) / 1000, timezone.utc).strftime("%Y-%m-%d"), r[1], r[2], r[3], r[4], r[5])
                    for r in rows if int(r[0]) / 1000 + 86400 < cut]
        except Exception:  # noqa: BLE001
            rows = upbit_rows(t["sym"], 120)
            return rows[:-1]
    rows = S.yahoo(t["yahoo"], "1y")
    today = now.strftime("%Y-%m-%d")
    if rows and rows[-1][0] == today:
        hm = now.hour * 100 + now.minute
        if (t["kind"] == "kr" and hm < 1540) or (t["kind"] == "us" and (hm >= 2200 or hm < 700)):
            rows = rows[:-1]
    return rows


def live_price(t):
    if t["kind"] == "coin":
        try:
            return float(X.binance_get(f"/api/v3/ticker/price?symbol={t['sym']}USDT")["price"])
        except Exception:  # noqa: BLE001
            with urllib.request.urlopen(urllib.request.Request(
                    f"https://api.upbit.com/v1/ticker?markets=KRW-{t['sym']}", headers={"User-Agent": "monitor"}),
                    timeout=15) as r:
                return float(json.load(r)[0]["trade_price"])
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{t['yahoo']}?range=1d&interval=5m"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
        return float(json.load(r)["chart"]["result"][0]["meta"]["regularMarketPrice"])


def fmt_px(t, x):
    if t["kind"] == "kr":
        return f"{x:,.0f}원"
    return f"${x:,.6g}"


def add_alert(t, level, note="", direction=None):
    h = load()
    try:
        last = live_price(t)                       # 방향은 지금 가격 기준
    except Exception:  # noqa: BLE001
        rows = confirmed_closes(t)
        last = rows[-1][4] if rows else None
    d = direction or ("above" if (last is None or level > last) else "below")
    try:
        since = confirmed_closes(t)[-1][0]         # 이 날 이후에 마감된 종가만 확정 판정에 씀
    except Exception:  # noqa: BLE001
        since = ""
    a = dict(t, level=float(level), dir=d, note=note, since=since, created=_kst_now().strftime("%Y-%m-%d"))
    h.setdefault("alerts", [])
    h["alerts"] = [x for x in h["alerts"] if not (x.get("sym") == a["sym"] and x.get("level") == a["level"])] + [a]
    save(h)
    return a, last


def seed_default_alerts():
    """메모 기준 재진입 확인 자리 (12/03 급락 후 사용자 요청)."""
    h = load()
    if h.get("alerts_seeded_v1"):
        return
    h["alerts_seeded_v1"] = True
    save(h)
    add_alert({"kind": "coin", "sym": "SOL"}, 69.7, "박스 하단 회복", "above")
    add_alert({"kind": "coin", "sym": "BTC"}, 55100, "11/21 바닥 회복", "above")
    add_alert({"kind": "coin", "sym": "BTC"}, 58900, "박스 하단 회복", "above")
    h = load()
    h.setdefault("dbl_watch", [])
    for sym in ("BTC", "SOL"):
        if not any(w["sym"] == sym for w in h["dbl_watch"]):
            h["dbl_watch"].append({"kind": "coin", "sym": sym})
    save(h)


def check_alerts(notify):
    """가격 알림(일봉 종가 돌파/이탈, 한 번 울리면 삭제)과 쌍바닥 감시."""
    seed_default_alerts()
    h = load()
    fired, keep = [], []
    touched_any = False
    for a in h.get("alerts", []):
        # 장중 돌파: 현재가가 알림 가격을 넘으면 한 번 미리 알림
        try:
            px = live_price(a)
            crossed = px >= a["level"] if a["dir"] == "above" else px <= a["level"]
            if crossed and not a.get("touched"):
                a["touched"] = _kst_now().strftime("%m-%d %H:%M")
                touched_any = True
                word = "위로" if a["dir"] == "above" else "아래로"
                try:
                    _rows = confirmed_closes(a)
                    _ph = make_chart(_rows, a["sym"], "일봉 (확정봉)", note="장중 돌파, 종가 확인 필요",
                                     extra_lines={"알림": a["level"], "알림 현재가": px})
                except Exception:  # noqa: BLE001
                    _ph = None
                notify(f"장중 돌파: {a['sym']}",
                       f"<b>{a['sym']}</b> 현재가 {fmt_px(a, px)}\n"
                       f"알림 가격 {fmt_px(a, a['level'])} {word} 넘었어요" + (f" ({a['note']})" if a.get("note") else "") + "\n"
                       "※ 아직 장중이에요. 일봉 종가로 확정되면 한 번 더 알려줘요", photo=_ph)
            elif not crossed and a.get("touched"):
                a.pop("touched")                   # 다시 반대로 돌아가면 다음 돌파 때 또 알림
                touched_any = True
        except Exception:  # noqa: BLE001
            pass
        try:
            rows = confirmed_closes(a)
        except Exception:  # noqa: BLE001
            keep.append(a)
            continue
        if len(rows) < 2 or rows[-1][0] <= a.get("since", ""):
            keep.append(a)                         # 알림 만든 뒤 새 종가가 아직 없음
            continue
        last = rows[-1][4]
        hit = last >= a["level"] if a["dir"] == "above" else last <= a["level"]
        if hit:
            fired.append((a, rows))
        else:
            keep.append(a)
    for a, rows in fired:
        last, prev = rows[-1][4], rows[-2][4]
        word = "위로 회복" if a["dir"] == "above" else "아래로 이탈"
        name = (f'<a href="https://alphasquare.co.kr/home/stock-summary?code={a["code"]}">{a["sym"]}</a>'
                if a.get("code") else a["sym"])
        notify(f"가격 알림 확정: {a['sym']}",
               f"<b>{name}</b> {rows[-1][0]} 종가 {fmt_px(a, last)} (전일 {fmt_px(a, prev)})\n"
               f"알림 가격 {fmt_px(a, a['level'])} {word}" + (f" ({a['note']})" if a.get("note") else "") + "\n"
               "※ 일봉 종가 기준, 알림은 한 번 울리고 삭제돼요",
               photo=make_chart(rows, a["sym"], "일봉", note="종가로 확정", extra_lines={"알림": a["level"]},
                                mark=(len(rows) - 1, "확정")))
    if fired or touched_any:
        h["alerts"] = keep
        save(h)
    # 쌍바닥 감시 (하루 한 번)
    today = _kst_now().strftime("%Y-%m-%d")
    changed = False
    for w in h.get("dbl_watch", []):
        if w.get("last") == today:
            continue
        try:
            rows = confirmed_closes(w)
            if len(rows) < 130:
                continue
            res = S.analyze(rows, fast=True)
        except Exception:  # noqa: BLE001
            continue
        w["last"] = today
        changed = True
        if res and "쌍바닥 확인" in res.get("domain_hits", []):
            notify(f"쌍바닥 신호: {w['sym']}",
                   f"<b>{w['sym']}</b> {rows[-1][0]} 종가 {fmt_px(w, rows[-1][4])}\n"
                   "메모의 쌍바닥 확인 (오른쪽 저점이 더 높고 넥라인 돌파, 거래량 동반)\n"
                   f"매수 6조건 {res['buy_ok']}/6, 침체 {'예' if res['stagnant'] else '아님'}\n"
                   "※ 시장 조건과 60일선은 별도로 확인하세요",
                   photo=make_chart(rows, w["sym"], "일봉", res, note="쌍바닥 확인"))
    if changed:
        save(h)
    return f"alerts={len(keep)} fired={len(fired)}"


def alert_command(t, notify):
    """/alert, /alerts, /unalert 처리. 처리했으면 True."""
    m = re.match(r"^가격알림\s+(.+?)\s+([\d.,]+)\s*(.*)$", t)
    if m:
        tgt = resolve(m.group(1))
        if not tgt:
            notify("알림 등록 실패", f"'{m.group(1)}'을(를) 찾지 못했어요.")
            return True
        a, last = add_alert(tgt, float(m.group(2).replace(",", "")), m.group(3).strip())
        word = "위로 올라가면" if a["dir"] == "above" else "아래로 내려가면"
        notify("가격 알림 등록", f"{a['sym']} 가격이 {fmt_px(a, a['level'])} {word} 바로 한 번, 일봉 종가로 확정되면 한 번 더 알려줘요."
               + (f"\n현재가 {fmt_px(a, last)} (알림 가격까지 {(a['level'] / last - 1) * 100:+.1f}%)" if last else ""))
        return True
    if t in ("가격알림목록", "알림목록"):
        h = load()
        lines = []
        for a in h.get("alerts", []):
            lines.append(f"{a['sym']}  {fmt_px(a, a['level'])} {'위로 회복' if a['dir'] == 'above' else '아래로 이탈'}"
                         + (f"  ({a['note']})" if a.get("note") else "")
                         + (f"  [장중 돌파 {a['touched']}]" if a.get("touched") else ""))
        if h.get("dbl_watch"):
            lines += ["", "쌍바닥 감시: " + ", ".join(w["sym"] for w in h["dbl_watch"])]
        notify("가격 알림 목록", "\n".join(lines) if lines else "등록된 가격 알림이 없어요.")
        return True
    m = re.match(r"^가격알림삭제\s+(.+)$", t)
    if m:
        q = m.group(1).strip()
        tgt = resolve(q)
        sym = tgt["sym"] if tgt else q.upper()
        h = load()
        before = len(h.get("alerts", []))
        h["alerts"] = [a for a in h.get("alerts", []) if a["sym"] != sym]
        h["dbl_watch"] = [w for w in h.get("dbl_watch", []) if w["sym"] != sym]
        save(h)
        notify("가격 알림 삭제", f"{sym} 알림 {before - len(h['alerts'])}개를 지웠어요.")
        return True
    return False

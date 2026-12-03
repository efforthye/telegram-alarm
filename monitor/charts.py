#!/usr/bin/env python3
"""알림용 차트 이미지.

캔들 + 이평선(5/20/60) + 거래량, 박스권(사각형), 지지/저항/목표/손절 수평선,
신호 봉 표시, 오른쪽에 조건 통과 목록. 결과는 PNG 경로.
"""
import os
import tempfile

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402,F401
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

for _name in ("NanumGothic", "NanumBarunGothic", "Apple SD Gothic Neo", "AppleGothic", "Noto Sans CJK KR"):
    if any(_name == f.name for f in font_manager.fontManager.ttflist):
        plt.rcParams["font.family"] = _name
        break
plt.rcParams["axes.unicode_minus"] = False

BG, FG, GRID = "#17212b", "#e6e6e6", "#2b3a4a"
UP, DOWN = "#e05561", "#4a90e2"          # 한국식: 상승 빨강, 하락 파랑
MA_COLORS = {5: "#f5c542", 20: "#9b6bff", 60: "#2ecc71"}
LINE_COLORS = {"지지": "#4a90e2", "저항": "#e05561", "목표": "#2ecc71", "손절": "#ff9f43",
               "10일선": "#f5c542", "알림": "#ffffff", "60일선": "#2ecc71"}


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


def find_box(rows, min_len=10, max_range=0.08, skip_last=0):
    """최근 구간에서 몸통(시가/종가)이 max_range 안에 갇힌 가장 긴 박스. (시작, 끝, 하단, 상단) 또는 None."""
    end = len(rows) - 1 - skip_last
    if end < min_len:
        return None
    lo = min(rows[end][1], rows[end][4])
    hi = max(rows[end][1], rows[end][4])
    start = end
    for i in range(end - 1, max(-1, end - 80), -1):
        nlo = min(lo, rows[i][1], rows[i][4])
        nhi = max(hi, rows[i][1], rows[i][4])
        if (nhi / nlo - 1) > max_range:
            break
        lo, hi, start = nlo, nhi, i
    if end - start + 1 < min_len:
        return None
    return start, end, lo, hi


def draw(rows, title, tf_label, lines=None, box=None, mark=None, checks=None, note=None, show=60):
    """rows: [(날짜, 시가, 고가, 저가, 종가, 거래량)], lines: {"이름": 가격}, box: (시작, 끝, 하단, 상단)
    mark: (봉 인덱스, 글자), checks: [(조건 이름, 통과 여부)]"""
    c = [r[4] for r in rows]
    mas = {n: sma(c, n) for n in (5, 20, 60)}
    s = max(0, len(rows) - show)
    view = rows[s:]
    xs = list(range(len(view)))
    fig = plt.figure(figsize=(10, 6.2), dpi=110, facecolor=BG)
    gs = fig.add_gridspec(4, 4, hspace=0.05, wspace=0.05)
    ax = fig.add_subplot(gs[:3, :3])
    axv = fig.add_subplot(gs[3, :3], sharex=ax)
    axt = fig.add_subplot(gs[:, 3])
    for a in (ax, axv, axt):
        a.set_facecolor(BG)
        for sp in a.spines.values():
            sp.set_color(GRID)
        a.tick_params(colors=FG, labelsize=8)
    axt.axis("off")
    # 캔들
    for x, r in zip(xs, view):
        _, o, h, lo, cl, v = r[:6]
        col = UP if cl >= o else DOWN
        ax.vlines(x, lo, h, color=col, linewidth=0.8)
        ax.add_patch(Rectangle((x - 0.35, min(o, cl)), 0.7, max(abs(cl - o), (h - lo) * 0.01 or 1e-9),
                               color=col, linewidth=0))
        axv.bar(x, v, color=col, width=0.7, alpha=0.7)
    for n, vals in mas.items():
        seg = vals[s:]
        pts = [(x, y) for x, y in zip(xs, seg) if y is not None]
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=MA_COLORS[n], linewidth=1.1, label=f"{n}선")
    # 박스
    if box:
        b0, b1, blo, bhi = box
        b0, b1 = max(b0 - s, 0), b1 - s
        if b1 >= 0:
            ax.add_patch(Rectangle((b0 - 0.5, blo), b1 - b0 + 1, bhi - blo, fill=True, facecolor="#ffffff",
                                   alpha=0.08, edgecolor="#ffffff", linewidth=1.2, linestyle="--"))
            ax.text(b0, bhi, f" 박스 {blo:,.6g} ~ {bhi:,.6g}", color=FG, fontsize=8, va="bottom")
    # 수평선
    for name, price in (lines or {}).items():
        if price is None:
            continue
        key = next((k for k in LINE_COLORS if name.startswith(k)), "알림")
        ax.axhline(price, color=LINE_COLORS[key], linewidth=0.9, linestyle=":")
        ax.text(1, price, f"{name} {price:,.6g}", color=LINE_COLORS[key], fontsize=8, va="bottom", ha="left",
                bbox=dict(facecolor=BG, edgecolor="none", alpha=0.7, pad=1))
    # 신호 봉
    if mark:
        mi, mtxt = mark
        mi -= s
        if 0 <= mi < len(view):
            y = view[mi][2]
            rng = ax.get_ylim()[1] - ax.get_ylim()[0]
            ax.annotate(mtxt, xy=(mi, y), xytext=(mi - 3, y + rng * 0.12), color="#ffffff", fontsize=9,
                        ha="center", bbox=dict(facecolor="#333f4d", edgecolor="#ffffff", pad=2),
                        arrowprops=dict(arrowstyle="->", color="#ffffff"))
    ax.set_title(f"{title}  ({tf_label})", color=FG, fontsize=12, loc="left")
    ax.legend(loc="lower right", bbox_to_anchor=(1, 1), ncol=3, fontsize=7, frameon=False, labelcolor=FG)
    ax.grid(color=GRID, linewidth=0.5)
    axv.grid(color=GRID, linewidth=0.5)
    axv.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
        lambda v, _: f"{v / 1e6:.1f}M" if v >= 1e6 else (f"{v / 1e3:.0f}K" if v >= 1e3 else f"{v:.0f}")))
    axv.set_ylabel("거래량", color=FG, fontsize=8)
    step = max(1, len(view) // 6)
    axv.set_xticks(xs[::step])
    lab = [str(r[0])[5:] if (len(str(r[0])) == 10 and str(r[0])[4] == "-") else str(r[0]) for r in view]
    axv.set_xticklabels(lab[::step], rotation=0)
    plt.setp(ax.get_xticklabels(), visible=False)
    ax.set_xlim(-1, len(view) + 0.5)
    # 조건 목록
    yy = 0.97
    axt.text(0.05, yy, "조건", color=FG, fontsize=11, weight="bold", transform=axt.transAxes, va="top")
    yy -= 0.06
    for label, ok in (checks or []):
        axt.text(0.05, yy, ("O " if ok else "X ") + label, color="#2ecc71" if ok else "#888888",
                 fontsize=8.5, transform=axt.transAxes, va="top", wrap=True)
        yy -= 0.045
    if note:
        import textwrap
        axt.text(0.05, yy - 0.03, "\n".join(textwrap.wrap(note, 16)), color=FG, fontsize=8.5,
                 transform=axt.transAxes, va="top", linespacing=1.5)
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    fig.savefig(path, facecolor=BG, bbox_inches="tight")
    plt.close(fig)
    return path

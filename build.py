"""Builds docs/index.html for every guild listed in config.json.

First guild  = the original one: its files stay where they always were (data/, page.txt, scores/, docs/fashion/).
Other guilds = same layout inside their own folders (data/<key>/, <key>/page.txt, <key>/scores/, docs/fashion/<key>/).
A guild whose data hasn't been collected yet still gets its pages, with a short "not collected yet" note.
"""
import json, glob, html, statistics, collections, math, os, re, datetime, shutil, zipfile, urllib.parse

E_ = html.escape
cfg = json.load(open("config.json"))


def load_guilds(cfg):
    gl = cfg.get("guilds") or [{"key": "omakase", "name": cfg.get("guild", "Omakase"), "server": cfg.get("server", "bera")}]
    out = []
    for i, g in enumerate(gl):
        g = dict(g); k = g["key"]
        g["primary"] = (i == 0)
        g.setdefault("server", cfg.get("server", "bera"))
        g.setdefault("server_label", cfg.get("server_label") or g["server"].title())   # what visitors see, e.g. "Bera 5"
        g.setdefault("origin", "")                                                      # optional, e.g. "Old B28"
        if i == 0:
            g.update(data="data", page="page.txt", scores_dir="scores", fdir="docs/fashion", fjson="data/fashion.json", fweb="fashion")
            g.setdefault("banner", "omakase-banner.jpg")
        else:
            g.update(data=f"data/{k}", page=f"{k}/page.txt", scores_dir=f"{k}/scores", fdir=f"docs/fashion/{k}",
                     fjson=f"data/{k}/fashion.json", fweb=f"fashion/{k}")
            g.setdefault("banner", "")
        out.append(g)
    return out


def img_size(path):
    """(width, height) of a PNG or JPEG file, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    c = f.read(1)
                    while c and c != b"\xff":
                        c = f.read(1)
                    while c == b"\xff":
                        c = f.read(1)
                    if not c:
                        return None
                    m = c[0]
                    if m == 0x01 or 0xD0 <= m <= 0xD8:
                        continue
                    seg = f.read(2)
                    if len(seg) < 2:
                        return None
                    if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
                        d = f.read(5)
                        return int.from_bytes(d[3:5], "big"), int.from_bytes(d[1:3], "big")
                    f.seek(int.from_bytes(seg, "big") - 2, 1)
    except Exception:
        return None
    return None


def where(g):
    return g["server_label"] + (f" · {g['origin']}" if g.get("origin") else "")


def fmt(t):
    for u, v in (("AC", 10**9), ("AB", 10**6), ("AA", 1000), ("T", 1)):
        if t >= v:
            whole, rest = divmod(t, v); out = f"{whole}{u}"
            for u2, v2 in (("AB", 10**6), ("AA", 1000), ("T", 1)):
                if v2 < v and rest >= v2:
                    out += f" {rest//v2}{u2}"; break
            return out
    return "0"


def short(t):
    for u, v in (("AC", 10**9), ("AB", 10**6), ("AA", 1000), ("T", 1)):
        if t >= v:
            return (f"{t/v:.1f}".rstrip("0").rstrip(".")) + u
    return "0"


def bars(counter):
    top = counter.most_common()
    mxn = top[0][1]
    return "".join(f"<div class=hrow title='{E_(n)}: {c}'><span class=lb>{E_(n)}</span>"
                   f"<span class=tr><i style='width:{c/mxn*100:.1f}%'></i></span><span class=ct>{c}</span></div>" for n, c in top)


CATS = [("conquest", "Guild Conquest"), ("guild-war", "Guild War"), ("boss-battle", "Guild Boss Battle"),
        ("training", "Training Ground"), ("world-boss", "World Boss")]


def score_text(v):
    if not isinstance(v, (int, float)):
        return E_(str(v))
    for u, n in (("AB", 1e18), ("AA", 1e15), ("T", 1e12), ("B", 1e9), ("M", 1e6)):
        if v >= n:
            return (f"{v/n:.2f}".rstrip("0").rstrip(".")) + u
    return f"{v:,.0f}"


def entry(v):
    return v if isinstance(v, dict) else {"score": v}


_CPU = {"T": 1, "AA": 1e3, "AB": 1e6, "AC": 1e9}


def cp_val(s):      # "8.3AA" -> 8300.0 (in trillions) so CP columns sort correctly
    parts = re.findall(r"(\d+(?:\.\d+)?)\s*(AC|AB|AA|T)", str(s or ""))
    return sum(float(n) * _CPU[u] for n, u in parts) if parts else ""


def pct_val(s):     # "+131.5%" -> 131.5
    m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)%", str(s or "").strip())
    return float(m.group(1)) if m else ""


def date_val(s):    # "Nov 22, 2026" -> sortable day number
    try:
        return datetime.datetime.strptime(str(s).strip(), "%b %d, %Y").toordinal()
    except ValueError:
        return ""


def pct(v):
    if not v: return "<td data-v=''>-</td>"
    return f"<td data-v='{pct_val(v)}' class='mono {'neg' if str(v).startswith('-') else 'pos'}'>{E_(str(v))}</td>"


def plain(v, dv=""):
    return f"<td data-v='{dv}'>{E_(str(v))}</td>" if v else "<td data-v=''>-</td>"


def role_tag(m):
    return f" <small>{E_(m['role'])}</small>" if m.get("role") else ""


# ---- Training Ground "score vs CP" scatter (log-log), one per guild, shown above the Training Ground table.
# Baseline curve is MapleIdle.gg's own fit for the whole server: score ~ e^7.34 * CP^0.24 (CP in raw units, 1T = 1e12).
TG_A, TG_B = 7.34, 0.24
TG_COLORS = {"Hero": "#34d399", "Paladin": "#e8920c", "Dark Knight": "#a78bfa", "Ice/Lightning Mage": "#22d3ee",
             "Fire/Poison Mage": "#fb7d3c", "Bishop": "#f5d02a", "Bowmaster": "#84cc16", "Marksman": "#60a5fa",
             "Night Lord": "#f87171", "Shadower": "#ec4899", "Buccaneer": "#e5532d", "Corsair": "#c9a227"}


def tg_chart(items, key, ck, label):
    """items = [(member, score-entry)] for one content tab (ck = its key, label = its name).
    Returns the chart HTML, or "" if there are fewer than 2 usable points."""
    pts = []
    for m, e in items:
        sc, cpv = e.get("score"), cp_val(e.get("cp"))
        if isinstance(sc, (int, float)) and sc > 0 and cpv != "" and cpv > 0:
            pts.append((m, e, cpv * 1e12, float(sc)))
    if len(pts) < 2:
        return ""
    W, H, L, R, T, B = 720, 380, 58, 16, 14, 44
    lx = [math.log10(p[2]) for p in pts]
    ly = [math.log10(p[3]) for p in pts]
    def span(vals):      # padded log10 range, never narrower than half a decade
        lo, hi = min(vals) - .08, max(vals) + .08
        if hi - lo < .5:
            lo, hi = lo - (.5 - (hi - lo)) / 2, hi + (.5 - (hi - lo)) / 2
        return lo, hi

    def ticks(lo, hi):   # 1-2-5 gridlines, or just powers of ten when the axis spans many decades
        mults = (1,) if hi - lo > 3.2 else (1, 2, 5)
        return [v for k in range(math.floor(lo), math.ceil(hi) + 1) for mm in mults
                for v in [mm * 10 ** k] if lo <= math.log10(v) <= hi]

    xlo, xhi = span(lx)
    ylo, yhi = span(ly)
    px = lambda v: L + (v - xlo) / (xhi - xlo) * (W - L - R)
    py = lambda v: T + (yhi - v) / (yhi - ylo) * (H - T - B)
    ln10 = math.log(10)
    # baseline is score = e^a * CP^b. Training Ground uses MapleIdle's server-wide fit; the other contents have no
    # official baseline, so a straight line is fitted through this guild's own points on the log-log plot instead.
    a = b = None
    if ck == "training":
        a, b = TG_A, TG_B
        base_txt, vs_name = f"Baseline (MapleIdle.gg, whole server) &asymp; e<sup>{TG_A}</sup>&middot;CP<sup>{TG_B}</sup>", "baseline"
    else:
        base_txt, vs_name = "Guild trend (fitted to this guild's members)", "guild trend"
        n_ = len(lx); mx_, my_ = sum(lx) / n_, sum(ly) / n_
        var_ = sum((x - mx_) ** 2 for x in lx)
        if n_ >= 3 and var_ > 1e-9:
            b = sum((x - mx_) * (y - my_) for x, y in zip(lx, ly)) / var_
            a = (my_ - b * mx_) * ln10
    base_log = (lambda x: (a + b * ln10 * x) / ln10) if a is not None else None     # log10(baseline) at log10(CP) = x
    cp_tick = lambda v: short(v / 1e12) if v >= 1e12 else f"{v / 1e12:g}T"

    svg = ""
    for v in ticks(xlo, xhi):
        x = px(math.log10(v))
        svg += (f"<line x1='{x:.1f}' x2='{x:.1f}' y1='{T}' y2='{H - B}' stroke='var(--soft)' stroke-width='1'/>"
                f"<text x='{x:.1f}' y='{H - B + 17}' text-anchor='middle' font-size='11' fill='var(--muted)'>{cp_tick(v)}</text>")
    for v in ticks(ylo, yhi):
        y = py(math.log10(v))
        svg += (f"<line x1='{L}' x2='{W - R}' y1='{y:.1f}' y2='{y:.1f}' stroke='var(--soft)' stroke-width='1'/>"
                f"<text x='{L - 8}' y='{y + 4:.1f}' text-anchor='end' font-size='11' fill='var(--muted)'>{score_text(v)}</text>")
    svg += (f"<line x1='{L}' x2='{W - R}' y1='{H - B}' y2='{H - B}' stroke='var(--line)'/>"
            f"<line x1='{L}' x2='{L}' y1='{T}' y2='{H - B}' stroke='var(--line)'/>"
            f"<text x='{(L + W - R) / 2:.0f}' y='{H - 6}' text-anchor='middle' font-size='12' fill='var(--muted)'>CP at score</text>"
            f"<text transform='translate(14 {(T + H - B) / 2:.0f}) rotate(-90)' text-anchor='middle' font-size='12' fill='var(--muted)'>Training Ground score</text>"
            f"<clipPath id='tgclip-{key}-{ck}'><rect x='{L}' y='{T}' width='{W - L - R}' height='{H - T - B}'/></clipPath>")
    if base_log:
        svg += (f"<g clip-path='url(#tgclip-{key}-{ck})'><line x1='{px(xlo):.1f}' y1='{py(base_log(xlo)):.1f}' x2='{px(xhi):.1f}' y2='{py(base_log(xhi)):.1f}' "
                f"stroke='var(--muted)' stroke-width='1.5' stroke-dasharray='6 5' opacity='.8'/></g>")

    for m, e, cpr, sc in sorted(pts, key=lambda p: p[3]):
        vs = f"{(sc / (math.exp(a) * cpr ** b) - 1) * 100:+.1f}%" if a is not None else ""
        col = TG_COLORS.get(m["class"], "#9ca3af")
        svg += (f"<circle class='tgd nm' cx='{px(math.log10(cpr)):.1f}' cy='{py(math.log10(sc)):.1f}' r='5.5' fill='{col}' "
                f"data-g='{E_(key)}' data-n='{E_(m['name'])}' data-c='{E_(m['class'])}' data-l='{m['level']}' data-cp='{E_(m['cp_text'])}' "
                f"data-r='{m['rank']}' data-k='{E_(m['class'])}' data-sc='{E_(score_text(sc))}' data-cps='{E_(str(e.get('cp')))}' data-vs='{vs}' data-vn='{vs_name}'></circle>")

    order = list(TG_COLORS)
    classes = sorted({p[0]["class"] for p in pts}, key=lambda c: (order.index(c) if c in order else 99, c))
    legend = "".join(f"<button type=button class=tgl data-k='{E_(c)}'><i style='background:{TG_COLORS.get(c, '#9ca3af')}'></i>{E_(c)}</button>" for c in classes)
    y_title = E_(label) + " score"
    return (f"<div class=tgc><h3 class=sh>{E_(label)} score vs CP</h3>"
            f"<p class=hint>Each dot is a member's best {E_(label)} score against their CP at that time. "
            f"Click a class to highlight it, or click a dot to open the profile.</p>"
            f"<svg viewBox='0 0 {W} {H}' role=img aria-label='{E_(label)} score against combat power'>{svg.replace('>Training Ground score<', '>' + y_title + '<')}</svg>"
            f"<div class=tgtip hidden></div>"
            f"<div class=tgleg>{legend}" + (f"<span class=tgbase><b></b>{base_txt}</span>" if base_log else "") + "</div></div>")


def build_guild(g):
    key, name, primary = g["key"], g["name"], g["primary"]
    P = (lambda b: b) if primary else (lambda b: f"{key}-{b}")
    # first link = the guild's name (its home page); the others are plain. On phones the group headings are
    # hidden, so those two carry the guild name as a prefix via data-gn (see the CSS).
    nav = (f"<a class=grp href='#{P('home')}' data-s={P('home')}>{E_(name)}</a>"
           f"<a href='#{P('scores')}' data-s={P('scores')} data-gn='{E_(name)}'>Score Analysis</a>"
           f"<a href='#{P('lookup')}' data-s={P('lookup')} data-gn='{E_(name)}'>Player Lookup</a>")
    res = {"nav": nav, "fashion": {}, "scores": {}, "updated": "", "count": 0,
           "source": f"{cfg['base'].rstrip('/')}/guild/{g['server']}/{name}"}

    latest = f"{g['data']}/latest.json"
    d = json.load(open(latest)) if os.path.exists(latest) else None
    ms = d["members"] if d else []
    if not ms:
        note = (f"<p class=note>{E_(name)} has no data yet. Run the refresh once so its roster is collected "
                f"(the browser helper does this automatically), and this page fills in.</p>")
        res["sections"] = (
            f"<section class='sec gsec{' on' if primary else ''}' id={P('home')} data-g='{key}'><h2 class=title>{E_(name)}</h2>{note}</section>"
            f"<section class=sec id={P('scores')} data-g='{key}'><h2 class=title>Score Analysis</h2>{note}</section>"
            f"<section class=sec id={P('lookup')} data-g='{key}'><h2 class=title>Player Lookup</h2>{note}</section>")
        return res

    res["updated"], res["count"], res["source"] = d["updated"], len(ms), d.get("source", res["source"])

    # fashion: only pictures that really exist; cache-bust so new fits show up
    fashion = json.load(open(g["fjson"])) if os.path.exists(g["fjson"]) else {}
    fashion = {k: dict(v) for k, v in fashion.items() if os.path.exists("docs/" + v["image"])}
    for v in fashion.values():
        v["image"] += "?v=" + v["updated"]
    res["fashion"] = fashion

    snaps = sorted(f for f in glob.glob(f"{g['data']}/20*.json") if not f.endswith(d["updated"] + ".json"))
    prev = {}
    if snaps:
        prev = {m["name"]: m for m in json.load(open(snaps[-1]))["members"]}

    total = sum(m["cp"] for m in ms); mx = max(m["cp"] for m in ms)
    lv = [m["level"] for m in ms]

    def btn(m):
        return (f"<button class=nm data-g='{key}' data-n='{E_(m['name'])}' data-c='{E_(m['class'])}' data-l='{m['level']}' "
                f"data-cp='{E_(m['cp_text'])}' data-r='{m['rank']}'>{E_(m['name'])}</button>")

    cards = "".join(f"<div class=card><b>{v}</b>{k}</div>" for v, k in [
        (len(ms), "members"), (fmt(total), "total CP"), (fmt(total // len(ms)), "average CP"),
        (fmt(int(statistics.median(m["cp"] for m in ms))), "median CP"),
        (round(sum(lv) / len(lv), 1), "average level")])

    # ---- CP distribution as round charts (two views: share of total CP per member, members per CP bracket)
    th = g.get("theme") or {}
    PALETTE = th.get("palette") or ["#e4b46c", "#c4451c", "#ee9b8c", "#cc9c54", "#fbe9c8", "#b0261c", "#f0a15a", "#d9824a", "#a8793a"]
    OTHERS = th.get("others") or "#5b4630"

    def mix(c1, c2, t):
        a_, b_ = [int(c1[i:i + 2], 16) for i in (1, 3, 5)], [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
        return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a_, b_))

    def donut_view(slices, big, small, label):
        R = 80; C = 2 * math.pi * R
        tot = sum(s["v"] for s in slices) or 1
        gap = 1.6 if len(slices) > 1 else 0
        cum, circles, legend = 0.0, "", ""
        for i, s in enumerate(slices):
            L = s["v"] / tot * C
            dash = max(L - gap, 0.6)
            pt = f"{s['v'] / tot * 100:.1f}%"
            at = f"data-s={i} data-l='{E_(s['label'])}' data-v='{E_(s['text'])}' data-p='{pt}'"
            circles += (f"<circle class=sl {at} cx=110 cy=110 r={R} fill=none stroke='{s['color']}' stroke-width=34 "
                        f"stroke-dasharray='{dash:.2f} {C - dash:.2f}' stroke-dashoffset='{-cum:.2f}'></circle>")
            legend += (f"<div class=dl {at}><i class=dot style='background:{s['color']}'></i>"
                       f"<span class=dn>{s.get('html') or E_(s['label'])}</span><span class=dv>{E_(s['text'])}</span><span class=dp>{pt}</span></div>")
            cum += L
        return (f"<div class=dview><div class=dwrap><svg viewBox='0 0 220 220' role=img aria-label='{E_(label)}'>"
                f"<g transform='rotate(-90 110 110)'>{circles}</g></svg>"
                f"<div class=dc><b>{E_(big)}</b><span>{E_(small)}</span></div></div><div class=dleg>{legend}</div></div>")

    by_cp = sorted(ms, key=lambda m: -m["cp"])
    if len(by_cp) > 9:
        top, rest = by_cp[:8], by_cp[8:]
        mslices = [{"label": m["name"], "v": m["cp"], "text": m["cp_text"], "color": PALETTE[i], "html": btn(m)} for i, m in enumerate(top)]
        mslices.append({"label": f"Others ({len(rest)})", "v": sum(m["cp"] for m in rest), "text": fmt(sum(m["cp"] for m in rest)), "color": OTHERS})
    else:
        mslices = [{"label": m["name"], "v": m["cp"], "text": m["cp_text"], "color": PALETTE[i], "html": btn(m)} for i, m in enumerate(by_cp)]

    bk = collections.Counter(int(math.log2(max(m["cp"], 1))) for m in ms)
    ks = [k for k in range(max(bk), min(bk) - 1, -1) if bk.get(k)]
    bslices = [{"label": f"{short(2**k)} to {short(2**(k+1))}", "v": bk[k], "text": f"{bk[k]} member{'s' if bk[k] != 1 else ''}",
                "color": mix(th.get("gold") or "#e4b46c", th.get("ramp_end") or "#7a3a1e", i / max(len(ks) - 1, 1))} for i, k in enumerate(ks)]

    donut = (f"<div class=donut><div class=dtabs><button type=button class='dtab on'>Share of total CP</button>"
             f"<button type=button class=dtab>Members per CP bracket</button></div>"
             f"{donut_view(mslices, fmt(total), 'total CP', 'Share of total CP by member')}"
             + donut_view(bslices, str(len(ms)), "members", "Members per CP bracket").replace("<div class=dview>", "<div class=dview hidden>", 1)
             + "</div>")

    roles = bars(collections.Counter((m.get("role") or "Member") for m in ms))
    cls_html = bars(collections.Counter(m["class"] for m in ms))
    cls_opts = "".join(f"<option value='{E_(c)}'>{E_(c)}</option>" for c in sorted({m["class"] for m in ms}))

    rows = ""
    for m in ms:
        old = prev.get(m["name"]); delta = ""
        if old:
            dd = m["cp"] - old["cp"]; delta = ("+" if dd >= 0 else "-") + fmt(abs(dd)) if dd else "0"
        elif prev: delta = "new"
        try: rk = int(m["rank"])
        except (TypeError, ValueError): rk = 99
        cl = f" class=top{rk}" if rk <= 3 else ""
        rows += (f"<tr{cl} data-name='{E_(m['name'].lower())}' data-cls='{E_(m['class'])}'>"
                 f"<td data-v={m['rank']}>{m['rank']}</td><td data-v='{E_(m['name'].lower())}'>{btn(m)}{role_tag(m)}</td>"
                 f"<td data-v='{E_(m['class'])}'>{E_(m['class'])}</td><td data-v={m['level']}>{m['level']}</td>"
                 f"<td data-v={m['cp']}><div class=cpbar style='width:{m['cp']/mx*100:.1f}%'></div>{m['cp_text']}</td><td>{delta}</td></tr>")

    banner = ""
    bf = g.get("banner")
    if bf and os.path.exists("docs/" + bf):
        w, h = img_size("docs/" + bf) or (3, 1)
        ar = w / h     # keep the picture's own shape; on phones very wide pictures are shown a little taller (2:1)
        banner = (f'<img class=banner src="{E_(bf)}?v={int(os.path.getmtime("docs/" + bf))}" width={w} height={h} '
                  f'style="--ar:{ar:.4f};--arm:{min(ar, 2):.4f}" alt="{E_(name)} guild banner">')

    welcome_html = ""
    if (g.get("welcome") or "").strip():
        blocks = [x.strip() for x in re.split(r"\n\s*\n", g["welcome"].strip()) if x.strip()]
        wp = []
        for i, blk in enumerate(blocks):
            lines = [l.strip() for l in blk.split("\n") if l.strip()]
            if i == 0:
                wp.append("<p class=wel-lead>" + "<br>".join(E_(l) for l in lines) + "</p>")
            else:
                wp.append(f"<h2 class=wel-title>{E_(lines[0])}</h2>" + "".join(f"<p class=wel-sub>{E_(l)}</p>" for l in lines[1:]))
        welcome_html = "<div class=welcome>" + "".join(wp) + "</div>"

    home = f"""<section class="sec gsec{' on' if primary else ''}" id={P('home')} data-g='{key}'>
  {welcome_html}
  {banner}
  <h2 class=title>{E_(name)} Overview</h2><p class=sub>{E_(where(g))} · updated {E_(d['updated'])}</p>
  <div class=cards>{cards}</div>
  <h2 class=h>All Members by CP</h2><p class=hint>Click a name for details. Click a column heading to sort.</p>
  <div class=tools><input type=search class=q placeholder="Search character" aria-label="Search character">
    <select class=cf aria-label="Filter by class"><option value="">All classes</option>{cls_opts}</select><span class=cnt></span></div>
  <div class=tw><table class=sortable><thead><tr><th>#</th><th>Character</th><th>Class</th><th data-first=desc>Level</th><th data-first=desc>Combat Power</th><th>Change since last update</th></tr></thead><tbody>{rows}</tbody></table></div>
  <h2 class=h>CP Distribution</h2><p class=hint>Hover a slice for details. Switch the view with the buttons. Click a name to open their profile.</p>
  {donut}
  <h2 class=h>Rank Distribution</h2><p class=hint>Guild titles across the roster</p>
  <div>{roles}</div>
  <h2 class=h>Classes</h2><p class=hint>Members per class</p>
  <div>{cls_html}</div>
</section>"""

    tab_links, panels = "", ""
    for ck, label in CATS:
        items = [(m, entry(m["scores"][ck])) for m in ms if (m.get("scores") or {}).get(ck) is not None]
        items.sort(key=lambda x: -x[1]["score"] if isinstance(x[1].get("score"), (int, float)) else 0)
        if items:
            body = "".join(
                f"<tr class='{'top'+str(i+1) if i < 3 else ''}' data-name='{E_(m['name'].lower())}' data-cls='{E_(m['class'])}'>"
                f"<td data-v={i+1}>{i+1}</td><td data-v='{E_(m['name'].lower())}'>{btn(m)}{role_tag(m)}</td>"
                f"<td data-v='{E_(m['class'])}'>{E_(m['class'])}</td><td data-v={m['level']}>{m['level']}</td>"
                f"<td class=mono data-v='{e.get('score') if isinstance(e.get('score'), (int, float)) else ''}'>{score_text(e.get('score'))}</td>"
                f"{plain(e.get('cp'), cp_val(e.get('cp')))}{pct(e.get('vs_all'))}{pct(e.get('vs_class'))}"
                f"{plain(e.get('date'), date_val(e.get('date')))}</tr>"
                for i, (m, e) in enumerate(items))
            sc_cls = "".join(f"<option value='{E_(c)}'>{E_(c)}</option>" for c in sorted({m['class'] for m, _ in items}))
            tools = (f"<div class=tools><input type=search class=sq placeholder='Search character' aria-label='Search character'>"
                     f"<select class=sf aria-label='Filter by class'><option value=''>All classes</option>{sc_cls}</select>"
                     f"<select class=sp aria-label='Performance'><option value=''>All players</option>"
                     f"<option value='all+'>Above average (+ vs All)</option><option value='all-'>Below average (- vs All)</option>"
                     f"<option value='cls+'>Above class average (+ vs Class)</option><option value='cls-'>Below class average (- vs Class)</option></select>"
                     f"<label class=sl>Sort by</label>"
                     f"<select class=ss aria-label='Sort by'><option value=4 selected>Best Score</option><option value=5>CP at Score</option>"
                     f"<option value=6>vs All</option><option value=7>vs Class</option><option value=3>Level</option>"
                     f"<option value=8>Date</option><option value=1>Character</option><option value=2>Class</option><option value=0>Rank</option></select>"
                     f"<button type=button class=sd>\u2193 Descending</button><span class=cnt></span></div>")
            table = (f"{tools}<div class=tw><table class=sortable><thead><tr><th>#</th><th>Character</th><th>Class</th>"
                     f"<th data-first=desc>Level</th><th data-first=desc class=desc>Best Score</th><th data-first=desc>CP at Score</th>"
                     f"<th data-first=desc>vs All</th><th data-first=desc>vs Class</th><th data-first=desc>Date</th></tr></thead>"
                     f"<tbody>{body}</tbody></table></div>")
        else:
            table = (f"<p class=note>No {label} scores have been collected for this guild yet. "
                     f"This tab fills in automatically once the daily update includes them.</p>")
        if items:
            table = tg_chart(items, key, ck, label) + table
        tab_links += f"<a href='#{P(ck)}' data-t={P(ck)} data-sec={P('scores')}>{label}</a>"
        panels += f"<div class=panel data-t={P(ck)} data-sec={P('scores')}>{table}</div>"
    scores_sec = (f"<section class=sec id={P('scores')} data-g='{key}'><h2 class=title>{E_(name)} Score Analysis</h2>"
                  f"<p class=sub>Each member's best score in every guild content. Pick a tab.</p>"
                  f"<div class=tabs>{tab_links}</div>{panels}</section>")

    scores_js = {}
    for m in ms:
        prow = []
        for ck, label in CATS:
            v = (m.get("scores") or {}).get(ck)
            if v is None:
                continue
            e = entry(v)
            prow.append({"label": label, "score": score_text(e.get("score")), "cp": e.get("cp") or "",
                         "vs_all": e.get("vs_all") or "", "vs_class": e.get("vs_class") or "", "date": e.get("date") or ""})
        if prow:
            scores_js[m["name"].lower()] = prow
    res["scores"] = scores_js

    lookup_cards = "".join(f"<div class=lr data-name='{E_(m['name'].lower())}'>{btn(m)}"
                           f"<span>{E_(m['class'])} · Lv {m['level']} · {E_(m['cp_text'])}</span></div>" for m in ms)
    lookup = (f"<section class='sec lksec' id={P('lookup')} data-g='{key}'><h2 class=title>Player Lookup</h2>"
              f"<p class=sub>Find a member of {E_(name)}</p>"
              f"<div class=lk><input type=search class=lq placeholder='Type a character name' aria-label='Character name'></div>"
              f"<div class=lres>{lookup_cards}</div></section>")

    res["sections"] = home + scores_sec + lookup
    return res


TEMPLATE = r"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><meta name=theme-color content="#0d0b09">
<title>__TITLE__ - Guild Dashboard</title>
__HEAD_EXTRA__
<link rel=stylesheet href="https://fonts.googleapis.com/css2?family=Cinzel:wght@600;700&family=Nunito:wght@400;600;700&display=swap">
<style>
__FONTFACES__:root{--bg1:#0d0b09;--bg2:#130e0a;--bg3:#0a0806;--glow-rgb:204,156,84;--aside1:#17110b;--aside2:#0e0a07;--hover:#2f2018;--hover2:#33221a;--active:#3a2616;--soft:#3a2a1e;--soft2:#2a1c14;--gold-rgb:228,180,108;--display:"Honey Mushroom",Cinzel,Georgia,serif;--serif:"Veloire",Cinzel,Georgia,serif;--bg:#0d0b09;--wood:#1f1710;--wood2:#15100b;--line:#7a5a2c;--gold:#e4b46c;--gold2:#cc9c54;--maple:#c4451c;--ink:#fbe9c8;--muted:#c0a885;--lav:#ee9b8c}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;display:flex;min-height:100vh;color:var(--ink);font:15px/1.5 Nunito,system-ui,sans-serif;background-color:var(--bg);background-image:radial-gradient(900px 420px at 60% 0,rgba(var(--glow-rgb),.14),transparent),linear-gradient(var(--bg1),var(--bg2) 45%,var(--bg3));background-attachment:fixed}
a{color:var(--lav);text-decoration:none} a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--gold);outline-offset:2px}
.mono{font-variant-numeric:tabular-nums}
aside{position:sticky;top:0;align-self:flex-start;height:100vh;width:250px;flex:none;padding:24px 14px;background:linear-gradient(var(--aside1),var(--aside2));border-right:1px solid var(--line);overflow-y:auto;display:flex;flex-direction:column}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.brand.haslogo{text-align:center}
.logo{display:block;width:min(100%,196px);height:auto;margin:0 auto 6px;filter:drop-shadow(0 6px 14px #000a)}
.brand h1{margin:0;font:400 26px/1.1 var(--display);letter-spacing:.12em;text-transform:uppercase;color:var(--gold)}
.brand p{margin:4px 0 0;color:var(--muted);font-size:13px}
nav{margin-top:22px;display:flex;flex-direction:column;gap:2px}
.grp{margin:16px 10px 6px;font:400 14px var(--display);letter-spacing:.14em;text-transform:uppercase;color:var(--gold2)}
nav a{display:block;padding:8px 12px;border-radius:8px;color:var(--ink);border-left:3px solid transparent}
nav a:hover{background:var(--hover);text-decoration:none}
nav a.grp{margin:14px 0 2px;padding:7px 12px;font:400 24px/1.2 var(--display);letter-spacing:.05em;color:var(--gold)}
nav a.grp:first-child{margin-top:0}
nav a.on{background:var(--active);color:var(--gold);border-left-color:var(--gold);font-weight:700}
.foot{margin-top:auto;padding:16px 10px 0;color:#8f7d68;font-size:12px}
.content{flex:1;min-width:0}
.inner{max-width:1020px;margin:0 auto;padding:22px 28px 10px}
.sec{display:none} .sec.on{display:block}
.banner{display:block;width:100%;height:auto;aspect-ratio:var(--ar,3);object-fit:cover;object-position:center;margin:0 auto 6px;border:2px solid var(--gold2);border-radius:16px;box-shadow:0 12px 40px #000a,0 0 0 5px var(--wood)}
.title{margin:18px 0 2px;font:400 34px/1.2 var(--display);letter-spacing:.04em;color:var(--gold)}
.sub{margin:0 0 6px;color:var(--muted);font-family:var(--serif);font-size:17px}
.note{background:var(--wood2);border:1px solid var(--line);border-radius:12px;padding:16px 18px;color:var(--muted);max-width:640px}
h2.h{font:400 24px var(--display);letter-spacing:.08em;color:var(--gold);margin:32px 0 6px;display:flex;align-items:center;gap:14px}
h2.h::after{content:"";flex:1;height:1px;background:linear-gradient(90deg,var(--gold2),transparent)}
.hint{margin:0 0 12px;color:var(--muted);font-size:13px}
small{color:var(--lav);margin-left:6px}
.cards{display:flex;gap:14px;flex-wrap:wrap;margin-top:16px}
.card{background:linear-gradient(var(--wood),var(--wood2));border:1px solid var(--line);border-radius:12px;padding:14px 20px;min-width:130px;color:var(--muted);box-shadow:inset 0 1px 0 #ffffff14}
.card b{display:block;font:400 28px var(--serif);color:var(--gold)}
.hrow{display:grid;grid-template-columns:clamp(100px,26vw,170px) 1fr 34px;align-items:center;gap:10px;margin:5px 0;max-width:640px;font-size:14px}
.hrow .lb{color:var(--ink);overflow-wrap:anywhere}
.hrow .tr{display:flex;align-items:center;height:16px}
.hrow .tr i{display:block;height:13px;border-radius:0 4px 4px 0;background:linear-gradient(90deg,var(--maple),var(--gold));min-width:2px}
.hrow .tr i.zero{background:var(--soft)}
.hrow .ct{text-align:right;color:var(--muted)}
.tools{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:0 0 12px}
.tools input,.tools select,.lk input{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:8px;padding:8px 12px;min-width:0}
.tools input{width:min(100%,260px)} .tools .cnt{color:var(--muted);font-size:13px}
.tw{overflow-x:auto} .sub+.tw{margin-top:14px}
table{width:100%;border-collapse:collapse;background:var(--wood2);border-radius:12px;overflow:hidden;box-shadow:0 0 0 1px var(--line)}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--soft);position:relative}
th{background:var(--wood);color:var(--gold);font:400 14px var(--serif);letter-spacing:.06em;text-transform:uppercase;border-bottom:2px solid var(--gold2);white-space:nowrap}
table.sortable th{cursor:pointer;user-select:none}
th.asc::after{content:" \25B2"} th.desc::after{content:" \25BC"}
tr:hover td{background:var(--hover2)}
.top1 td:first-child{color:var(--gold);font-weight:700} .top2 td:first-child{color:#d8dbe6;font-weight:700} .top3 td:first-child{color:#d38a4f;font-weight:700}
.cpbar{position:absolute;left:0;top:0;bottom:0;background:linear-gradient(90deg,rgba(var(--gold-rgb),.22),rgba(var(--gold-rgb),.04));z-index:0}
td:nth-child(5){white-space:nowrap}
.panel td:nth-child(9),small{white-space:nowrap}
.nm{background:none;border:0;color:var(--lav);font:inherit;font-weight:600;cursor:pointer;padding:0;text-align:left} .nm:hover{color:var(--gold);text-decoration:underline}
.lk{margin-top:10px} .lk input{width:min(100%,360px);font-size:16px}
.lres{margin-top:14px;display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px}
.lr{background:linear-gradient(var(--wood),var(--wood2));border:1px solid var(--line);border-radius:12px;padding:10px 14px;display:flex;flex-direction:column;min-width:0}
.lr span{color:var(--muted);font-size:13px}
.about p{max-width:680px}
nav a.cta{margin:2px 0 4px;border:1px solid var(--gold2);color:var(--gold);font-weight:700;text-align:center}
nav a.cta:hover{background:var(--active)}
.appform{max-width:680px;display:grid;gap:16px;margin-top:18px}
.appform label{display:grid;gap:6px;color:var(--muted);font-size:14px}
.appform input,.appform select,.appform textarea{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:8px;padding:10px 12px;width:100%;min-width:0}
.appform textarea{resize:vertical}
.appform input:focus,.appform select:focus,.appform textarea:focus{outline:2px solid var(--gold);outline-offset:1px}
.row2{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
.appform button{justify-self:start;font:inherit;font-weight:700;color:#1a1008;background:linear-gradient(var(--gold),var(--gold2));border:0;border-radius:10px;padding:11px 24px;cursor:pointer}
.appform button:disabled{opacity:.5;cursor:not-allowed}
.appreq{margin:0;padding:10px 14px;border-left:3px solid var(--gold2);background:var(--wood2);border-radius:6px;color:var(--ink);font-size:14px;white-space:pre-line}
.appreq[hidden]{display:none}
#appmsg{margin:0;min-height:1.4em} #appmsg.good{color:#7fd99a} #appmsg.bad{color:#ff8a7a}
.appnote{margin:0;color:var(--muted);font-size:12px}
.welcome{max-width:780px;margin:4px auto 22px;text-align:center;padding:24px 28px;border:1px solid var(--line);border-radius:16px;background:linear-gradient(var(--wood),var(--wood2));box-shadow:inset 0 1px 0 #ffffff14}
.wel-lead{margin:0 0 14px;font-size:16px;line-height:1.7}
.wel-title{font:400 34px/1.2 var(--display);color:var(--gold);margin:6px 0 4px;letter-spacing:.03em}
.wel-sub{margin:0;font-style:italic;color:var(--muted);font-size:16px}
.donut{margin-top:6px}
.dtabs{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 18px}
.dtab{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:999px;padding:7px 14px;cursor:pointer}
.dtab:hover{background:var(--hover2)} .dtab.on{border-color:var(--gold);color:var(--gold);background:var(--active);font-weight:700}
.dview{display:flex;flex-wrap:wrap;gap:28px;align-items:center} .dview[hidden]{display:none}
.dwrap{position:relative;width:min(100%,290px);flex:none}
.dwrap svg{display:block;width:100%;height:auto;filter:drop-shadow(0 8px 18px #0009)}
.sl{transition:stroke-width .15s,opacity .15s;cursor:pointer} .sl.hl{stroke-width:41}
.dview.hov .sl:not(.hl){opacity:.4}
.dc{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:0 24%;pointer-events:none}
.dc b{font:400 clamp(18px,2.4vw,26px)/1.15 var(--serif);color:var(--gold);overflow-wrap:anywhere}
.dc span{color:var(--ink);font-size:14px;line-height:1.3} .dc i{font-style:normal;color:var(--muted);font-size:13px}
.dleg{flex:1;min-width:250px;display:grid;gap:3px}
.dl{display:grid;grid-template-columns:14px minmax(0,1fr) auto 54px;gap:10px;align-items:center;padding:5px 8px;border-radius:8px;font-size:14px}
.dl.hl{background:var(--soft2)}
.dot{width:12px;height:12px;border-radius:4px;display:block}
.dn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dv{color:var(--gold);font-family:var(--serif);font-size:15px;white-space:nowrap}
.dp{color:var(--muted);text-align:right;font-size:13px}
dialog{max-height:90vh;overflow:auto;max-width:min(92vw,560px)}
.pstw{margin:16px 0 4px;text-align:left}
.pstt{font:400 15px var(--display);letter-spacing:.1em;text-transform:uppercase;color:var(--gold2);margin-bottom:6px;text-align:center}
table.pst{width:100%;min-width:290px;font-size:13px}
.pst th{font-size:10px;padding:6px 8px} .pst td{padding:5px 8px}
.pst td.sc{color:var(--gold);font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap}
.pstn{color:var(--muted);font-size:12px;margin:12px 0 0}
.mrow{display:grid;grid-template-columns:clamp(100px,22vw,170px) 1fr auto;align-items:center;gap:12px;margin:7px 0}
.mn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mt{height:16px;background:var(--soft2);border-radius:4px;overflow:hidden}
.mt i{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,var(--maple),var(--gold))}
.mv{font-family:var(--serif);font-size:17px;color:var(--gold);font-variant-numeric:tabular-nums;white-space:nowrap;text-align:right;min-width:92px}
h3.sh{font:400 18px var(--display);letter-spacing:.08em;color:var(--gold2);margin:26px 0 2px}
.tabs{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 16px}
.tabs a{padding:7px 14px;border:1px solid var(--line);border-radius:999px;color:var(--ink);background:var(--wood2);white-space:nowrap}
.tabs a:hover{background:var(--hover2);text-decoration:none}
.tabs a.on{border-color:var(--gold);color:var(--gold);background:var(--active);font-weight:700}
.panel{display:none} .panel.on{display:block}
.tools .sl{color:var(--muted);font-size:13px;margin-left:6px}
.tools button{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:8px;padding:8px 12px;cursor:pointer}
.tools button:hover{border-color:var(--gold);color:var(--gold)}
.pos{color:#7fd99a} .neg{color:#ff8a7a}
footer{max-width:1020px;margin:0 auto;padding:6px 28px 40px;color:#8f7d68;font-size:13px}
dialog{background:linear-gradient(var(--wood),var(--wood2));color:var(--ink);border:2px solid var(--gold2);border-radius:16px;padding:26px 36px;min-width:260px;text-align:center;box-shadow:0 20px 60px #000a}
dialog::backdrop{background:#0a0806d9}
dialog .fit{margin:14px auto 2px}
dialog .fit img{max-height:min(52vh,420px);max-width:100%;height:auto;border-radius:10px;image-rendering:pixelated;background:var(--soft2)}
dialog .fitdate{color:#8f7d68;font-size:12px;margin:4px 0 0}
dialog h3{margin:0 0 4px;color:var(--gold);font:400 32px var(--display)} dialog .big{font:400 34px var(--serif);color:var(--gold);margin:14px 0 4px} dialog .meta{color:var(--muted)}
.tgc{position:relative;margin:0 0 20px;padding:14px 14px 12px;background:linear-gradient(var(--wood),var(--wood2));border:1px solid var(--line);border-radius:12px}
.tgc h3.sh{margin-top:0}
.tgc svg{display:block;width:100%;height:auto}
.tgd{cursor:pointer;stroke:var(--wood2);stroke-width:1.5;transition:opacity .15s}
.tgd:hover{stroke:var(--ink);stroke-width:2}
.tgc.sel .tgd{opacity:.12} .tgc.sel .tgd.on{opacity:1}
.tgleg{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:10px}
.tgl{font:inherit;font-size:13px;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:999px;padding:4px 11px;cursor:pointer;display:inline-flex;align-items:center;gap:7px}
.tgl:hover{background:var(--hover2)} .tgl.on{border-color:var(--gold);color:var(--gold);background:var(--active)}
.tgl i{width:10px;height:10px;border-radius:50%;display:block}
.tgbase{color:var(--muted);font-size:12px;display:inline-flex;align-items:center;gap:7px}
.tgbase b{width:22px;border-top:2px dashed var(--muted);display:block}
.tgtip{position:absolute;z-index:3;pointer-events:none;transform:translate(-50%,-100%);min-width:150px;padding:8px 12px;background:var(--wood);border:1px solid var(--gold2);border-radius:10px;box-shadow:0 8px 24px #000a;font-size:13px;line-height:1.45;text-align:left}
.tgtip[hidden]{display:none} .tgtip b{display:block;color:var(--gold);font-size:14px} .tgtip span{display:block;color:var(--muted)}
@media (max-width:820px){
  body{display:block}
  html{scroll-padding-top:124px}   /* linked pages (#purify-home...) land below the sticky menu */
  aside{position:sticky;top:0;z-index:6;width:auto;height:auto;padding:10px 14px;border-right:0;border-bottom:1px solid var(--line);overflow:visible;display:block}
  .brand{display:flex;align-items:center;gap:10px} .brand h1{font-size:18px} .brand p{margin:0}
  .brand.haslogo{text-align:left} .logo{width:46px;margin:0}
  nav{margin-top:8px;flex-direction:row;gap:6px;overflow-x:auto;padding-bottom:2px}
  div.grp,.foot{display:none}
  nav a.grp{margin:0;padding:6px 14px;font-size:17px}
  nav a[data-gn]::before{content:attr(data-gn) " \00b7 ";color:var(--muted)}
  nav a{flex:none;white-space:nowrap;border:1px solid var(--line);border-radius:999px;padding:6px 12px;border-left-width:1px}
  nav a.on{border-color:var(--gold)}
  .inner{padding:16px 14px 6px} footer{padding:6px 14px 40px}
  .title{font-size:24px}
  .banner{aspect-ratio:var(--arm,2)}
}
__THEMES__</style>
<aside>
  <div class="brand__BRANDCLS__">__LOGO__<h1__H1ATTR__>__BRAND__</h1><p>__BRANDSUB__</p></div>
  <nav aria-label="Pages">
    __NAV__
  </nav>
  <div class=foot>Updated __UPDATED__</div>
</aside>
<div class=content><div class=inner>
__SECTIONS__
<section class="sec about" id=about>
  <h2 class=title>About &amp; Credits</h2>
  <p>All guild statistics come from <a href="https://mapleidle.gg">MapleIdle.gg</a>, a fan-made project. Huge thanks to its creator for collecting and publishing this data.</p>
  <p>This is an unofficial fan site for the __NAMES__ guild(s). It is not affiliated with Nexon or MapleIdle.gg.</p>
__HISTORY__
  <p>Sources: __SOURCES__. The numbers refresh once a day.</p>
</section>
</div>
<footer>Data from <a href="https://mapleidle.gg">MapleIdle.gg</a>. Unofficial fan site.<span id=adm hidden>__ADMLINKS__</span></footer></div>
<dialog id=pop></dialog>
<script>
const FASHION = __FASHION__;
const SCORES = __SCORES__;
const secs=[...document.querySelectorAll('.sec')],links=[...document.querySelectorAll('nav a[data-s]')];
const TABS=[...document.querySelectorAll('.tabs a')],PANELS=[...document.querySelectorAll('.panel')];
const TABSEC={},lastTab={};
TABS.forEach(a=>{TABSEC[a.dataset.t]=a.dataset.sec;if(!lastTab[a.dataset.sec])lastTab[a.dataset.sec]=a.dataset.t});
let cur=null;
function route(){let h=(location.hash||'#home').slice(1);
  if(TABSEC[h]){lastTab[TABSEC[h]]=h;h=TABSEC[h]}
  const id=secs.some(s=>s.id===h)?h:'home';
  const cs=secs.find(s=>s.id===id);document.documentElement.dataset.guild=(cs&&cs.dataset.g)||'';
  const tc=document.querySelector('meta[name=theme-color]'),bg1=getComputedStyle(document.documentElement).getPropertyValue('--bg1').trim();if(tc&&bg1)tc.content=bg1;
  secs.forEach(s=>s.classList.toggle('on',s.id===id));links.forEach(a=>a.classList.toggle('on',a.dataset.s===id));
  TABS.forEach(a=>a.classList.toggle('on',lastTab[a.dataset.sec]===a.dataset.t));
  PANELS.forEach(p=>p.classList.toggle('on',lastTab[p.dataset.sec]===p.dataset.t));
  if(id!==cur){window.scrollTo(0,0);cur=id}}
addEventListener('hashchange',route);route();

function sortRows(t,i,dir){const body=t.tBodies[0],r=[...body.rows];
  const v=x=>x.cells[i].dataset.v??x.cells[i].textContent.trim();
  const num=r.every(x=>{const s=v(x);return s===''||!isNaN(s)});
  r.sort((a,b)=>{const x=v(a),y=v(b);if(x===''&&y==='')return 0;if(x==='')return 1;if(y==='')return -1;
    return (num?x-y:x.localeCompare(y))*dir});r.forEach(x=>body.append(x))}
function applySort(t,i,dir){sortRows(t,i,dir);const ths=[...t.querySelectorAll('th')];
  ths.forEach(o=>o.classList.remove('asc','desc'));ths[i].classList.add(dir>0?'asc':'desc')}
document.querySelectorAll('table.sortable').forEach(t=>{const ths=[...t.querySelectorAll('th')];
  ths.forEach((h,i)=>{let asc=h.classList.contains('desc')&&h.dataset.first==='desc';
    h.onclick=()=>{asc=!asc;const dir=(asc?1:-1)*(h.dataset.first==='desc'?-1:1);applySort(t,i,dir);
      const p=t.closest('.panel');if(p){const ss=p.querySelector('.ss');if(ss){ss.value=i;p.dataset.dir=dir;
        p.querySelector('.sd').textContent=dir<0?'\u2193 Descending':'\u2191 Ascending'}}}})});

document.querySelectorAll('.panel').forEach(p=>{
  const t=p.querySelector('table'),ss=p.querySelector('.ss');if(!t||!ss)return;
  const sd=p.querySelector('.sd'),sq=p.querySelector('.sq'),sf=p.querySelector('.sf'),sp=p.querySelector('.sp'),cn=p.querySelector('.cnt'),rows=[...t.tBodies[0].rows];
  p.dataset.dir=-1;
  function go(){const dir=+p.dataset.dir;applySort(t,+ss.value,dir);sd.textContent=dir<0?'\u2193 Descending':'\u2191 Ascending'}
  function filt(){const s=sq.value.trim().toLowerCase(),c=sf.value;let n=0;
    const m=sp.value,col=m.startsWith('all')?6:7;
    const perf=r=>{if(!m)return true;const v=r.cells[col].dataset.v;if(v===''||v==null)return false;return m.endsWith('+')?+v>0:+v<0};
    rows.forEach(r=>{const ok=(!s||r.dataset.name.includes(s))&&(!c||r.dataset.cls===c)&&perf(r);r.hidden=!ok;if(ok)n++});
    cn.textContent=n+' of '+rows.length+' players'}
  ss.onchange=go;sd.onclick=()=>{p.dataset.dir=-(+p.dataset.dir);go()};sq.oninput=filt;sf.onchange=filt;sp.onchange=filt;filt()});

document.querySelectorAll('.gsec').forEach(sec=>{
  const q=sec.querySelector('.q'),cf=sec.querySelector('.cf'),cnt=sec.querySelector('.cnt'),all=[...sec.querySelectorAll('table.sortable tbody tr')];
  if(!q)return;
  function filt(){const s=q.value.trim().toLowerCase(),c=cf.value;let n=0;
    all.forEach(r=>{const ok=(!s||r.dataset.name.includes(s))&&(!c||r.dataset.cls===c);r.hidden=!ok;if(ok)n++});
    cnt.textContent=n+' of '+all.length+' members'}
  q.oninput=filt;cf.onchange=filt;filt()});

document.querySelectorAll('.lksec').forEach(sec=>{
  const lq=sec.querySelector('.lq');
  lq.oninput=()=>{const s=lq.value.trim().toLowerCase();sec.querySelectorAll('.lres [data-name]').forEach(x=>x.hidden=!!s&&!x.dataset.name.includes(s))}});

const APPLY={endpoint:__APPLYEP__,req:__APPLYREQ__};
(function(){const af=document.getElementById('appform');if(!af)return;
  const t0=Date.now(),msg=document.getElementById('appmsg'),btn=document.getElementById('appbtn'),reqp=document.getElementById('appreq');
  af.guild.onchange=()=>{const r=APPLY.req[af.guild.value]||'';reqp.textContent=r;reqp.hidden=!r};
  if(!APPLY.endpoint){btn.disabled=true;msg.textContent='Applications are not open yet. Please check back soon.'}
  af.onsubmit=async e=>{e.preventDefault();msg.className='';
    const d=Object.fromEntries(new FormData(af));d.t=Date.now()-t0;
    if(!d.guild||d.ign.trim().length<2||d.discord.trim().length<2||d.reason.trim().length<10){
      msg.className='bad';msg.textContent='Please choose a guild and fill in your in-game name, Discord username and a short reason.';return}
    btn.disabled=true;msg.textContent='Sending...';
    try{const r=await fetch(APPLY.endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});
      const j=await r.json().catch(()=>({}));
      if(r.ok&&j.ok){af.reset();reqp.hidden=true;msg.className='good';btn.textContent='Sent';
        msg.textContent='Thank you! Your application has been sent to the officers. We will contact you on Discord.'}
      else{msg.className='bad';msg.textContent=j.error||'Something went wrong. Please try again.';btn.disabled=false}
    }catch(err){msg.className='bad';msg.textContent='Could not send your application. Please try again in a moment.';btn.disabled=false}}})();
const REFRESH_URL=__REFRESHURL__;
if(/[?&]admin\b/.test(location.search)){document.getElementById('adm').hidden=false;
  document.querySelectorAll('#adm a[data-rf]').forEach(a=>a.onclick=e=>{e.preventDefault();
    window.open(REFRESH_URL+(a.dataset.rf==='all'?'':'='+a.dataset.rf),'_blank')})}
const pop=document.getElementById('pop');
const mk=(t,c,x)=>{const e=document.createElement(t);e.className=c;e.textContent=x;return e};
function pcell(v){const td=document.createElement('td');td.textContent=v||'-';if(v)td.className=v.startsWith('-')?'neg':'pos';return td}
function statsBlock(rows){const w=document.createElement('div');w.className='pstw';w.appendChild(mk('div','pstt','Guild content scores'));
  const t=document.createElement('table');t.className='pst';
  const h=t.createTHead().insertRow();['Content','Best score','vs all','vs class'].forEach(x=>{const th=document.createElement('th');th.textContent=x;h.appendChild(th)});
  const tb=t.createTBody();
  rows.forEach(r=>{const tr=tb.insertRow();tr.title=(r.cp?'CP at score: '+r.cp:'')+(r.date?' \u00b7 '+r.date:'');
    tr.insertCell().textContent=r.label;const s=tr.insertCell();s.textContent=r.score;s.className='sc';
    tr.appendChild(pcell(r.vs_all));tr.appendChild(pcell(r.vs_class))});
  w.appendChild(t);return w}
document.querySelectorAll('.donut').forEach(box=>{
  const tabs=[...box.querySelectorAll('.dtab')],views=[...box.querySelectorAll('.dview')];
  tabs.forEach((t,i)=>t.onclick=()=>{tabs.forEach(x=>x.classList.toggle('on',x===t));views.forEach((v,j)=>v.hidden=j!==i)});
  views.forEach(v=>{const c=v.querySelector('.dc'),def=c.innerHTML;
    const on=el=>{v.classList.add('hov');v.querySelectorAll('.hl').forEach(x=>x.classList.remove('hl'));
      v.querySelectorAll('[data-s="'+el.dataset.s+'"]').forEach(x=>x.classList.add('hl'));
      c.replaceChildren(mk('b','',el.dataset.l),mk('span','',el.dataset.v),mk('i','',el.dataset.p))};
    const off=()=>{v.classList.remove('hov');v.querySelectorAll('.hl').forEach(x=>x.classList.remove('hl'));c.innerHTML=def};
    v.querySelectorAll('[data-s]').forEach(el=>{el.addEventListener('mouseenter',()=>on(el));el.addEventListener('mouseleave',off);
      el.addEventListener('click',e=>{if(!e.target.closest('.nm'))on(el)})})})});
document.querySelectorAll('.tgc').forEach(box=>{
  const tip=box.querySelector('.tgtip'),dots=[...box.querySelectorAll('.tgd')],ls=[...box.querySelectorAll('.tgl')];
  ls.forEach(l=>l.onclick=()=>{const on=!l.classList.contains('on');ls.forEach(x=>x.classList.remove('on'));
    box.classList.toggle('sel',on);
    if(on)l.classList.add('on');
    dots.forEach(d=>d.classList.toggle('on',on&&d.dataset.k===l.dataset.k))});
  const line=(t,c)=>{const x=document.createElement(c?'b':'span');x.textContent=t;return x};
  dots.forEach(d=>{
    d.addEventListener('mouseenter',()=>{const r=d.getBoundingClientRect(),b=box.getBoundingClientRect(),vs=d.dataset.vs;
      const rows=[line(d.dataset.n,1),line(d.dataset.c+' · Lv '+d.dataset.l),line('Score '+d.dataset.sc+' at '+d.dataset.cps+' CP')];
      if(vs){const last=line(vs+' vs '+d.dataset.vn);last.className=vs.startsWith('-')?'neg':'pos';rows.push(last)}
      tip.replaceChildren(...rows);
      tip.hidden=false;
      tip.style.left=Math.max(90,Math.min(b.width-90,r.left-b.left+r.width/2))+'px';
      tip.style.top=(r.top-b.top-8)+'px'});
    d.addEventListener('mouseleave',()=>{tip.hidden=true})})});
document.addEventListener('click',e=>{const b=e.target.closest('.nm');if(!b)return;
  const gk=b.dataset.g||'',nk=(b.dataset.n||'').toLowerCase();
  const nodes=[mk('h3','',b.dataset.n),mk('div','meta',b.dataset.c+' \u00b7 Lv '+b.dataset.l),mk('div','big',b.dataset.cp),mk('div','meta','Combat Power \u00b7 Rank #'+b.dataset.r)];
  const f=(FASHION[gk]||{})[nk];
  if(b.closest('.lksec')){   // scores table only in the Player Lookup tabs
    const sc=(SCORES[gk]||{})[nk];
    nodes.push(sc&&sc.length?statsBlock(sc):mk('p','pstn','No guild content scores collected for this player yet.'));}
  if(f&&f.image){const w=document.createElement('div');w.className='fit';
    const img=document.createElement('img');img.alt=b.dataset.n+"'s latest fit";img.src=f.image;
    const dt=mk('p','fitdate','Fit updated '+f.updated);
    img.onerror=()=>{w.remove();dt.remove()};   // if a picture fails to load, hide it instead of showing a broken icon
    w.appendChild(img);nodes.push(w,dt);}
  pop.replaceChildren(...nodes);pop.showModal()});
pop.addEventListener('click',e=>{if(e.target===pop)pop.close()});
</script>"""

FONT_FMT = {".ttf": "truetype", ".otf": "opentype", ".woff2": "woff2", ".woff": "woff"}
FONT_DIRS = ("docs/fonts", "docs", "fonts", ".")


def _norm(n):
    return n.lower().replace(" ", "").replace("-", "").replace("_", "")


def font_face(family, key):
    """Find the font file for `family` (any name containing `key`, in any of FONT_DIRS, or inside a .zip),
    copy it into docs/fonts/ and return the @font-face rule. Returns "" if there is no such file."""
    os.makedirs("docs/fonts", exist_ok=True)
    for d in FONT_DIRS:                      # unpack zips that were uploaded as they came from the font site
        for zf in glob.glob(os.path.join(d, "*.zip")):
            try:
                with zipfile.ZipFile(zf) as z:
                    for m in z.namelist():
                        base = os.path.basename(m)
                        if base and os.path.splitext(base)[1].lower() in FONT_FMT and key in _norm(base):
                            dest = os.path.join("docs", "fonts", base)
                            if not os.path.exists(dest):
                                open(dest, "wb").write(z.read(m))
            except zipfile.BadZipFile:
                pass
    cands = []
    for d in FONT_DIRS:
        for f in glob.glob(os.path.join(d, "*")):
            low = _norm(os.path.basename(f))
            if os.path.splitext(low)[1] in FONT_FMT and key in low:
                cands.append((("italic" in low or "oblique" in low), ("bold" in low), d != "docs/fonts", f))
    if not cands:
        print(f"font {family}: no file found (looked for a .ttf/.otf/.woff with '{key}' in its name)")
        return ""
    f = sorted(cands)[0][3]; n = os.path.basename(f); dest = os.path.join("docs", "fonts", n)
    if os.path.abspath(f) != os.path.abspath(dest):
        shutil.copyfile(f, dest)
    print(f"font {family}: using {f}")
    return (f'@font-face{{font-family:"{family}";src:url("fonts/{urllib.parse.quote(n)}?v={int(os.path.getmtime(dest))}") '
            f'format("{FONT_FMT[os.path.splitext(n)[1].lower()]}");font-weight:400;font-style:normal;font-display:swap}}\n')


fontfaces = font_face("Veloire", "veloire") + font_face("Honey Mushroom", "honeymushroom")

LOGO = "omakase-logo.png"       # files inside docs/ ; missing files are simply skipped
SITE_URL = cfg.get("site_url", "https://snorlaxgta-dot.github.io/omakase-dashboard/")
def has(f): return os.path.exists("docs/" + f)
def ver(f): return f"{f}?v={int(os.path.getmtime('docs/' + f))}"
logo_html = f'<img class=logo src="{ver(LOGO)}" alt="{{}} logo">' if has(LOGO) else ""
head_extra = ""
if has("favicon.png"): head_extra += f'<link rel=icon type=image/png href="{ver("favicon.png")}">\n'
if has("apple-touch-icon.png"): head_extra += '<link rel=apple-touch-icon href="apple-touch-icon.png">\n'
if has(LOGO):   # preview card when the link is pasted in Discord etc.
    head_extra += (f'<meta property=og:title content="{{}} - Guild Dashboard">\n'
                   f'<meta property=og:description content="Guild stats from MapleStory Idle RPG">\n'
                   f'<meta property=og:image content="{SITE_URL.rstrip("/")}/{LOGO}">\n<meta name=twitter:card content=summary>\n')

guilds = load_guilds(cfg)
APPLY_EP = (cfg.get("apply_endpoint") or "").strip()
APPLY_INTRO = cfg.get("apply_intro") or "Thinking of joining us? Tell us a little about yourself and an officer will reach out to you on Discord."
apply_opts = "".join(f"<option value='{E_(g['name'])}'>{E_(g['name'])}</option>" for g in guilds)
apply_req = {g["name"]: g["requirements"] for g in guilds if (g.get("requirements") or "").strip()}
apply_sec = f"""<section class=sec id=apply>
  <h2 class=title>Apply Now</h2><p class=sub>{E_(APPLY_INTRO)}</p>
  <form id=appform class=appform novalidate>
    <label>Which guild would you like to join? *
      <select name=guild required><option value="">Choose a guild...</option>{apply_opts}</select></label>
    <p class=appreq id=appreq hidden></p>
    <label>In-game name *<input name=ign maxlength=24 required autocomplete=off></label>
    <div class=row2>
      <label>Class<input name=cls maxlength=40 autocomplete=off></label>
      <label>Level<input name=level maxlength=3 inputmode=numeric autocomplete=off></label>
      <label>Combat Power<input name=cp maxlength=24 placeholder="e.g. 12AA 300T" autocomplete=off></label>
    </div>
    <label>Your Discord username (so we can contact you) *<input name=discord maxlength=40 required autocomplete=off></label>
    <label>Time zone and when you usually play<input name=tz maxlength=60 autocomplete=off></label>
    <label>Why do you want to join us? *<textarea name=reason maxlength=1000 rows=5 required></textarea></label>
    <label>Anything else we should know?<textarea name=extra maxlength=500 rows=3></textarea></label>
    <div class=hp aria-hidden=true><label>Leave this empty<input name=website tabindex=-1 autocomplete=off></label></div>
    <button type=submit id=appbtn>Send application</button>
    <p id=appmsg role=status></p>
    <p class=appnote>We only use what you write here to review your application. Fields marked * are required.</p>
  </form>
</section>"""
parts = [build_guild(g) for g in guilds]
first = parts[0]

nav = ""
for g, p in zip(guilds, parts):
    nav += p["nav"]
nav += "<div class=grp>Site</div><a class=cta href='#apply' data-s=apply>Apply Now</a><a href='#about' data-s=about>About &amp; Credits</a>"

THEME_KEYS = {"bg", "bg1", "bg2", "bg3", "glow-rgb", "aside1", "aside2", "hover", "hover2", "active", "soft", "soft2",
              "wood", "wood2", "line", "gold", "gold2", "maple", "ink", "muted", "lav"}
themes = ""
for g_ in guilds:
    th_ = g_.get("theme") or {}
    decl = [f"--{k}:{v}" for k, v in th_.items() if k in THEME_KEYS and isinstance(v, str) and re.fullmatch(r"[#a-zA-Z0-9(),.%\s/-]+", v)]
    gh = th_.get("gold", "")
    if re.fullmatch(r"#[0-9a-fA-F]{6}", gh):
        decl.append("--gold-rgb:" + ",".join(str(int(gh[i:i + 2], 16)) for i in (1, 3, 5)))
    if decl:
        themes += f'html[data-guild="{g_["key"]}"]{{{";".join(decl)}}}\n'


def js_json(o):
    return json.dumps(o).replace("</", "<\\/")

page = TEMPLATE
for tok, val in {
    "__TITLE__": E_(" & ".join(g["name"] for g in guilds)),
    "__FONTFACES__": fontfaces,
    "__THEMES__": themes,
    "__BRAND__": E_(guilds[0]["name"]),
    "__LOGO__": logo_html.replace("{}", E_(guilds[0]["name"])),
    "__BRANDCLS__": " haslogo" if logo_html else "",
    "__H1ATTR__": " class=sr" if logo_html else "",
    "__HEAD_EXTRA__": head_extra.replace("{}", E_(" & ".join(g["name"] for g in guilds))),
    "__BRANDSUB__": E_(f"{guilds[0]['server_label']} · {first['count']} members"),
    "__NAV__": nav,
    "__UPDATED__": E_(first["updated"] or "-"),
    "__SECTIONS__": "\n".join(p["sections"] for p in parts) + "\n" + apply_sec,
    "__APPLYEP__": js_json(APPLY_EP),
    "__APPLYREQ__": js_json(apply_req),
    "__HISTORY__": (f"<p>{E_(cfg['server_history'])}</p>" if cfg.get("server_history") else ""),
    "__NAMES__": E_(" and ".join(g["name"] for g in guilds)),
    "__SOURCES__": ", ".join(f'<a href="{E_(p["source"])}">{E_(g["name"])} on MapleIdle.gg</a>' for g, p in zip(guilds, parts)),
    "__ADMLINKS__": " &middot; " + " &middot; ".join(
        ['<a href="#" data-rf="all">Refresh all</a>'] + [f'<a href="#" data-rf="{E_(g["key"])}">Refresh {E_(g["name"])}</a>' for g in guilds]),
    "__REFRESHURL__": json.dumps(first["source"] + "#omakase-refresh"),
    "__FASHION__": js_json({g["key"]: p["fashion"] for g, p in zip(guilds, parts)}),
    "__SCORES__": js_json({g["key"]: p["scores"] for g, p in zip(guilds, parts)}),
}.items():
    page = page.replace(tok, val)
os.makedirs("docs", exist_ok=True)
open("docs/index.html", "w", encoding="utf-8").write(page)
print("built docs/index.html for: " + ", ".join(g["name"] for g in guilds))

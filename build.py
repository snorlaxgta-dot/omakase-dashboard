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
html[data-guild="purify"] .top2 td:first-child{color:#7f8795} html[data-guild="purify"] .top3 td:first-child{color:#a8571c}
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
html[data-guild="purify"] .pos{color:#16703a;font-weight:600} html[data-guild="purify"] .neg{color:#b3261e;font-weight:600}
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
__THEMES__
__BRANDCSS__
#intro{position:fixed;inset:0;z-index:100;background:#0b0e2b;overflow:hidden;cursor:pointer;animation:in-out .9s ease 5.6s forwards}
#intro svg{position:absolute;inset:0;width:100%;height:100%;display:block}
@keyframes in-out{to{opacity:0;visibility:hidden}}
@keyframes in-fade{to{opacity:1}}
.in-cam{transform-box:view-box;transform-origin:800px 610px;animation:in-zoom 2.5s cubic-bezier(.55,0,.9,.4) 3.1s forwards}
@keyframes in-zoom{to{transform:scale(7.5)}}
.in-pl>g{animation:in-pl 1.5s cubic-bezier(.6,0,.3,1) 1.9s forwards}
.in-pr>g{animation:in-pr 1.5s cubic-bezier(.6,0,.3,1) 1.9s forwards}
@keyframes in-pl{to{transform:translateX(-165px)}}
@keyframes in-pr{to{transform:translateX(165px)}}
.in-nl,.in-nr{transform-box:fill-box;transform-origin:50% 0}
.in-nl{animation:in-nl 1.1s cubic-bezier(.5,0,.3,1) 1.5s forwards}
.in-nr{animation:in-nr 1.1s cubic-bezier(.5,0,.3,1) 1.5s forwards}
@keyframes in-nl{to{transform:translateX(-96px) rotate(-16deg)}}
@keyframes in-nr{to{transform:translateX(96px) rotate(16deg)}}
.in-sw{transform-box:fill-box;transform-origin:50% 0;animation:in-sway 2.8s ease-in-out infinite alternate}
@keyframes in-sway{from{transform:rotate(-1.8deg)}to{transform:rotate(1.8deg)}}
.in-spill,.in-bloom{opacity:0}
.in-spill{animation:in-fade 1.2s ease 2.1s forwards}
.in-bloom{animation:in-fade 1.6s ease 2.3s forwards}
.in-glow{animation:in-pulse 2.4s ease-in-out infinite alternate}
@keyframes in-pulse{from{opacity:.6}to{opacity:1}}
.in-tw{animation:in-pulse 2.2s ease-in-out infinite alternate}
.in-sp{opacity:0;animation:in-rise 6s linear infinite}
@keyframes in-rise{0%{transform:translateY(0);opacity:0}15%{opacity:.9}100%{transform:translateY(-240px);opacity:0}}
.in-bob{animation:in-bob 1s ease-in-out infinite alternate}
@keyframes in-bob{to{transform:translateY(-6px)}}
.in-steam{animation:in-steam 3s ease-in-out infinite}
@keyframes in-steam{0%,100%{opacity:.2;transform:translateY(6px)}50%{opacity:.7;transform:translateY(-4px)}}
.in-wash{opacity:0;fill:var(--bg,#1b0f08);animation:in-fade 1s ease 4.5s forwards}
.in-cap{position:absolute;left:0;right:0;bottom:3.5%;text-align:center;font:400 clamp(30px,6vw,66px)/1.1 "Honey Mushroom",system-ui,sans-serif;color:#ffe9b0;text-shadow:0 2px 0 #5a2c0a,0 0 26px #ff9d3d;opacity:0;pointer-events:none;animation:in-cap 2.6s ease 2.2s forwards}
@keyframes in-cap{0%{opacity:0;transform:translateY(12px)}22%,72%{opacity:1;transform:none}100%{opacity:0}}
.in-skip{position:absolute;top:max(14px,env(safe-area-inset-top,0px));right:max(14px,env(safe-area-inset-right,0px));z-index:2;background:#0008;color:#fff;border:1px solid #fff6;border-radius:999px;padding:6px 16px;font:600 13px system-ui,sans-serif;cursor:pointer}
.in-skip:hover{background:#000b}
#mush{position:fixed;left:0;top:0;z-index:45;width:72px;height:82px;cursor:default;touch-action:manipulation;will-change:transform;user-select:none;-webkit-user-select:none}
#mush img{display:block;width:100%;height:100%;pointer-events:none}
#mushsay{position:absolute;bottom:100%;left:50%;transform:translateX(-50%) scale(.6);white-space:nowrap;background:#fff;color:#2b1a05;border:2px solid #2b1a05;border-radius:10px;padding:2px 8px;font:700 12px/1.3 system-ui,sans-serif;opacity:0;transition:opacity .15s,transform .15s;pointer-events:none}
#mushsay.on{opacity:1;transform:translateX(-50%) scale(1)}
@media (max-width:700px){#mush{width:56px;height:64px}}
@media print{#mush{display:none}}
__ARCADECSS__</style>
<div id=intro aria-hidden="true">
<svg viewBox="0 0 1600 900" preserveAspectRatio="xMidYMid slice" xmlns="http://www.w3.org/2000/svg">
<defs>
<linearGradient id="in-sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0b0e2b"/><stop offset=".5" stop-color="#2b2159"/><stop offset=".82" stop-color="#8a4a62"/><stop offset="1" stop-color="#e08a5a"/></linearGradient>
<linearGradient id="in-warm" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffe9a8"/><stop offset=".55" stop-color="#ffc063"/><stop offset="1" stop-color="#e8873a"/></linearGradient>
<linearGradient id="in-wood" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#43271a"/><stop offset="1" stop-color="#25150c"/></linearGradient>
<linearGradient id="in-roof" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a3b57"/><stop offset="1" stop-color="#18233a"/></linearGradient>
<linearGradient id="in-spill" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffcf7a" stop-opacity=".85"/><stop offset="1" stop-color="#ff9d3d" stop-opacity="0"/></linearGradient>
<radialGradient id="in-glow"><stop offset="0" stop-color="#ffd27a" stop-opacity=".95"/><stop offset=".45" stop-color="#ff9d3d" stop-opacity=".35"/><stop offset="1" stop-color="#ff9d3d" stop-opacity="0"/></radialGradient>
<radialGradient id="in-moon"><stop offset="0" stop-color="#fff6d8" stop-opacity=".9"/><stop offset=".3" stop-color="#fff6d8" stop-opacity=".35"/><stop offset="1" stop-color="#fff6d8" stop-opacity="0"/></radialGradient>
<clipPath id="in-door"><rect x="640" y="440" width="320" height="350"/></clipPath>
</defs>
<g class="in-cam">
<rect width="1600" height="900" fill="url(#in-sky)"/>
<circle cx="1260" cy="150" r="170" fill="url(#in-moon)"/><circle cx="1260" cy="150" r="42" fill="#fff3d0"/>
<g fill="#fff">
<circle class="in-tw" cx="140" cy="90" r="2.4"/><circle class="in-tw" style="animation-delay:.6s" cx="330" cy="170" r="1.8"/><circle class="in-tw" style="animation-delay:1.1s" cx="520" cy="70" r="2.2"/><circle class="in-tw" style="animation-delay:.3s" cx="760" cy="130" r="1.8"/><circle class="in-tw" style="animation-delay:1.7s" cx="980" cy="60" r="2.4"/><circle class="in-tw" style="animation-delay:.9s" cx="1120" cy="190" r="1.8"/><circle class="in-tw" style="animation-delay:1.4s" cx="1450" cy="80" r="2.2"/><circle class="in-tw" style="animation-delay:.2s" cx="60" cy="230" r="1.8"/><circle class="in-tw" style="animation-delay:1.9s" cx="1540" cy="240" r="2"/>
</g>
<path d="M0 780 V560 H90 V500 H200 V590 H300 V520 H340 V780Z" fill="#141436"/>
<path d="M1260 780 V540 H1340 V470 H1450 V560 H1520 V510 H1600 V780Z" fill="#141436"/>
<g fill="#ffcf7a" opacity=".85"><rect x="110" y="520" width="14" height="18"/><rect x="150" y="520" width="14" height="18"/><rect x="220" y="610" width="14" height="18"/><rect x="1360" y="490" width="14" height="18"/><rect x="1400" y="490" width="14" height="18"/><rect x="1540" y="530" width="14" height="18"/></g>
<rect y="770" width="1600" height="130" fill="#171329"/>
<ellipse cx="800" cy="830" rx="520" ry="46" fill="url(#in-glow)" opacity=".55"/>
<!-- shop front -->
<rect x="330" y="250" width="940" height="530" fill="url(#in-wood)"/>
<g stroke="#1b0f09" stroke-width="3" opacity=".55"><path d="M410 330V780M490 330V780M570 330V780M1030 330V780M1110 330V780M1190 330V780"/></g>
<path d="M250 280 Q800 140 1350 280 L1310 342 L290 342Z" fill="url(#in-roof)"/>
<g stroke="#0f1829" stroke-width="3" opacity=".7" fill="none"><path d="M300 300 Q800 175 1300 300M330 322 Q800 205 1270 322"/><path d="M520 258V340M680 232V340M800 224V340M920 232V340M1080 258V340"/></g>
<rect x="610" y="352" width="380" height="64" rx="8" fill="#2a170d" stroke="#d9a441" stroke-width="3"/>
<text x="800" y="397" text-anchor="middle" font-family="'Honey Mushroom',Georgia,serif" font-size="40" letter-spacing="8" fill="#f5c96a">OMAKASE</text>
<!-- street lanterns -->
<g>
<line x1="500" y1="342" x2="500" y2="448" stroke="#2a170d" stroke-width="4"/><circle class="in-glow" cx="500" cy="490" r="130" fill="url(#in-glow)"/>
<ellipse cx="500" cy="490" rx="36" ry="46" fill="#d6372b"/><rect x="480" y="440" width="40" height="8" fill="#2a170d"/><rect x="480" y="532" width="40" height="8" fill="#2a170d"/><path d="M470 490H530M476 468H524M476 512H524" stroke="#8f1d17" stroke-width="2"/>
<line x1="1100" y1="342" x2="1100" y2="448" stroke="#2a170d" stroke-width="4"/><circle class="in-glow" style="animation-delay:.8s" cx="1100" cy="490" r="130" fill="url(#in-glow)"/>
<ellipse cx="1100" cy="490" rx="36" ry="46" fill="#d6372b"/><rect x="1080" y="440" width="40" height="8" fill="#2a170d"/><rect x="1080" y="532" width="40" height="8" fill="#2a170d"/><path d="M1070 490H1130M1076 468H1124M1076 512H1124" stroke="#8f1d17" stroke-width="2"/>
</g>
<!-- doorway -->
<rect x="626" y="428" width="348" height="366" fill="#1a0f08" stroke="#c18a3a" stroke-width="4"/>
<rect x="640" y="440" width="320" height="350" fill="url(#in-warm)"/>
<g clip-path="url(#in-door)">
<g stroke="#a8652a" stroke-width="5" opacity=".7"><path d="M640 520H960M640 585H960"/></g>
<g fill="#7a3f1d" opacity=".8"><rect x="660" y="490" width="14" height="30" rx="4"/><rect x="684" y="496" width="12" height="24" rx="4"/><rect x="706" y="486" width="14" height="34" rx="4"/><rect x="880" y="494" width="14" height="26" rx="4"/><rect x="904" y="486" width="14" height="34" rx="4"/><rect x="928" y="496" width="12" height="24" rx="4"/></g>
<circle cx="700" cy="470" r="18" fill="#e5412f"/><circle cx="900" cy="470" r="18" fill="#e5412f"/>
<rect x="640" y="700" width="320" height="90" fill="#7a4a26"/><rect x="640" y="694" width="320" height="14" fill="#d39a55"/>
<g class="in-steam" fill="none" stroke="#fff6dc" stroke-width="5" stroke-linecap="round" opacity=".6"><path d="M740 668q-10-18 0-34t0-30"/><path d="M860 668q10-18 0-34t0-30"/></g>
<g transform="translate(800 672)"><g class="in-bob">
<ellipse cx="0" cy="6" rx="30" ry="25" fill="#fff4d6"/>
<path d="M-44 -4Q-44 -46 0 -50Q44 -46 44 -4Z" fill="#f08a2e"/>
<circle cx="-20" cy="-28" r="7" fill="#ffd24a"/><circle cx="10" cy="-35" r="8" fill="#ffd24a"/><circle cx="29" cy="-18" r="5" fill="#ffd24a"/>
<circle cx="-10" cy="8" r="3.4" fill="#3a1408"/><circle cx="10" cy="8" r="3.4" fill="#3a1408"/><path d="M-6 16q6 8 12 0z" fill="#c9372b"/>
<rect x="-17" y="-70" width="34" height="22" rx="6" fill="#fff"/><ellipse cx="0" cy="-70" rx="22" ry="11" fill="#fff"/>
</g></g>
<ellipse cx="716" cy="700" rx="26" ry="7" fill="#fff6dc"/><ellipse cx="884" cy="700" rx="26" ry="7" fill="#fff6dc"/>
<g class="in-pl"><g>
<rect x="640" y="440" width="161" height="350" fill="#f6e8c3"/>
<path d="M640 440H801V790H640ZM720 440V790M640 557H801M640 673H801" fill="none" stroke="#5a351c" stroke-width="6"/>
</g></g>
<g class="in-pr"><g>
<rect x="799" y="440" width="161" height="350" fill="#f6e8c3"/>
<path d="M799 440H960V790H799ZM880 440V790M799 557H960M799 673H960" fill="none" stroke="#5a351c" stroke-width="6"/>
</g></g>
</g>
<rect x="628" y="430" width="344" height="12" fill="#4b2c16"/>
<!-- noren curtain -->
<g class="in-nl"><g class="in-sw"><rect x="644" y="440" width="74" height="168" rx="4" fill="#1d3a63"/><circle cx="681" cy="520" r="17" fill="none" stroke="#f2e6c4" stroke-width="4"/></g><g class="in-sw" style="animation-delay:.4s"><rect x="722" y="440" width="74" height="168" rx="4" fill="#244a7c"/><path d="M742 500l17 36 17-36" fill="none" stroke="#f2e6c4" stroke-width="4"/></g></g>
<g class="in-nr"><g class="in-sw" style="animation-delay:.2s"><rect x="804" y="440" width="74" height="168" rx="4" fill="#244a7c"/><path d="M824 500l17 36 17-36" fill="none" stroke="#f2e6c4" stroke-width="4"/></g><g class="in-sw" style="animation-delay:.7s"><rect x="882" y="440" width="74" height="168" rx="4" fill="#1d3a63"/><circle cx="919" cy="520" r="17" fill="none" stroke="#f2e6c4" stroke-width="4"/></g></g>
<polygon class="in-spill" points="640,790 960,790 1230,900 370,900" fill="url(#in-spill)"/>
<circle class="in-bloom" cx="800" cy="610" r="300" fill="url(#in-glow)"/>
<g fill="#ffd98a"><circle class="in-sp" cx="380" cy="820" r="3"/><circle class="in-sp" style="animation-delay:1.6s" cx="560" cy="850" r="2.4"/><circle class="in-sp" style="animation-delay:3.1s" cx="1010" cy="840" r="3"/><circle class="in-sp" style="animation-delay:.9s" cx="1190" cy="830" r="2.4"/><circle class="in-sp" style="animation-delay:2.3s" cx="800" cy="860" r="2.6"/></g>
</g>
<rect class="in-wash" width="1600" height="900"/>
</svg>
<div class="in-cap">Irasshaimase!</div>
<button type="button" class="in-skip">Skip</button>
</div>
<script>
(function(){
  var el=document.getElementById('intro');if(!el)return;
  var seen='';try{seen=sessionStorage.getItem('introSeen')}catch(e){}
  var h=location.hash;
  if(seen||matchMedia('(prefers-reduced-motion: reduce)').matches||(h&&!/^#(home)?$/.test(h))){el.remove();return}
  var done=function(){try{sessionStorage.setItem('introSeen','1')}catch(e){}if(el.parentNode)el.remove()};
  el.addEventListener('animationend',function(e){if(e.target===el&&e.animationName==='in-out')done()});
  el.addEventListener('click',done);
  setTimeout(done,8000);
})();
</script>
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
<div id=mush aria-hidden="true"><span id=mushsay></span><img src="__MUSHGIF__" alt="" width=72 height=82 draggable=false></div>
<script>
(function(){
  const el=document.getElementById('mush'),say=document.getElementById('mushsay');
  if(!el||matchMedia('(prefers-reduced-motion: reduce)').matches){if(el)el.remove();return}
  const W=()=>el.offsetWidth||72,H=()=>el.offsetHeight||82;
  let x=innerWidth-W()-24,y=innerHeight-H()-16,dodges=0,sayT=0,lastDodge=0;
  const lines=['Nope!','Too slow!','Missed me!','Hehe','Not today','Over here!','Boop? No.','Catch me!'];
  const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
  function put(nx,ny,ms,flip){
    x=clamp(nx,6,innerWidth-W()-6);y=clamp(ny,6,innerHeight-H()-6);
    el.style.transition='transform '+ms+'ms cubic-bezier(.3,1.6,.5,1)';
    el.style.transform='translate('+x+'px,'+y+'px)';
    if(flip!==undefined)el.firstElementChild.style.transform=flip?'scaleX(-1)':'';
  }
  function talk(t){say.textContent=t;say.classList.add('on');clearTimeout(sayT);sayT=setTimeout(()=>say.classList.remove('on'),900)}
  function dodge(cx,cy){
    const now=Date.now();if(now-lastDodge<120)return;lastDodge=now;dodges++;
    let nx,ny,tries=0;
    do{nx=Math.random()*(innerWidth-W()-12)+6;ny=Math.random()*(innerHeight-H()-12)+6;tries++}
    while(tries<12&&Math.hypot(nx+W()/2-cx,ny+H()/2-cy)<Math.min(320,innerWidth/2));
    // every few dodges it sneaks right back next to the cursor, just to be irritating
    if(dodges%6===0){nx=cx+(Math.random()<.5?-1:1)*(90+Math.random()*40);ny=cy-30}
    put(nx,ny,dodges%3===0?140:220,nx<x);
    if(dodges%2===1||dodges%6===0)talk(lines[Math.floor(Math.random()*lines.length)]);
  }
  addEventListener('pointermove',e=>{
    const r=el.getBoundingClientRect();
    if(Math.hypot(e.clientX-(r.left+r.width/2),e.clientY-(r.top+r.height/2))<Math.max(90,r.width*1.2))dodge(e.clientX,e.clientY);
  },{passive:true});
  el.addEventListener('pointerdown',e=>{e.preventDefault();dodge(e.clientX,e.clientY)});
  // when left alone it wanders around with small hops
  setInterval(()=>{if(document.hidden||Date.now()-lastDodge<2500)return;
    put(x+(Math.random()-.5)*340,y+(Math.random()-.5)*220,700,Math.random()<.5)},4500);
  addEventListener('resize',()=>put(x,y,0));
  put(x,y,0);
})();
</script>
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
</script>
<script>
__ARCADEJS__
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
def guild_logo(g, i):   # docs/<key>-logo.png ; the first guild also falls back to omakase-logo.png
    f = f"{g['key']}-logo.png"
    return f if has(f) else (LOGO if i == 0 and has(LOGO) else "")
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
nav += ("<div class=grp>Just for fun</div><a href='#games' data-s=games>Sushi Arcade</a><a href='#chef' data-s=chef>Compliments to the Chef</a>"
            "<a href='#wheel' data-s=wheel>Giveaway Wheel</a>"
            "<div class=grp>Site</div><a class=cta href='#apply' data-s=apply>Apply Now</a><a href='#about' data-s=about>About &amp; Credits</a>")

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

ARCADE_CSS = r'''/* ===== Sushi arcade + Compliments to the Chef ===== */
.gm-tabs{display:flex;flex-wrap:wrap;gap:8px;margin:14px 0 18px}
.gm-tab{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:999px;padding:8px 16px;cursor:pointer;white-space:nowrap}
.gm-tab:hover{background:var(--hover2)}
.gm-tab[aria-selected=true]{border-color:var(--gold);color:var(--gold);background:var(--active);font-weight:700}
.gm-panel[hidden]{display:none}
.gm-bar{display:flex;flex-wrap:wrap;gap:12px 18px;align-items:flex-end;margin:0 0 14px}
.gm-field{display:grid;gap:5px}
.gm-field[hidden]{display:none}
.gm-lab{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}
.gm-seg{display:inline-flex;border:1px solid var(--line);border-radius:10px;overflow:hidden;background:var(--wood2)}
.gm-seg button{font:inherit;font-size:14px;color:var(--ink);background:none;border:0;padding:8px 14px;cursor:pointer}
.gm-seg button+button{border-left:1px solid var(--line)}
.gm-seg button:hover{background:var(--hover2)}
.gm-seg button[aria-pressed=true]{background:var(--active);color:var(--gold);font-weight:700}
.gm-btn{font:inherit;font-size:14px;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:10px;padding:8px 14px;cursor:pointer}
.gm-btn:hover{border-color:var(--gold);color:var(--gold)}
.gm-btn.pri{background:linear-gradient(var(--gold),var(--gold2));color:#1a1008;border-color:transparent;font-weight:700}
.gm-btn.pri:hover{color:#1a1008;filter:brightness(1.08)}
.gm-btn:disabled{opacity:.45;cursor:not-allowed}
.gm-btn[hidden]{display:none}

.gm-chips{display:flex;gap:10px;flex-wrap:wrap;margin:6px 0 10px}
.gm-chip{display:flex;align-items:center;gap:10px;padding:6px 16px 6px 8px;border:1px solid var(--line);border-radius:14px;background:var(--wood2);transition:border-color .15s,background .15s,box-shadow .15s}
.gm-chip .gm-ic{width:36px;height:36px;flex:none}
.gm-chip b{font-weight:700;display:block;line-height:1.2}
.gm-chip i{font-style:normal;color:var(--muted);font-size:12px;display:block;line-height:1.2}
.gm-chip.on{border-color:var(--gold);box-shadow:0 0 0 2px rgba(var(--gold-rgb),.25);background:var(--active)}
.gm-chip.won{border-color:var(--gold);background:linear-gradient(var(--active),var(--wood2))}
.gm-msg{min-height:1.7em;margin:2px 0 12px;font-size:16px;color:var(--ink)}
.gm-msg.good{color:#7fd99a} .gm-msg.bad{color:#ff8a7a}
.gm-tally{color:var(--muted);font-size:13px;margin:12px 0 0}
.gm-note{color:var(--muted);font-size:12px;max-width:640px;margin:8px 0 0}
.gm-ic{display:block}

/* tic-tac-toe */
.gm-ttt{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;width:min(100%,380px);padding:14px;border-radius:20px;background:linear-gradient(135deg,#5a3a1f,#3a2412);border:2px solid var(--gold2);box-shadow:0 14px 40px #000a}
.gm-cell{position:relative;aspect-ratio:1;border:0;border-radius:14px;background:radial-gradient(circle at 50% 30%,#3d211a,#1a0d09);box-shadow:inset 0 0 0 1px #ffffff14,inset 0 -6px 12px #0006;cursor:pointer;padding:0}
.gm-cell:disabled{cursor:default}
.gm-cell:not(:disabled):hover{box-shadow:inset 0 0 0 2px var(--gold2),inset 0 -6px 12px #0006}
.gm-cell .gm-ghost,.gm-cell .gm-piece{position:absolute;inset:11%;pointer-events:none}
.gm-cell .gm-ghost{opacity:0;transition:opacity .12s}
.gm-cell:not(:disabled):hover .gm-ghost,.gm-cell:not(:disabled):focus-visible .gm-ghost{opacity:.3}
.gm-cell svg{width:100%;height:100%;display:block}
.gm-piece.pop{animation:gm-pop .3s cubic-bezier(.2,1.4,.4,1)}
@keyframes gm-pop{from{transform:scale(.3) rotate(-14deg);opacity:0}to{transform:none;opacity:1}}
.gm-cell.win{box-shadow:0 0 0 2px var(--gold),0 0 22px rgba(var(--gold-rgb),.55),inset 0 0 0 1px #ffffff22;animation:gm-glow .9s ease-in-out infinite alternate}
@keyframes gm-glow{from{filter:brightness(1)}to{filter:brightness(1.3)}}

/* gomoku */
.gm-gomoku{display:block;width:min(100%,640px);height:auto;border-radius:18px;box-shadow:0 14px 40px #000a,0 0 0 3px var(--gold2);touch-action:manipulation;cursor:pointer;user-select:none;-webkit-user-select:none;-webkit-tap-highlight-color:transparent}
.gm-gomoku[data-off="1"]{cursor:default}
.gm-gomoku:focus-visible{outline:2px solid var(--gold);outline-offset:5px}
.gm-winring{animation:gm-glow .9s ease-in-out infinite alternate}

/* online box */
.gm-online{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;padding:12px 14px;margin:0 0 14px;border:1px solid var(--line);border-radius:12px;background:var(--wood2);max-width:720px}
.gm-online[hidden],.gm-online [hidden]{display:none}
.gm-grp{display:flex;flex-wrap:wrap;gap:10px 12px;align-items:center;width:100%}
.gm-or{color:var(--muted);font-size:14px}
.gm-code{font:700 18px/1 ui-monospace,Consolas,monospace;letter-spacing:.25em;text-transform:uppercase;width:9.5ch;text-align:center;color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:9px 6px}
.gm-room{font:700 24px/1 ui-monospace,Consolas,monospace;letter-spacing:.25em;color:var(--gold)}
.gm-link{flex:1 1 220px;min-width:0;font:inherit;font-size:13px;color:var(--muted);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 10px}

/* mini games */
.gm-stats{display:flex;gap:6px 22px;flex-wrap:wrap;margin:0 0 12px;color:var(--muted);font-size:14px}
.gm-stats b{color:var(--gold);font:400 22px var(--serif);margin-left:4px}
.gm-mem{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;width:min(100%,400px)}
.gm-card{aspect-ratio:1;perspective:600px;border:0;background:none;padding:0;cursor:pointer}
.gm-in{position:relative;display:block;width:100%;height:100%;transform-style:preserve-3d;transition:transform .35s}
.gm-card.up .gm-in{transform:rotateY(180deg)}
.gm-face{position:absolute;inset:0;display:grid;place-items:center;border-radius:14px;backface-visibility:hidden;-webkit-backface-visibility:hidden}
.gm-face.f{background:radial-gradient(circle at 50% 30%,#4a2c1c,#24140d);box-shadow:inset 0 0 0 1px #ffffff1a;color:var(--gold2);font:400 clamp(20px,5vw,30px) var(--display)}
.gm-face.b{transform:rotateY(180deg);background:radial-gradient(circle at 50% 30%,#fff8ea,#e8dbbd);font-size:clamp(28px,8vw,46px);line-height:1}
.gm-card.done .gm-face.b{box-shadow:0 0 0 3px var(--gold)}
.gm-card:focus-visible{outline:2px solid var(--gold);outline-offset:3px;border-radius:14px}
.gm-snake{display:block;width:min(100%,360px);height:auto;aspect-ratio:1;border-radius:14px;border:2px solid var(--gold2);background:#0f1510;touch-action:none}
.gm-pad{display:grid;grid-template-columns:repeat(3,56px);grid-template-rows:repeat(2,52px);gap:6px;margin:14px 0 0;justify-content:start}
.gm-pad button{font:inherit;font-size:20px;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:12px;cursor:pointer;touch-action:manipulation}
.gm-pad button:active{background:var(--active)}
.gm-pad .u{grid-column:2;grid-row:1} .gm-pad .l{grid-column:1;grid-row:2} .gm-pad .d{grid-column:2;grid-row:2} .gm-pad .r{grid-column:3;grid-row:2}
.gm-holes{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;width:min(100%,360px)}
.gm-hole{position:relative;aspect-ratio:1;border-radius:50%;border:3px solid #4a2c1a;background:radial-gradient(circle at 50% 62%,#050302 35%,#2b1a12);cursor:pointer;padding:0;overflow:hidden;font-size:clamp(30px,9vw,50px);line-height:1;touch-action:manipulation}
.gm-hole span{position:absolute;inset:0;display:grid;place-items:center;animation:gm-up .16s ease-out}
@keyframes gm-up{from{transform:translateY(60%) scale(.6);opacity:0}to{transform:none;opacity:1}}
.gm-hole.hit span{animation:gm-hit .25s ease-out forwards}
@keyframes gm-hit{to{transform:scale(1.5);opacity:0}}
.gm-hole.bad{border-color:#ff8a7a}

/* Compliments to the Chef */
.rv-top{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:18px;margin:16px 0 26px;align-items:start}
.rv-card{background:linear-gradient(var(--wood),var(--wood2));border:1px solid var(--line);border-radius:16px;padding:18px 20px;box-shadow:inset 0 1px 0 #ffffff14}
.rv-card h3{margin:0 0 12px;font:400 20px var(--display);letter-spacing:.06em;color:var(--gold)}
.rv-sum{display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px 24px;align-items:center}
.rv-big{font:400 64px/1 var(--serif);color:var(--gold);text-align:center}
.rv-count{color:var(--muted);font-size:13px;text-align:center;margin-top:4px}
.rv-stars{display:inline-flex;gap:2px;vertical-align:middle}
.rv-stars svg{width:20px;height:20px;display:block}
.rv-sumL{display:grid;justify-items:center}
.rv-bars{display:grid;gap:5px}
.rv-bar{display:grid;grid-template-columns:12px minmax(0,1fr) 26px;gap:8px;align-items:center;font-size:13px;color:var(--muted)}
.rv-bar i{display:block;height:8px;border-radius:4px;background:var(--soft2);overflow:hidden}
.rv-bar i u{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,var(--gold2),var(--gold));text-decoration:none}
.rv-bar span:last-child{text-align:right}
.rv-form{display:grid;gap:12px}
.rv-row{display:grid;grid-template-columns:44px minmax(0,1fr);gap:12px;align-items:center}
.rv-form input[type=text],.rv-form textarea{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:8px;padding:10px 12px;width:100%;min-width:0}
.rv-form textarea{resize:vertical;min-height:96px}
.rv-form input:focus,.rv-form textarea:focus{outline:2px solid var(--gold);outline-offset:1px}
.rv-pick{display:flex;gap:4px;align-items:center}
.rv-pick button{background:none;border:0;padding:2px;cursor:pointer;line-height:0;border-radius:6px}
.rv-pick button:focus-visible{outline:2px solid var(--gold)}
.rv-pick svg{width:34px;height:34px;display:block;transition:transform .1s}
.rv-pick button:hover svg{transform:scale(1.12)}
.rv-pick-l{color:var(--muted);font-size:14px;margin-left:8px;min-width:6.5em}
.rv-foot{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center}
.rv-foot .gm-btn{margin-left:auto}
.rv-cnt{color:var(--muted);font-size:12px}
.rv-msg{margin:0;min-height:1.3em;font-size:14px} .rv-msg.good{color:#7fd99a} .rv-msg.bad{color:#ff8a7a}
.rv-av{width:44px;height:44px;border-radius:50%;display:grid;place-items:center;font:700 19px/1 Nunito,system-ui,sans-serif;color:#fff;flex:none;text-transform:uppercase}
.rv-head{display:flex;flex-wrap:wrap;gap:10px 16px;align-items:center;margin:0 0 12px}
.rv-head h3{margin:0;font:400 22px var(--display);letter-spacing:.06em;color:var(--gold)}
.rv-head select{font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:8px;padding:7px 10px;margin-left:auto}
.rv-list{display:grid;gap:12px;max-width:820px}
.rv-item{display:grid;grid-template-columns:44px minmax(0,1fr);gap:14px;padding:16px 18px;background:linear-gradient(var(--wood),var(--wood2));border:1px solid var(--line);border-radius:14px}
.rv-by{display:flex;flex-wrap:wrap;gap:2px 10px;align-items:baseline}
.rv-by b{font-weight:700}
.rv-by span{color:var(--muted);font-size:13px}
.rv-line{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;margin:2px 0 6px}
.rv-line .rv-stars svg{width:16px;height:16px}
.rv-line time{color:var(--muted);font-size:13px}
.rv-text{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
.rv-you{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--gold);border:1px solid var(--gold2);border-radius:999px;padding:1px 8px}
.rv-del{background:none;border:0;color:var(--muted);font:inherit;font-size:13px;cursor:pointer;padding:0;text-decoration:underline;margin-top:6px}
.rv-del:hover{color:#ff8a7a}
.rv-empty{color:var(--muted);padding:18px 4px}
.rv-more{margin-top:14px}
@media (max-width:820px){
  .rv-top{grid-template-columns:1fr}
  .rv-big{font-size:52px}
  .gm-seg button{padding:8px 11px}
  .rv-pick svg{width:38px;height:38px}
}
@media (prefers-reduced-motion:reduce){
  .gm-piece.pop,.gm-cell.win,.gm-winring,.gm-hole span,.gm-in{animation:none;transition:none}
}

/* Giveaway wheel */
.wh-grid{display:grid;grid-template-columns:minmax(0,560px) minmax(0,1fr);gap:26px;align-items:start;margin-top:14px}
.wh-stage{display:grid;gap:14px;justify-items:center}
.wh-wrap{position:relative;width:100%;max-width:560px}
.wh-canvas{display:block;width:100%;height:auto;aspect-ratio:1;cursor:pointer;filter:drop-shadow(0 14px 30px #000a)}
.wh-ptr{position:absolute;left:50%;top:-6px;width:0;height:0;transform:translateX(-50%);border-left:17px solid transparent;border-right:17px solid transparent;border-top:36px solid #e8603f;filter:drop-shadow(0 3px 3px #000a);z-index:2}
.wh-spin{font-size:22px;letter-spacing:.2em;padding:12px 44px;border-radius:999px}
.wh-result{min-height:76px;width:100%;max-width:560px;text-align:center;color:var(--muted);display:grid;align-content:center;gap:2px;padding:10px;border:1px dashed var(--line);border-radius:14px}
.wh-result b{font:400 34px/1.15 var(--display);color:var(--gold);overflow-wrap:anywhere}
.wh-result small{font-size:12px;letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
.wh-result.won{border:1px solid var(--gold);background:linear-gradient(var(--active),var(--wood2));animation:gm-pop .4s cubic-bezier(.2,1.4,.4,1)}
.wh-side{display:grid;gap:12px;min-width:0}
.wh-add{display:flex;gap:8px}
.wh-in{flex:1;min-width:0;font:inherit;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:10px;padding:9px 12px}
.wh-in:focus{outline:2px solid var(--gold);outline-offset:1px}
.wh-opt{display:flex;gap:8px;align-items:center;font-size:14px;color:var(--ink);cursor:pointer}
.wh-chips{display:flex;flex-wrap:wrap;gap:6px;max-height:300px;overflow:auto;padding:2px}
.wh-chip{font:inherit;font-size:13px;color:var(--ink);background:var(--wood2);border:1px solid var(--line);border-radius:999px;padding:4px 11px;cursor:pointer}
.wh-chip:hover{border-color:var(--gold)}
.wh-chip.off{opacity:.4;text-decoration:line-through}
.wh-chip.guest{border-style:dashed;border-color:var(--gold2)}
.wh-chip:disabled{cursor:default}
.wh-g{display:inline-flex;align-items:center;gap:2px}
.wh-x{font:inherit;background:none;border:0;color:var(--muted);cursor:pointer;padding:0 4px;font-size:16px}
.wh-x:hover{color:#ff8a7a}
.wh-hbox[hidden]{display:none}
.wh-hbox{padding:10px 14px;border:1px solid var(--line);border-radius:12px;background:var(--wood2);display:grid;gap:6px;justify-items:start}
.wh-hist{margin:0;padding-left:22px}
.wh-hist li:first-child{color:var(--gold);font-weight:700}
@media (max-width:900px){.wh-grid{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){.wh-result.won{animation:none}}
'''
ARCADE_JS_RAW = r'''/* Sushi arcade core: game rules and bots. Pure logic, no DOM. */
(function (root) {
'use strict';
const rnd = n => Math.floor(Math.random() * n);
const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

/* ============================ Tic-tac-toe ============================ */
const LINES = [[0,1,2],[3,4,5],[6,7,8],[0,3,6],[1,4,7],[2,5,8],[0,4,8],[2,4,6]];

const TTT = {
  id: 'ttt',
  newState() { return { b: new Array(9).fill(0), turn: 1, moves: 0, winner: 0, line: null, last: -1 }; },
  legal(s, mv) { return s.winner === 0 && Number.isInteger(mv) && mv >= 0 && mv < 9 && s.b[mv] === 0; },
  apply(s, mv) {
    const n = { b: s.b.slice(), turn: s.turn, moves: s.moves + 1, winner: 0, line: null, last: mv };
    n.b[mv] = s.turn;
    for (const L of LINES) {
      if (n.b[L[0]] && n.b[L[0]] === n.b[L[1]] && n.b[L[1]] === n.b[L[2]]) { n.winner = n.b[L[0]]; n.line = L; break; }
    }
    if (!n.winner && n.moves === 9) n.winner = 3;          // 3 = draw
    if (!n.winner) n.turn = 3 - s.turn;
    return n;
  },
};

function tttWinner(b) {
  for (const L of LINES) if (b[L[0]] && b[L[0]] === b[L[1]] && b[L[1]] === b[L[2]]) return b[L[0]];
  return 0;
}
function tttFinishing(b, p) {                                // a cell where p completes a line, or -1
  for (let m = 0; m < 9; m++) if (!b[m]) { b[m] = p; const w = tttWinner(b) === p; b[m] = 0; if (w) return m; }
  return -1;
}
function tttMinimax(b, p, me, depth) {                       // value of the position for `me`
  const w = tttWinner(b);
  if (w) return w === me ? 10 - depth : depth - 10;
  let any = false, best = p === me ? -99 : 99;
  for (let m = 0; m < 9; m++) if (!b[m]) {
    any = true; b[m] = p;
    const v = tttMinimax(b, 3 - p, me, depth + 1);
    b[m] = 0;
    if (p === me ? v > best : v < best) best = v;
  }
  return any ? best : 0;
}
function tttBot(s, level) {
  const me = s.turn, op = 3 - me, b = s.b.slice();
  const empty = []; for (let m = 0; m < 9; m++) if (!b[m]) empty.push(m);
  const win = tttFinishing(b, me), block = tttFinishing(b, op);
  if (level === 'easy') {                                    // mostly random, grabs a win now and then
    if (win >= 0 && Math.random() < 0.6) return win;
    return empty[rnd(empty.length)];
  }
  if (level === 'medium') {                                  // wins, blocks, likes the middle, slips up sometimes
    if (win >= 0) return win;
    if (block >= 0) return block;
    if (Math.random() < 0.25) return empty[rnd(empty.length)];
    const pref = [[4], [0, 2, 6, 8], [1, 3, 5, 7]];
    for (const grp of pref) { const f = grp.filter(m => !b[m]); if (f.length) return f[rnd(f.length)]; }
  }
  // hard: perfect play (never loses)
  if (s.moves === 0) return [0, 2, 4, 6, 8][rnd(5)];
  let best = -99, picks = [];
  for (const m of empty) {
    b[m] = me;
    const v = tttMinimax(b, op, me, 1);
    b[m] = 0;
    if (v > best) { best = v; picks = [m]; } else if (v === best) picks.push(m);
  }
  return picks[rnd(picks.length)];
}

/* ====================== Gomoku (15x15, five or more) ====================== */
const N = 15, NN = N * N, CENTER = 112;
const DIRS = [[0, 1], [1, 0], [1, 1], [1, -1]];
const WINS = [];                                             // every 5-cell window on the board
const CELLWINS = Array.from({ length: NN }, () => []);       // windows through each cell
for (const [dr, dc] of DIRS) for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) {
  const er = r + 4 * dr, ec = c + 4 * dc;
  if (er < 0 || er >= N || ec < 0 || ec >= N) continue;
  const w = []; for (let k = 0; k < 5; k++) w.push((r + k * dr) * N + c + k * dc);
  const id = WINS.length; WINS.push(w); for (const x of w) CELLWINS[x].push(id);
}

function runAt(b, mv, p) {                                   // the run of p stones through mv (>=5 long), or null
  const r0 = (mv / N) | 0, c0 = mv % N;
  for (const [dr, dc] of DIRS) {
    const cells = [mv];
    for (let s = -1; s <= 1; s += 2) {
      let r = r0 + s * dr, c = c0 + s * dc;
      while (r >= 0 && r < N && c >= 0 && c < N && b[r * N + c] === p) { cells.push(r * N + c); r += s * dr; c += s * dc; }
    }
    if (cells.length >= 5) return cells;
  }
  return null;
}

const GOMOKU = {
  id: 'gomoku', N,
  newState() { return { b: new Uint8Array(NN), turn: 1, moves: 0, winner: 0, line: null, last: -1 }; },
  legal(s, mv) { return s.winner === 0 && Number.isInteger(mv) && mv >= 0 && mv < NN && s.b[mv] === 0; },
  apply(s, mv) {
    const n = { b: s.b.slice(), turn: s.turn, moves: s.moves + 1, winner: 0, line: null, last: mv };
    n.b[mv] = s.turn;
    const run = runAt(n.b, mv, s.turn);
    if (run) { n.winner = s.turn; n.line = run; }
    else if (n.moves === NN) n.winner = 3;
    else n.turn = 3 - s.turn;
    return n;
  },
};

const WS = [0, 1, 10, 130, 2200, 1e7];                       // score of a 5-window holding k stones and no enemy stone
const WINV = 1e9;

function cellScore(b, cell, p) {                             // how good is `cell` for p: own gain + enemy gain denied
  let atk = 0, def = 0; const q = 3 - p;
  for (const wi of CELLWINS[cell]) {
    const w = WINS[wi]; let cp = 0, cq = 0;
    for (let k = 0; k < 5; k++) { const v = b[w[k]]; if (v === p) cp++; else if (v === q) cq++; }
    if (cq === 0) atk += WS[cp + 1] - WS[cp];
    if (cp === 0) def += WS[cq + 1] - WS[cq];
  }
  return { atk, def };
}
function nearCells(b, d) {                                   // empty cells within d of any stone (centre if board empty)
  const mark = new Uint8Array(NN), out = []; let any = false;
  for (let i = 0; i < NN; i++) if (b[i]) {
    any = true; const r = (i / N) | 0, c = i % N;
    for (let dr = -d; dr <= d; dr++) for (let dc = -d; dc <= d; dc++) {
      const rr = r + dr, cc = c + dc;
      if (rr < 0 || rr >= N || cc < 0 || cc >= N) continue;
      const j = rr * N + cc;
      if (!b[j] && !mark[j]) { mark[j] = 1; out.push(j); }
    }
  }
  return any ? out : [CENTER];
}
function fours(b, p) {                                       // cells where p would complete five right now
  const out = [];
  for (const w of WINS) {
    let cp = 0, e = -1, other = false;
    for (let k = 0; k < 5; k++) { const v = b[w[k]]; if (v === p) cp++; else if (v === 0) e = w[k]; else { other = true; break; } }
    if (!other && cp === 4 && e >= 0 && out.indexOf(e) < 0) out.push(e);
  }
  return out;
}
function ranked(b, p, list, defW) {
  const sc = list.map(c => { const s = cellScore(b, c, p); return [s.atk + s.def * defW, c]; });
  sc.sort((x, y) => y[0] - x[0]);
  return sc;
}

function gomokuEasy(s) {
  const b = s.b, me = s.turn, op = 3 - me;
  if (s.moves === 0) return CENTER;
  const win = fours(b, me), block = fours(b, op);
  if (win.length && Math.random() < 0.65) return win[0];
  if (block.length && Math.random() < 0.45) return block[0];
  const list = nearCells(b, 1);
  if (Math.random() < 0.3) return ranked(b, me, list, 0)[0][1];   // now and then it extends its own line
  return list[rnd(list.length)];
}
function gomokuMedium(s) {
  const b = s.b, me = s.turn, op = 3 - me;
  if (s.moves === 0) return CENTER;
  const win = fours(b, me); if (win.length) return win[0];
  const block = fours(b, op); if (block.length) return block[0];
  const sc = ranked(b, me, nearCells(b, 2), 0.9);
  if (sc.length > 3 && Math.random() < 0.15) return sc[1 + rnd(3)][1];   // occasionally not the best
  return sc[0][1];
}
function gomokuHard(s, budget) {
  const b = s.b.slice(), me = s.turn, op = 3 - me;
  if (s.moves === 0) return CENTER;
  if (s.moves === 1) { const l = nearCells(b, 1); return l[rnd(l.length)]; }
  const S = { s1: 0, s2: 0, t1: [], t2: [] };
  const deadline = now() + (budget || 800); let nodes = 0;
  const TIMEOUT = { timeout: true };

  function scan() {
    let s1 = 0, s2 = 0; S.t1.length = 0; S.t2.length = 0;
    for (let i = 0; i < WINS.length; i++) {
      const w = WINS[i]; let c1 = 0, c2 = 0, e = -1;
      for (let k = 0; k < 5; k++) { const v = b[w[k]]; if (v === 1) c1++; else if (v === 2) c2++; else e = w[k]; }
      if (c1 && c2) continue;
      if (c1) { s1 += WS[c1]; if (c1 === 4) S.t1.push(e); }
      else if (c2) { s2 += WS[c2]; if (c2 === 4) S.t2.push(e); }
    }
    S.s1 = s1; S.s2 = s2;
  }
  const evalFor = p => (p === 1 ? S.s1 - 0.9 * S.s2 : S.s2 - 0.9 * S.s1);
  const width = d => (d >= 5 ? 6 : d === 4 ? 8 : d === 3 ? 8 : d === 2 ? 7 : 6);

  function nm(p, depth, alpha, beta, ply) {                  // negamax with alpha-beta; value for p to move
    if ((++nodes & 63) === 0 && now() > deadline) throw TIMEOUT;
    scan();
    const mineT = p === 1 ? S.t1 : S.t2, theirT = p === 1 ? S.t2 : S.t1;
    if (mineT.length) return WINV - ply;                     // p can make five right now
    let list;
    if (theirT.length) {                                     // forced: must stop their five
      const u = Array.from(new Set(theirT));
      if (u.length > 1) return -(WINV - ply - 1);
      if (ply > 14) return evalFor(p);
      list = u;
    } else {
      if (depth <= 0) return evalFor(p);
      list = ranked(b, p, nearCells(b, 2), 0.95).slice(0, width(depth)).map(x => x[1]);
    }
    if (!list.length) return 0;
    let best = -Infinity;
    for (const m of list) {
      b[m] = p;
      const v = runAt(b, m, p) ? WINV - ply - 1 : -nm(3 - p, depth - 1, -beta, -alpha, ply + 1);
      b[m] = 0;
      if (v > best) best = v;
      if (best > alpha) alpha = best;
      if (alpha >= beta) break;
    }
    return best;
  }

  scan();
  const myWin = me === 1 ? S.t1 : S.t2; if (myWin.length) return myWin[0];
  const opWin = me === 1 ? S.t2 : S.t1; if (opWin.length) return opWin[0];
  let rootList = ranked(b, me, nearCells(b, 2), 0.95).slice(0, 14).map(x => x[1]);
  let best = rootList[0];
  for (let depth = 2; depth <= 8; depth += 2) {
    const scored = []; let curBest = null, curVal = -Infinity, alpha = -Infinity;
    try {
      for (const m of rootList) {
        b[m] = me;
        const v = runAt(b, m, me) ? WINV : -nm(op, depth - 1, -Infinity, -alpha, 1);
        b[m] = 0;
        scored.push([v, m]);
        if (v > curVal) { curVal = v; curBest = m; if (v > alpha) alpha = v; }
      }
    } catch (e) { if (e !== TIMEOUT) throw e; break; }
    best = curBest;
    if (curVal >= WINV - 100) break;                         // found a forced win
    if (curVal <= -(WINV - 100)) { best = rootList[0]; break; }   // everything loses: fall back on instinct
    scored.sort((x, y) => y[0] - x[0]);
    rootList = scored.map(x => x[1]);
    if (now() > deadline) break;
  }
  return best;
}
function gomokuBot(s, level, opts) {
  if (level === 'easy') return gomokuEasy(s);
  if (level === 'medium') return gomokuMedium(s);
  return gomokuHard(s, opts && opts.budget);
}

const api = { TTT, GOMOKU, tttBot, gomokuBot, runAt, fours, N, CENTER };
if (typeof module !== 'undefined' && module.exports) module.exports = api;
else root.SushiCore = api;
})(typeof window !== 'undefined' ? window : globalThis);

/* ===== Sushi arcade UI: shared helpers, sprites, net, board games ===== */
(function () {
'use strict';
const C = window.SushiCore, root = document.getElementById('gm-root');
if (!C || !root) return;
const NS = 'http://www.w3.org/2000/svg';
const h = (tag, props, ...kids) => {
  const e = document.createElement(tag);
  for (const k in props || {}) {
    const v = props[k];
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  kids.flat(2).forEach(c => { if (c != null && c !== false) e.append(c.nodeType ? c : String(c)); });
  return e;
};
const sv = (tag, attrs, ...kids) => {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs || {}) e.setAttribute(k, attrs[k]);
  kids.flat().forEach(c => c && e.append(c));
  return e;
};
const ic = id => { const s = sv('svg', { class: 'gm-ic', viewBox: '0 0 64 64', 'aria-hidden': 'true' }); s.append(sv('use', { href: '#' + id })); return s; };
const store = {
  get(k, d) { try { const v = localStorage.getItem('sushi.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('sushi.' + k, JSON.stringify(v)); } catch (e) { /* private mode */ } }
};
const seg = (opts, val, on) => {
  const el = h('div', { class: 'gm-seg', role: 'group' });
  const bs = opts.map(([v, label]) => h('button', { type: 'button', 'data-v': v, onclick: () => { set(v); on(v); } }, label));
  const set = v => bs.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.v === String(v))));
  el.append(...bs); set(val);
  return { el, set };
};
const field = (label, ...kids) => h('div', { class: 'gm-field' }, h('span', { class: 'gm-lab' }, label), ...kids);

document.body.append(h('div', { style: 'position:absolute;width:0;height:0;overflow:hidden' }));
document.body.lastChild.innerHTML = `<svg width="0" height="0" style="position:absolute" aria-hidden="true" focusable="false"><defs>
<radialGradient id="gm-gs" cx=".35" cy=".3" r=".85"><stop offset="0" stop-color="#6a6f66"/><stop offset=".45" stop-color="#2a2f2a"/><stop offset="1" stop-color="#0b0e0b"/></radialGradient>
<radialGradient id="gm-gr" cx=".35" cy=".3" r=".9"><stop offset="0" stop-color="#fff"/><stop offset=".6" stop-color="#f6ecd6"/><stop offset="1" stop-color="#cdbd98"/></radialGradient>
<linearGradient id="gm-gn" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ff9a7a"/><stop offset="1" stop-color="#f0603f"/></linearGradient></defs>
<symbol id="gm-nigiri" viewBox="0 0 64 64"><rect x="7" y="31" width="50" height="21" rx="10.5" fill="#fff6e4" stroke="#d6c4a0" stroke-width="1.5"/><path d="M4 34C10 16 54 16 60 34 58 43 46 45 32 45 18 45 6 43 4 34Z" fill="url(#gm-gn)" stroke="#c9472a" stroke-width="1.2"/><path d="M16 27C21 32 20 38 16 42M29 22C34 29 33 38 28 44M43 24C48 30 47 37 43 43" fill="none" stroke="#ffd6c2" stroke-width="2.2" stroke-linecap="round" opacity=".8"/><rect x="28.5" y="21" width="7" height="31" rx="2" fill="#17241c"/></symbol>
<symbol id="gm-maki" viewBox="0 0 64 64"><circle cx="32" cy="32" r="28" fill="#15231b"/><circle cx="32" cy="32" r="22.5" fill="#fff6e4"/><circle cx="32" cy="32" r="12" fill="#86b95f"/><circle cx="32" cy="32" r="7" fill="#ff7556"/><circle cx="29.5" cy="29.5" r="2.2" fill="#ffc2b0"/><g fill="#e6d6b4"><circle cx="17" cy="26" r="1.4"/><circle cx="46" cy="38" r="1.4"/><circle cx="24" cy="47" r="1.4"/><circle cx="43" cy="19" r="1.4"/></g></symbol>
<symbol id="gm-nori" viewBox="0 0 64 64"><circle cx="32" cy="35" r="28" fill="#000" opacity=".3"/><circle cx="32" cy="32" r="28" fill="url(#gm-gs)"/><path d="M12 42L52 22M14 28L48 46" stroke="#5d7d67" stroke-width="1" opacity=".3"/><ellipse cx="23" cy="20" rx="9" ry="5.5" fill="#fff" opacity=".22" transform="rotate(-30 23 20)"/></symbol>
<symbol id="gm-rice" viewBox="0 0 64 64"><circle cx="32" cy="35" r="28" fill="#000" opacity=".3"/><circle cx="32" cy="32" r="28" fill="url(#gm-gr)" stroke="#b9a77f"/><g fill="#fff" stroke="#e1d3b0" stroke-width=".8"><ellipse cx="22" cy="36" rx="4" ry="2" transform="rotate(30 22 36)"/><ellipse cx="38" cy="42" rx="4" ry="2" transform="rotate(-20 38 42)"/><ellipse cx="42" cy="26" rx="4" ry="2" transform="rotate(60 42 26)"/><ellipse cx="30" cy="48" rx="3.5" ry="1.8"/></g><ellipse cx="23" cy="19" rx="9" ry="5" fill="#fff" opacity=".6" transform="rotate(-30 23 19)"/></symbol></svg>`;

/* ---------- online play (PeerJS / WebRTC) ---------- */
const PEER_URLS = ['https://cdn.jsdelivr.net/npm/peerjs@1.5.4/dist/peerjs.min.js', 'https://unpkg.com/peerjs@1.5.4/dist/peerjs.min.js'];
function loadPeer() {
  return new Promise((res, rej) => {
    if (window.Peer) return res(window.Peer);
    let i = 0;
    (function next() {
      if (i >= PEER_URLS.length) return rej(new Error('load'));
      const sc = document.createElement('script');
      sc.src = PEER_URLS[i++];
      sc.onload = () => (window.Peer ? res(window.Peer) : next());
      sc.onerror = () => { sc.remove(); next(); };
      document.head.append(sc);
    })();
  });
}
const CODE_CH = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const newCode = () => Array.from({ length: 5 }, () => CODE_CH[Math.floor(Math.random() * CODE_CH.length)]).join('');
const cleanCode = s => String(s || '').toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 5);

function Net(kind, ev) {              // ev: {code, open, data, close, fail(msg)}
  let peer = null, conn = null, dead = false, timer = null;
  const wire = c => {
    conn = c;
    c.on('open', () => { clearTimeout(timer); ev.open(); });
    c.on('data', d => { if (d && typeof d === 'object') ev.data(d); });
    c.on('close', () => { if (!dead) ev.close(); });
    c.on('error', () => { if (!dead) ev.close(); });
  };
  const api = {
    send(m) { try { if (conn && conn.open) conn.send(m); } catch (e) { /* ignore */ } },
    destroy() { dead = true; clearTimeout(timer); try { conn && conn.close(); } catch (e) {} try { peer && peer.destroy(); } catch (e) {} },
    async host() {
      let P; try { P = await loadPeer(); } catch (e) { return ev.fail('Could not load the online-play library. Check your connection and try again.'); }
      let tries = 0;
      const make = () => {
        const code = newCode(); peer = new P('sushi-' + code);
        peer.on('open', () => ev.code(code));
        peer.on('connection', c => { if (conn && conn.open) { c.on('open', () => c.close()); return; } wire(c); });
        peer.on('error', err => {
          if (dead) return;
          if (err && err.type === 'unavailable-id' && ++tries < 4) { try { peer.destroy(); } catch (e) {} return make(); }
          ev.fail('Online play hit a network problem (' + ((err && err.type) || 'error') + '). Try again.');
        });
      };
      make();
    },
    async join(code) {
      let P; try { P = await loadPeer(); } catch (e) { return ev.fail('Could not load the online-play library. Check your connection and try again.'); }
      peer = new P();
      peer.on('open', () => {
        wire(peer.connect('sushi-' + code, { reliable: true }));
        timer = setTimeout(() => { if (!dead) ev.fail('Could not connect. Check the code, or your network may block direct connections (try another network).'); }, 15000);
      });
      peer.on('error', err => {
        if (dead) return;
        ev.fail(err && err.type === 'peer-unavailable' ? 'Room not found. Check the code and make sure your friend is still waiting.' : 'Online play hit a network problem (' + ((err && err.type) || 'error') + ').');
      });
    }
  };
  return api;
}

/* ---------- board views ---------- */
function tttView(P, onPick) {
  const el = h('div', { class: 'gm-ttt', role: 'group', 'aria-label': 'Tic-tac-toe board' });
  const cells = Array.from({ length: 9 }, (_, i) => {
    const b = h('button', { type: 'button', class: 'gm-cell', onclick: () => onPick(i) }, h('span', { class: 'gm-ghost' }));
    el.append(b); return b;
  });
  return {
    el,
    render(s, on) {
      cells.forEach((b, i) => {
        const v = s.b[i];
        b.disabled = !!v || !on;
        b.classList.toggle('win', !!(s.line && s.line.includes(i)));
        b.setAttribute('aria-label', 'Row ' + (Math.floor(i / 3) + 1) + ' column ' + (i % 3 + 1) + ': ' + (v ? P[v - 1].n : 'empty'));
        if (b.dataset.v !== String(v)) {
          b.dataset.v = String(v);
          const old = b.querySelector('.gm-piece'); if (old) old.remove();
          if (v) b.append(h('span', { class: 'gm-piece pop' }, ic(P[v - 1].i)));
        }
        const g = b.querySelector('.gm-ghost');
        if (g.dataset.t !== String(s.turn)) { g.dataset.t = String(s.turn); g.replaceChildren(ic(P[s.turn - 1].i)); }
      });
    }
  };
}

function gomokuView(P, onPick) {
  const N = C.N, W = 604, M = 36, ST = 38, SZ = 35;
  const px = i => M + i * ST;
  const svg = sv('svg', { class: 'gm-gomoku', viewBox: `0 0 ${W} ${W}`, role: 'application', tabindex: '0', 'aria-label': 'Gomoku board, 15 by 15. Use arrow keys to move and Enter to place a stone.' });
  svg.append(sv('defs', {}, (() => { const g = sv('linearGradient', { id: 'gm-wood', x1: '0', y1: '0', x2: '1', y2: '1' }); [['0', '#e9bf78'], ['.5', '#d9a65a'], ['1', '#c58f45']].forEach(([o, c]) => g.append(sv('stop', { offset: o, 'stop-color': c }))); return g; })()));
  svg.append(sv('rect', { width: W, height: W, rx: 18, fill: 'url(#gm-wood)' }));
  let grid = '';
  for (let i = 0; i < N; i++) grid += `M${px(i)} ${M}V${px(N - 1)}M${M} ${px(i)}H${px(N - 1)}`;
  svg.append(sv('path', { d: grid, stroke: '#5a3a18', 'stroke-width': 1.2, fill: 'none', opacity: '.8' }));
  svg.append(sv('rect', { x: M - 6, y: M - 6, width: ST * 14 + 12, height: ST * 14 + 12, fill: 'none', stroke: '#5a3a18', 'stroke-width': 2.2, opacity: '.8' }));
  [3, 7, 11].forEach(r => [3, 7, 11].forEach(c => svg.append(sv('circle', { cx: px(c), cy: px(r), r: 4, fill: '#5a3a18' }))));
  const stones = sv('g'), marks = sv('g', { 'pointer-events': 'none' }), ghost = sv('use', { width: SZ, height: SZ, opacity: '.45', 'pointer-events': 'none', visibility: 'hidden' });
  svg.append(stones, marks, ghost);
  let cur = null, enabled = false, turn = 1, kc = C.CENTER, kbd = false, board = null;
  const at = e => {
    const r = svg.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * W, y = (e.clientY - r.top) / r.height * W;
    const c = Math.round((x - M) / ST), rr = Math.round((y - M) / ST);
    if (c < 0 || rr < 0 || c >= N || rr >= N) return -1;
    if (Math.abs(x - px(c)) > ST / 2 || Math.abs(y - px(rr)) > ST / 2) return -1;
    return rr * N + c;
  };
  const showGhost = i => {
    if (i < 0 || !enabled || !board || board[i]) { ghost.setAttribute('visibility', 'hidden'); return; }
    ghost.setAttribute('href', '#' + P[turn - 1].i);
    ghost.setAttribute('x', px(i % N) - SZ / 2); ghost.setAttribute('y', px(Math.floor(i / N)) - SZ / 2);
    ghost.setAttribute('visibility', 'visible');
  };
  svg.addEventListener('pointermove', e => { if (e.pointerType === 'mouse') showGhost(at(e)); });
  svg.addEventListener('pointerleave', () => showGhost(-1));
  svg.addEventListener('click', e => { const i = at(e); if (i >= 0 && enabled) { kbd = false; onPick(i); } });
  svg.addEventListener('keydown', e => {
    const d = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -N, ArrowDown: N }[e.key];
    if (d) {
      e.preventDefault(); kbd = true;
      const r = Math.floor(kc / N) + (d === -N ? -1 : d === N ? 1 : 0), c = kc % N + (d === -1 ? -1 : d === 1 ? 1 : 0);
      if (r >= 0 && r < N && c >= 0 && c < N) kc = r * N + c;
      draw();
    } else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (enabled) onPick(kc); }
  });
  svg.addEventListener('focus', () => { kbd = true; draw(); });
  svg.addEventListener('blur', () => { kbd = false; draw(); });
  let S = null;
  function draw() {
    if (!S) return;
    stones.replaceChildren(); marks.replaceChildren();
    for (let i = 0; i < N * N; i++) {
      const v = S.b[i]; if (!v) continue;
      stones.append(sv('use', { href: '#' + P[v - 1].i, x: px(i % N) - SZ / 2, y: px(Math.floor(i / N)) - SZ / 2, width: SZ, height: SZ }));
    }
    if (S.last != null && S.last >= 0) marks.append(sv('circle', { cx: px(S.last % N), cy: px(Math.floor(S.last / N)), r: 5, fill: '#e0452c', stroke: '#fff', 'stroke-width': 1.2 }));
    if (S.line && S.line.length) {
      S.line.forEach(i => marks.append(sv('circle', { class: 'gm-winring', cx: px(i % N), cy: px(Math.floor(i / N)), r: 20, fill: 'none', stroke: '#ffd45a', 'stroke-width': 3.5 })));
    }
    if (kbd && enabled) marks.append(sv('rect', { x: px(kc % N) - 19, y: px(Math.floor(kc / N)) - 19, width: 38, height: 38, rx: 6, fill: 'none', stroke: '#2b78e4', 'stroke-width': 2.5, 'stroke-dasharray': '5 3' }));
  }
  return {
    el: svg,
    render(s, on) {
      S = s; enabled = on; turn = s.turn; board = s.b;
      svg.dataset.off = on ? '0' : '1';
      if (!on) ghost.setAttribute('visibility', 'hidden');
      draw();
    }
  };
}

/* ---------- board game panel (tic-tac-toe + gomoku) ---------- */
function boardPanel(kind) {
  const ttt = kind === 'ttt', def = ttt ? C.TTT : C.GOMOKU;
  const P = ttt ? [{ n: 'Nigiri', i: 'gm-nigiri' }, { n: 'Maki', i: 'gm-maki' }] : [{ n: 'Nori', i: 'gm-nori' }, { n: 'Rice', i: 'gm-rice' }];
  let mode = store.get(kind + '.mode', 'bot'), level = store.get(kind + '.level', 'medium'), goes = store.get(kind + '.goes', 1);
  if (!['bot', 'local', 'online'].includes(mode)) mode = 'bot';
  if (!['easy', 'medium', 'hard'].includes(level)) level = 'medium';
  let s = def.newState(), gid = 0, thinking = false, counted = false, mySide = 1;
  let on = null;                                   // online session {net, phase, code, ready}
  const human = () => (goes === 2 ? 2 : 1);

  const view = (ttt ? tttView : gomokuView)(P, i => play(i, false));
  const chips = [0, 1].map(k => ({ nm: h('b', {}, P[k].n), sub: h('i') }));
  const chipEls = chips.map((c, k) => h('div', { class: 'gm-chip' }, ic(P[k].i), h('span', {}, c.nm, c.sub)));
  const msg = h('p', { class: 'gm-msg', role: 'status', 'aria-live': 'polite' });
  const tally = h('p', { class: 'gm-tally' });
  const newBtn = h('button', { type: 'button', class: 'gm-btn pri', onclick: onNew }, 'New game');

  /* controls */
  const modeSeg = seg([['bot', 'vs Bot'], ['local', '2 Players'], ['online', 'Online']], mode, setMode);
  const lvlSeg = seg([['easy', 'Easy'], ['medium', 'Medium'], ['hard', 'Hard']], level, v => { level = v; store.set(kind + '.level', v); reset(); });
  const goSeg = seg([['1', 'First'], ['2', 'Second']], String(goes), v => { goes = +v; store.set(kind + '.goes', goes); reset(); });
  const lvlF = field('Difficulty', lvlSeg.el), goF = field('You go', goSeg.el);
  const bar = h('div', { class: 'gm-bar' }, field('Play', modeSeg.el), lvlF, goF);

  /* online box */
  const status = h('span', { class: 'gm-or', role: 'status', 'aria-live': 'polite' });
  const codeIn = h('input', { class: 'gm-code', type: 'text', maxlength: '5', placeholder: 'CODE', 'aria-label': 'Room code', autocomplete: 'off', spellcheck: 'false', oninput: () => { codeIn.value = cleanCode(codeIn.value); } });
  const linkIn = h('input', { class: 'gm-link', type: 'text', readonly: true, 'aria-label': 'Invite link', onfocus: e => e.target.select() });
  const roomEl = h('span', { class: 'gm-room', 'data-act': 'room' });
  const startG = h('div', { class: 'gm-grp', 'data-g': 'start' },
    h('button', { type: 'button', class: 'gm-btn pri', 'data-act': 'create', onclick: () => host() }, 'Create room'),
    h('span', { class: 'gm-or' }, 'or join a friend:'), codeIn,
    h('button', { type: 'button', class: 'gm-btn', 'data-act': 'join', onclick: () => join(codeIn.value) }, 'Join'));
  const roomG = h('div', { class: 'gm-grp', 'data-g': 'room' }, h('span', { class: 'gm-lab' }, 'Room code'), roomEl, linkIn,
    h('button', { type: 'button', class: 'gm-btn', 'data-act': 'copy', onclick: copyLink }, 'Copy link'));
  const leaveBtn = h('button', { type: 'button', class: 'gm-btn', 'data-act': 'leave', onclick: () => { leave(); renderOnline(); render(); } }, 'Leave');
  const onlineBox = h('div', { class: 'gm-online' }, startG, roomG, h('div', { class: 'gm-grp' }, status, leaveBtn));
  const note = h('p', { class: 'gm-note' }, 'Online games connect you directly to your friend’s browser (peer-to-peer), so both of you will see each other’s network address. Only play with people you trust. Some strict networks block this.');

  const el = h('div', {}, bar, onlineBox, h('div', { class: 'gm-chips' }, chipEls), msg, view.el, h('div', { class: 'gm-bar', style: 'margin-top:14px' }, newBtn), tally, note);

  /* ----- game flow ----- */
  function canMove() {
    if (s.winner || thinking) return false;
    if (mode === 'local') return true;
    if (mode === 'bot') return s.turn === human();
    return !!(on && on.ready && s.turn === mySide);
  }
  function play(mv, trusted) {
    if (!def.legal(s, mv)) return;
    if (!trusted && !canMove()) return;
    const n = s.moves;
    s = def.apply(s, mv);
    if (mode === 'online' && !trusted && on) on.net.send({ t: 'move', mv, n });
    if (s.winner) finish();
    render();
    if (!s.winner) maybeBot();
  }
  function maybeBot() {
    if (mode !== 'bot' || s.winner || s.turn === human()) return;
    thinking = true; render();
    const my = gid;
    setTimeout(() => {
      if (my !== gid) return;
      let mv; try { mv = ttt ? C.tttBot(s, level) : C.gomokuBot(s, level, {}); } catch (e) { mv = null; }
      thinking = false;
      if (mv == null || !def.legal(s, mv)) { render(); return; }
      play(mv, true);
    }, ttt ? 450 : 350);
  }
  function tkey() { return kind + '.tally.' + mode + (mode === 'bot' ? '.' + level : ''); }
  function finish() {
    if (counted) return; counted = true;
    const t = store.get(tkey(), { w: 0, l: 0, d: 0 });
    if (s.winner === 3) t.d++;
    else if (mode === 'local') (s.winner === 1 ? t.w++ : t.l++);
    else ((s.winner === (mode === 'bot' ? human() : mySide)) ? t.w++ : t.l++);
    store.set(tkey(), t);
  }
  function reset() { gid++; thinking = false; counted = false; s = def.newState(); render(); maybeBot(); }
  function onNew() {
    if (mode === 'online') { if (!on || !on.ready || !s.winner) return; mySide = 3 - mySide; on.net.send({ t: 'new' }); reset(); return; }
    reset();
  }
  function setMode(m) {
    if (m === mode) return;
    leave(); mode = m; store.set(kind + '.mode', m); mySide = 1; reset(); renderOnline();
  }

  /* ----- online ----- */
  function leave() { if (on) { on.net.destroy(); on = null; } status.textContent = ''; }
  function mkNet() {
    const sess = { phase: 'connecting', ready: false, code: '' };
    sess.net = Net(kind, {
      code: c => { sess.code = c; sess.phase = 'hosting'; renderOnline(); },
      open: () => { if (sess.guest) sess.net.send({ t: 'hi', g: kind }); },
      data: d => onData(sess, d),
      close: () => { if (on !== sess) return; sess.ready = false; sess.phase = 'closed'; status.textContent = 'Your friend left the game.'; renderOnline(); render(); },
      fail: m => { if (on !== sess) return; sess.ready = false; sess.phase = 'error'; status.textContent = m; renderOnline(); render(); }
    });
    return sess;
  }
  function host() {
    leave(); mySide = 1; on = mkNet(); on.phase = 'connecting'; status.textContent = 'Creating room…'; reset(); renderOnline(); on.net.host();
  }
  function join(code) {
    code = cleanCode(code);
    if (code.length !== 5) { status.textContent = 'Enter the 5-character room code.'; return; }
    leave(); mySide = 2; on = mkNet(); on.guest = true; on.code = code; on.phase = 'joining'; status.textContent = 'Joining ' + code + '…'; reset(); renderOnline(); on.net.join(code);
  }
  function onData(sess, d) {
    if (on !== sess) return;
    if (d.t === 'hi' && !sess.guest) {
      if (d.g !== kind) { sess.net.send({ t: 'bad' }); return; }
      sess.ready = true; sess.phase = 'playing'; mySide = 1; reset(); sess.net.send({ t: 'start', g: kind }); status.textContent = 'Friend connected. You are ' + P[0].n + '.'; renderOnline();
    } else if (d.t === 'start' && sess.guest) {
      sess.ready = true; sess.phase = 'playing'; mySide = 2; reset(); status.textContent = 'Connected. You are ' + P[1].n + '.'; renderOnline();
    } else if (d.t === 'bad') {
      status.textContent = 'That room is playing a different game.'; sess.phase = 'error'; renderOnline();
    } else if (d.t === 'move' && sess.ready) {
      if (Number.isInteger(d.mv) && d.n === s.moves && s.turn !== mySide && !s.winner && def.legal(s, d.mv)) play(d.mv, true);
    } else if (d.t === 'new' && sess.ready && s.winner) { mySide = 3 - mySide; reset(); }
  }
  function inviteLink() { return location.origin + location.pathname + '?room=' + (on ? on.code : '') + '&g=' + kind + '#games'; }
  function copyLink() {
    const t = inviteLink();
    const ok = () => { status.textContent = 'Invite link copied.'; };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(ok, () => { linkIn.select(); });
    else linkIn.select();
  }
  function renderOnline() {
    onlineBox.hidden = mode !== 'online';
    const ph = on ? on.phase : 'idle';
    startG.hidden = !(ph === 'idle' || ph === 'error' || ph === 'closed');
    roomG.hidden = !(on && !on.guest && ph === 'hosting');
    leaveBtn.hidden = ph === 'idle';
    if (on && on.code) { roomEl.textContent = on.code; linkIn.value = inviteLink(); }
    if (ph === 'hosting') status.textContent = 'Waiting for your friend to join…';
  }

  /* ----- drawing ----- */
  function render() {
    lvlF.hidden = goF.hidden = mode !== 'bot';
    const enabled = canMove();
    view.render(s, enabled);
    const me = mode === 'bot' ? human() : mode === 'online' ? mySide : 0;
    chips.forEach((c, k) => {
      const side = k + 1;
      c.sub.textContent = mode === 'local' ? 'Player ' + side : side === me ? 'You' : mode === 'bot' ? 'Bot (' + level + ')' : (on && on.ready ? 'Friend' : 'Friend (waiting)');
      chipEls[k].classList.toggle('on', !s.winner && s.turn === side);
      chipEls[k].classList.toggle('won', s.winner === side);
    });
    let t = '', cls = '';
    if (s.winner === 3) t = 'It’s a draw — everyone eats!';
    else if (s.winner) {
      if (mode === 'local') t = P[s.winner - 1].n + ' wins! 🍣';
      else if (s.winner === me) { t = 'You win! 🍣'; cls = 'good'; }
      else { t = (mode === 'bot' ? 'The bot wins.' : 'Your friend wins.') + ' Rematch?'; cls = 'bad'; }
    } else if (mode === 'online' && !(on && on.ready)) t = 'Create a room, or join a friend’s room, to start.';
    else if (thinking) t = 'Bot is thinking…';
    else if (mode === 'local') t = P[s.turn - 1].n + '’s turn';
    else t = s.turn === me ? 'Your turn' : mode === 'bot' ? 'Bot’s turn' : 'Waiting for your friend…';
    msg.textContent = t; msg.className = 'gm-msg ' + cls;
    const tl = store.get(tkey(), { w: 0, l: 0, d: 0 });
    tally.textContent = mode === 'local' ? 'Record: ' + P[0].n + ' ' + tl.w + ' · ' + P[1].n + ' ' + tl.l + ' · draws ' + tl.d
      : 'Your record' + (mode === 'bot' ? ' vs ' + level + ' bot' : ' online') + ': ' + tl.w + ' W · ' + tl.l + ' L · ' + tl.d + ' D';
    newBtn.disabled = mode === 'online' && !(on && on.ready && s.winner);
    newBtn.textContent = mode === 'online' ? 'Rematch' : 'New game';
  }
  renderOnline(); render(); maybeBot();
  return { el, stop() {}, join(code) { modeSeg.set('online'); setMode('online'); codeIn.value = cleanCode(code); join(code); } };
}

/* ---------- mini games ---------- */
function memoryPanel() {
  const FACES = ['🍣', '🍙', '🍱', '🍤', '🍥', '🍘', '🥢', '🍵'];
  let first = null, lock = false, moves = 0, found = 0, t0 = 0, tm = null;
  const grid = h('div', { class: 'gm-mem' });
  const mv = h('b', {}, '0'), tt = h('b', {}, '0s'), bestEl = h('b', {});
  const msg = h('p', { class: 'gm-msg', role: 'status', 'aria-live': 'polite' });
  const showBest = () => { const b = store.get('memory.best', 0); bestEl.textContent = b ? b + ' moves' : '–'; };
  function deal() {
    clearInterval(tm); tm = null; first = null; lock = false; moves = 0; found = 0; t0 = 0;
    mv.textContent = '0'; tt.textContent = '0s'; msg.textContent = 'Find all 8 pairs.'; msg.className = 'gm-msg';
    const deck = [...FACES, ...FACES].map(f => ({ f, r: Math.random() })).sort((a, b) => a.r - b.r).map(x => x.f);
    grid.replaceChildren(...deck.map((f, i) => {
      const c = h('button', { type: 'button', class: 'gm-card', 'aria-label': 'Card ' + (i + 1) + ', face down' },
        h('span', { class: 'gm-in' }, h('span', { class: 'gm-face f' }, '?'), h('span', { class: 'gm-face b' }, f)));
      c.dataset.f = f; c.onclick = () => flip(c); return c;
    }));
    showBest();
  }
  function flip(c) {
    if (lock || c.classList.contains('up')) return;
    if (!t0) { t0 = Date.now(); tm = setInterval(() => { tt.textContent = Math.floor((Date.now() - t0) / 1000) + 's'; }, 500); }
    c.classList.add('up'); c.setAttribute('aria-label', 'Card ' + c.dataset.f);
    if (!first) { first = c; return; }
    moves++; mv.textContent = moves;
    if (first.dataset.f === c.dataset.f) {
      first.classList.add('done'); c.classList.add('done'); first.disabled = c.disabled = true; first = null;
      if (++found === FACES.length) {
        clearInterval(tm);
        const b = store.get('memory.best', 0); if (!b || moves < b) store.set('memory.best', moves);
        msg.textContent = 'All pairs found in ' + moves + ' moves, ' + Math.floor((Date.now() - t0) / 1000) + 's! 🍣'; msg.className = 'gm-msg good'; showBest();
      }
    } else {
      lock = true; const a = first; first = null;
      setTimeout(() => { a.classList.remove('up'); c.classList.remove('up'); a.setAttribute('aria-label', 'Card, face down'); c.setAttribute('aria-label', 'Card, face down'); lock = false; }, 750);
    }
  }
  const el = h('div', {}, h('div', { class: 'gm-stats' }, h('span', {}, 'Moves', mv), h('span', {}, 'Time', tt), h('span', {}, 'Best', bestEl)), msg, grid,
    h('div', { class: 'gm-bar', style: 'margin-top:14px' }, h('button', { type: 'button', class: 'gm-btn pri', onclick: deal }, 'Shuffle')));
  deal();
  return { el, stop() { clearInterval(tm); tm = null; if (t0 && found < FACES.length) t0 = Date.now() - 0; } };
}

function snakePanel() {
  const G = 18, S = 20;
  const cv = h('canvas', { class: 'gm-snake', width: G * S, height: G * S, tabindex: '0', 'aria-label': 'Snake game' });
  const ctx = cv.getContext('2d');
  const scoreEl = h('b', {}, '0'), bestEl = h('b', {}, String(store.get('snake.best', 0)));
  const msg = h('p', { class: 'gm-msg', role: 'status', 'aria-live': 'polite' }, 'Press Start, then use the arrow keys, WASD, swipe or the pad.');
  let sn, dir, q, food, score, state = 'ready', timer = null;      // ready | run | pause | over
  const rnd = n => Math.floor(Math.random() * n);
  function reset() {
    sn = [{ x: 8, y: 9 }, { x: 7, y: 9 }, { x: 6, y: 9 }]; dir = { x: 1, y: 0 }; q = []; score = 0; scoreEl.textContent = '0'; placeFood(); draw();
  }
  function placeFood() { do { food = { x: rnd(G), y: rnd(G) }; } while (sn.some(p => p.x === food.x && p.y === food.y)); }
  function start() { reset(); state = 'run'; msg.textContent = 'Eat the sushi!'; msg.className = 'gm-msg'; cv.focus({ preventScroll: true }); clearTimeout(timer); timer = setTimeout(tick, 150); }
  function pause() { if (state === 'run') { state = 'pause'; clearTimeout(timer); msg.textContent = 'Paused — press a direction to continue.'; draw(); } }
  function resume() { if (state === 'pause') { state = 'run'; msg.textContent = 'Eat the sushi!'; clearTimeout(timer); timer = setTimeout(tick, 150); } }
  function turn(dx, dy) {
    if (state === 'pause') resume();
    if (state !== 'run') return;
    const last = q.length ? q[q.length - 1] : dir;
    if ((last.x === -dx && last.y === -dy) || (last.x === dx && last.y === dy)) return;
    if (q.length < 2) q.push({ x: dx, y: dy });
  }
  function tick() {
    if (state !== 'run') return;
    if (!cv.offsetParent) { pause(); return; }                         // scrolled/tabbed away
    if (q.length) dir = q.shift();
    const hd = { x: sn[0].x + dir.x, y: sn[0].y + dir.y };
    const eat = hd.x === food.x && hd.y === food.y;
    const body = eat ? sn : sn.slice(0, -1);
    if (hd.x < 0 || hd.y < 0 || hd.x >= G || hd.y >= G || body.some(p => p.x === hd.x && p.y === hd.y)) return over();
    sn.unshift(hd);
    if (eat) { score++; scoreEl.textContent = score; placeFood(); } else sn.pop();
    draw();
    timer = setTimeout(tick, Math.max(70, 150 - score * 4));
  }
  function over() {
    state = 'over'; draw();
    const b = store.get('snake.best', 0);
    if (score > b) { store.set('snake.best', score); bestEl.textContent = score; }
    msg.textContent = 'Game over — ' + score + ' sushi' + (score > b && score ? ' (new best!)' : '') + '.'; msg.className = 'gm-msg bad';
    startBtn.textContent = 'Play again';
  }
  function draw() {
    for (let y = 0; y < G; y++) for (let x = 0; x < G; x++) { ctx.fillStyle = (x + y) % 2 ? '#14201a' : '#182a21'; ctx.fillRect(x * S, y * S, S, S); }
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.font = (S - 3) + 'px serif';
    ctx.fillText('🍣', food.x * S + S / 2, food.y * S + S / 2 + 1);
    sn.forEach((p, i) => {
      ctx.fillStyle = i ? '#efe3c6' : '#ff8566'; ctx.strokeStyle = '#16231b'; ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.roundRect ? ctx.roundRect(p.x * S + 1, p.y * S + 1, S - 2, S - 2, 6) : ctx.rect(p.x * S + 1, p.y * S + 1, S - 2, S - 2); ctx.fill(); ctx.stroke();
      if (!i) { ctx.fillStyle = '#16231b'; [[-4, -3], [4, -3]].forEach(([dx, dy]) => { ctx.beginPath(); ctx.arc(p.x * S + S / 2 + dx + dir.x * 2, p.y * S + S / 2 + dy + dir.y * 2, 1.8, 0, 7); ctx.fill(); }); }
    });
    if (state !== 'run') { ctx.fillStyle = 'rgba(8,12,9,.55)'; ctx.fillRect(0, 0, G * S, G * S); ctx.fillStyle = '#fbe9c8'; ctx.font = '700 22px sans-serif'; ctx.fillText(state === 'over' ? 'Game over' : state === 'pause' ? 'Paused' : 'Ready?', G * S / 2, G * S / 2); }
  }
  const keys = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0], w: [0, -1], s: [0, 1], a: [-1, 0], d: [1, 0], W: [0, -1], S: [0, 1], A: [-1, 0], D: [1, 0] };
  document.addEventListener('keydown', e => {
    if (!cv.offsetParent || e.ctrlKey || e.metaKey || e.altKey) return;
    const tg = e.target && e.target.tagName;
    if (tg === 'INPUT' || tg === 'TEXTAREA' || tg === 'SELECT') return;
    const k = keys[e.key];
    if (k && (state === 'run' || state === 'pause')) { e.preventDefault(); turn(k[0], k[1]); }
    else if (k && e.key.startsWith('Arrow') && document.activeElement === cv) e.preventDefault();
  });
  let tx = 0, ty = 0;
  cv.addEventListener('touchstart', e => { tx = e.touches[0].clientX; ty = e.touches[0].clientY; }, { passive: true });
  cv.addEventListener('touchmove', e => { if (state === 'run') e.preventDefault(); }, { passive: false });
  cv.addEventListener('touchend', e => {
    const t = e.changedTouches[0], dx = t.clientX - tx, dy = t.clientY - ty;
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 20) return;
    Math.abs(dx) > Math.abs(dy) ? turn(dx > 0 ? 1 : -1, 0) : turn(0, dy > 0 ? 1 : -1);
  });
  const startBtn = h('button', { type: 'button', class: 'gm-btn pri', onclick: start }, 'Start');
  const pad = h('div', { class: 'gm-pad' }, ...[['u', '▲', 0, -1], ['l', '◀', -1, 0], ['d', '▼', 0, 1], ['r', '▶', 1, 0]].map(([c, t, dx, dy]) =>
    h('button', { type: 'button', class: c, 'aria-label': { u: 'Up', l: 'Left', d: 'Down', r: 'Right' }[c], onclick: () => turn(dx, dy) }, t)));
  reset();
  const el = h('div', {}, h('div', { class: 'gm-stats' }, h('span', {}, 'Sushi eaten', scoreEl), h('span', {}, 'Best', bestEl)), msg, cv, pad,
    h('div', { class: 'gm-bar', style: 'margin-top:14px' }, startBtn, h('button', { type: 'button', class: 'gm-btn', onclick: () => (state === 'run' ? pause() : resume()) }, 'Pause')));
  return { el, stop: pause };
}

function whackPanel() {
  const grid = h('div', { class: 'gm-holes' });
  const scoreEl = h('b', {}, '0'), timeEl = h('b', {}, '30'), bestEl = h('b', {}, String(store.get('whack.best', 0)));
  const msg = h('p', { class: 'gm-msg', role: 'status', 'aria-live': 'polite' }, 'Tap the sushi! Avoid the pufferfish (−3).');
  const cur = Array(9).fill(null);
  let score = 0, left = 0, run = false, spawnT = null, clockT = null, elapsed = 0;
  const holes = Array.from({ length: 9 }, (_, i) => {
    const b = h('button', { type: 'button', class: 'gm-hole', 'aria-label': 'Hole ' + (i + 1), onclick: () => hit(i) });
    grid.append(b); return b;
  });
  const clear = i => { const c = cur[i]; if (!c) return; clearTimeout(c.t); cur[i] = null; holes[i].replaceChildren(); holes[i].classList.remove('hit', 'bad'); };
  function hit(i) {
    const c = cur[i]; if (!run || !c || c.hit) return;
    c.hit = true; clearTimeout(c.t);
    score = c.bad ? Math.max(0, score - 3) : score + 1; scoreEl.textContent = score;
    holes[i].classList.add(c.bad ? 'bad' : 'hit');
    setTimeout(() => { if (cur[i] === c) clear(i); }, 220);
  }
  function spawn() {
    if (!run) return;
    if (!el.offsetParent) return end(true);
    const free = holes.map((_, i) => i).filter(i => !cur[i]);
    if (free.length) {
      const i = free[Math.floor(Math.random() * free.length)], bad = Math.random() < 0.2;
      const c = { bad, hit: false, t: setTimeout(() => clear(i), Math.max(480, 1000 - elapsed * 14)) };
      cur[i] = c; holes[i].replaceChildren(h('span', {}, bad ? '🐡' : Math.random() < 0.5 ? '🍣' : '🍙'));
    }
    spawnT = setTimeout(spawn, Math.max(330, 700 - elapsed * 12));
  }
  function start() {
    end(true); score = 0; left = 30; elapsed = 0; run = true; scoreEl.textContent = '0'; timeEl.textContent = '30'; msg.textContent = 'Go!'; msg.className = 'gm-msg';
    clockT = setInterval(() => { left--; elapsed++; timeEl.textContent = left; if (left <= 0) end(false); }, 1000);
    spawn();
  }
  function end(quiet) {
    const was = run; run = false; clearTimeout(spawnT); clearInterval(clockT); holes.forEach((_, i) => clear(i));
    if (quiet || !was) return;
    const b = store.get('whack.best', 0);
    if (score > b) { store.set('whack.best', score); bestEl.textContent = score; }
    msg.textContent = 'Time! You caught ' + score + (score > b && score ? ' — new best!' : '') + ' 🍣'; msg.className = 'gm-msg good';
  }
  const el = h('div', {}, h('div', { class: 'gm-stats' }, h('span', {}, 'Score', scoreEl), h('span', {}, 'Time', timeEl), h('span', {}, 'Best', bestEl)), msg, grid,
    h('div', { class: 'gm-bar', style: 'margin-top:14px' }, h('button', { type: 'button', class: 'gm-btn pri', onclick: start }, 'Start')));
  return { el, stop() { end(true); } };
}

/* ---------- tab manager ---------- */
const GAMES = [
  ['ttt', 'Tic-Tac-Toe', () => boardPanel('ttt')],
  ['gomoku', 'Gomoku', () => boardPanel('gomoku')],
  ['memory', 'Sushi Memory', memoryPanel],
  ['snake', 'Snake', snakePanel],
  ['whack', 'Whack-a-Sushi', whackPanel]
];
const panels = {}, tabBtns = {}, wraps = {};
let curG = null;
const tabs = h('div', { class: 'gm-tabs', role: 'tablist', 'aria-label': 'Games' });
const body = h('div');
function pick(id, focus) {
  if (!GAMES.some(g => g[0] === id)) id = 'ttt';
  if (curG && panels[curG] && panels[curG].stop) panels[curG].stop();
  curG = id;
  GAMES.forEach(([gid, , mk]) => {
    const on = gid === id;
    tabBtns[gid].setAttribute('aria-selected', String(on)); tabBtns[gid].tabIndex = on ? 0 : -1;
    if (on && !panels[gid]) { panels[gid] = mk(); wraps[gid].append(panels[gid].el); }
    wraps[gid].hidden = !on;
  });
  store.set('tab', id);
  if (focus) tabBtns[id].focus();
}
GAMES.forEach(([id, label]) => {
  tabBtns[id] = h('button', { type: 'button', role: 'tab', class: 'gm-tab', id: 'gm-t-' + id, 'aria-controls': 'gm-p-' + id, onclick: () => pick(id) }, label);
  wraps[id] = h('div', { class: 'gm-panel', role: 'tabpanel', id: 'gm-p-' + id, 'aria-labelledby': 'gm-t-' + id, hidden: true });
  tabs.append(tabBtns[id]); body.append(wraps[id]);
});
tabs.addEventListener('keydown', e => {
  const i = GAMES.findIndex(g => g[0] === curG), d = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
  if (d) { e.preventDefault(); pick(GAMES[(i + d + GAMES.length) % GAMES.length][0], true); }
});
root.append(tabs, body);
const q = new URLSearchParams(location.search), room = cleanCode(q.get('room'));
const g0 = q.get('g') === 'gomoku' ? 'gomoku' : q.get('g') === 'ttt' ? 'ttt' : null;
pick(room && g0 ? g0 : store.get('tab', 'ttt'));
if (room && g0) {
  if (location.hash !== '#games') location.hash = 'games';
  panels[g0].join(room);
  try { history.replaceState(null, '', location.pathname + '#games'); } catch (e) { /* ignore */ }
}
window.addEventListener('hashchange', () => { if (curG && panels[curG] && panels[curG].stop && location.hash !== '#games') panels[curG].stop(); });
})();

/* ===== Compliments to the Chef: Google-style star reviews ===== */
(function () {
'use strict';
const root = document.getElementById('rv-root');
if (!root) return;
const EP = String(window.REVIEWS_EP || '').replace(/\/+$/, ''), REMOTE = !!EP;
const h = (tag, props, ...kids) => {
  const e = document.createElement(tag);
  for (const k in props || {}) { const v = props[k]; if (v == null || v === false) continue; if (k === 'class') e.className = v; else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? '' : v); }
  kids.flat(2).forEach(c => { if (c != null && c !== false) e.append(c.nodeType ? c : String(c)); });
  return e;
};
const NS = 'http://www.w3.org/2000/svg', STAR = 'M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z';
const star = on => { const s = document.createElementNS(NS, 'svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); const p = document.createElementNS(NS, 'path'); p.setAttribute('d', STAR); p.setAttribute('fill', on ? 'var(--gold)' : 'var(--soft)'); s.append(p); return s; };
const stars = n => h('span', { class: 'rv-stars', role: 'img', 'aria-label': n + ' out of 5 stars' }, [1, 2, 3, 4, 5].map(i => star(i <= n)));
const store = {
  get(k, d) { try { const v = localStorage.getItem('sushi.rv.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem('sushi.rv.' + k, JSON.stringify(v)); } catch (e) {} }
};
const LABELS = ['', 'Poor', 'Fair', 'Good', 'Very good', 'Excellent'];
const MAXT = 500, PAGE = 8;

/* data layer: shared (Cloudflare Worker) or this-browser-only fallback */
const api = REMOTE ? {
  async list() { const r = await fetch(EP, { cache: 'no-store' }); if (!r.ok) throw new Error('load'); return (await r.json()).reviews || []; },
  async add(rec) {
    const r = await fetch(EP, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(rec) });
    let j = {}; try { j = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error(j.error || 'Could not post your review. Please try again.');
    return j;
  },
  async del(id, token) {
    const r = await fetch(EP + '?id=' + encodeURIComponent(id), { method: 'DELETE', headers: { 'X-Token': token || '' } });
    if (!r.ok) throw new Error('Could not delete that review.');
  }
} : {
  async list() { return store.get('local', []); },
  async add(rec) {
    const r = { id: 'l' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6), name: rec.name || 'Anonymous', rating: rec.rating, text: rec.text, ts: Date.now() };
    const all = store.get('local', []); all.unshift(r); store.set('local', all.slice(0, 200)); return { review: r, token: 'local' };
  },
  async del(id) { store.set('local', store.get('local', []).filter(r => r.id !== id)); }
};

let reviews = [], sort = 'new', shown = PAGE, picked = 0, loadErr = false, loading = true;
const tokens = store.get('tokens', {});
const summary = h('div', { class: 'rv-card' }), list = h('div', { class: 'rv-list' }), more = h('button', { type: 'button', class: 'gm-btn rv-more', onclick: () => { shown += PAGE; renderList(); } }, 'Show more reviews');

/* form */
const nameIn = h('input', { type: 'text', maxlength: '30', placeholder: 'Your name (optional)', 'aria-label': 'Your name', autocomplete: 'nickname' });
nameIn.value = store.get('name', '');
const textIn = h('textarea', { maxlength: String(MAXT), placeholder: 'Tell us about your experience… (optional)', 'aria-label': 'Your review', rows: '4' });
const hp = h('input', { type: 'text', class: 'hp', tabindex: '-1', autocomplete: 'off', 'aria-hidden': 'true', name: 'website' });
const cnt = h('span', { class: 'rv-cnt' }, '0 / ' + MAXT);
const fmsg = h('p', { class: 'rv-msg', role: 'status', 'aria-live': 'polite' });
const pickL = h('span', { class: 'rv-pick-l' }, 'Tap a star');
const pickBtns = [1, 2, 3, 4, 5].map(n => h('button', { type: 'button', role: 'radio', 'aria-checked': 'false', 'aria-label': n + ' star' + (n > 1 ? 's' : '') + ', ' + LABELS[n], 'data-n': n, onclick: () => setPick(n), onmouseenter: () => paint(n), onfocus: () => paint(n) }));
const pickEl = h('div', { class: 'rv-pick', role: 'radiogroup', 'aria-label': 'Rating', onmouseleave: () => paint(picked), onfocusout: () => paint(picked),
  onkeydown: e => { const d = e.key === 'ArrowRight' || e.key === 'ArrowUp' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? -1 : 0; if (d) { e.preventDefault(); const n = Math.min(5, Math.max(1, (picked || 0) + d)); setPick(n); pickBtns[n - 1].focus(); } } }, pickBtns, pickL);
pickBtns.forEach(b => b.append(star(false)));
function paint(n) { pickBtns.forEach((b, i) => { b.firstChild.firstChild.setAttribute('fill', i < n ? 'var(--gold)' : 'var(--soft)'); }); pickL.textContent = n ? LABELS[n] : 'Tap a star'; }
function setPick(n) { picked = n; pickBtns.forEach((b, i) => { b.setAttribute('aria-checked', String(i + 1 === n)); b.tabIndex = (n ? i + 1 === n : i === 0) ? 0 : -1; }); paint(n); }
setPick(0);
textIn.addEventListener('input', () => { cnt.textContent = textIn.value.length + ' / ' + MAXT; });
const submit = h('button', { type: 'submit', class: 'gm-btn pri' }, 'Post review');
const form = h('form', { class: 'rv-form', novalidate: true, onsubmit: async e => {
  e.preventDefault();
  fmsg.className = 'rv-msg';
  if (!picked) { fmsg.textContent = 'Please choose a star rating first.'; fmsg.className = 'rv-msg bad'; return; }
  submit.disabled = true; fmsg.textContent = 'Posting…';
  try {
    const name = nameIn.value.trim().slice(0, 30);
    const res = await api.add({ name, rating: picked, text: textIn.value.trim(), hp: hp.value });
    store.set('name', name);
    if (res.review) { reviews.unshift(res.review); if (res.token) { tokens[res.review.id] = res.token; store.set('tokens', tokens); } }
    textIn.value = ''; cnt.textContent = '0 / ' + MAXT; setPick(0);
    fmsg.textContent = 'Thank you! The chef is blushing. 🍣'; fmsg.className = 'rv-msg good';
    sort = 'new'; sel.value = 'new'; render();
  } catch (err) { fmsg.textContent = err.message || 'Something went wrong.'; fmsg.className = 'rv-msg bad'; }
  submit.disabled = false;
} },
  h('div', { class: 'rv-row' }, h('span', { class: 'rv-av', style: 'background:#7a5a2c' }, '🍣'), nameIn),
  pickEl, textIn, hp,
  h('div', { class: 'rv-foot' }, cnt, fmsg, submit));
const sel = h('select', { 'aria-label': 'Sort reviews', onchange: () => { sort = sel.value; shown = PAGE; renderList(); } },
  h('option', { value: 'new' }, 'Newest'), h('option', { value: 'high' }, 'Highest rating'), h('option', { value: 'low' }, 'Lowest rating'));

const hue = s => { let x = 7; for (const c of s) x = (x * 31 + c.codePointAt(0)) % 360; return x; };
const rel = ts => {
  const d = (ts - Date.now()) / 1000, f = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });
  for (const [u, s] of [['year', 31536000], ['month', 2592000], ['week', 604800], ['day', 86400], ['hour', 3600], ['minute', 60]]) if (Math.abs(d) >= s) return f.format(Math.round(d / s), u);
  return 'just now';
};
function renderSummary() {
  const n = reviews.length, avg = n ? reviews.reduce((a, r) => a + r.rating, 0) / n : 0;
  const bars = [5, 4, 3, 2, 1].map(k => { const c = reviews.filter(r => r.rating === k).length; return h('div', { class: 'rv-bar' }, h('span', {}, k), h('i', {}, h('u', { style: 'width:' + (n ? c / n * 100 : 0) + '%' })), h('span', {}, c)); });
  summary.replaceChildren(h('h3', {}, 'Rating'),
    h('div', { class: 'rv-sum' }, h('div', { class: 'rv-sumL' }, h('div', { class: 'rv-big' }, n ? avg.toFixed(1) : '–'), stars(Math.round(avg)), h('div', { class: 'rv-count' }, n + (n === 1 ? ' review' : ' reviews'))), h('div', { class: 'rv-bars' }, bars)));
}
function renderList() {
  const arr = reviews.slice().sort((a, b) => sort === 'high' ? b.rating - a.rating || b.ts - a.ts : sort === 'low' ? a.rating - b.rating || b.ts - a.ts : b.ts - a.ts);
  if (loading) { list.replaceChildren(h('p', { class: 'rv-empty' }, 'Loading reviews…')); more.hidden = true; return; }
  if (loadErr) { list.replaceChildren(h('p', { class: 'rv-empty' }, 'Couldn’t load reviews right now. Please try again later.')); more.hidden = true; return; }
  if (!arr.length) { list.replaceChildren(h('p', { class: 'rv-empty' }, 'No reviews yet — be the first to compliment the chef!')); more.hidden = true; return; }
  list.replaceChildren(...arr.slice(0, shown).map(r => {
    const mine = !!tokens[r.id], nm = r.name || 'Anonymous';
    const del = mine ? h('button', { type: 'button', class: 'rv-del', onclick: async () => {
      if (!confirm('Delete your review?')) return;
      try { await api.del(r.id, tokens[r.id]); reviews = reviews.filter(x => x.id !== r.id); delete tokens[r.id]; store.set('tokens', tokens); render(); } catch (e) { alert(e.message); }
    } }, 'Delete') : null;
    return h('article', { class: 'rv-item' },
      h('span', { class: 'rv-av', style: 'background:hsl(' + hue(nm) + ' 45% 38%)' }, [...nm][0] || '?'),
      h('div', {}, h('div', { class: 'rv-by' }, h('b', {}, nm), mine ? h('span', { class: 'rv-you' }, 'You') : null),
        h('div', { class: 'rv-line' }, stars(r.rating), h('time', { datetime: new Date(r.ts).toISOString() }, rel(r.ts))),
        r.text ? h('p', { class: 'rv-text' }, r.text) : null, del));
  }));
  more.hidden = arr.length <= shown;
}
function render() { renderSummary(); renderList(); }

root.append(...[
  REMOTE ? null : h('p', { class: 'gm-note', style: 'margin:0 0 12px' }, 'Heads up: reviews are only saved in this browser for now.'),
  h('div', { class: 'rv-top' }, summary, h('div', { class: 'rv-card' }, h('h3', {}, 'Leave a compliment'), form)),
  h('div', { class: 'rv-head' }, h('h3', {}, 'Reviews'), sel), list, more].filter(Boolean));
render();
api.list().then(a => { reviews = Array.isArray(a) ? a : []; }).catch(() => { loadErr = true; }).then(() => { loading = false; render(); });
})();

/* ===== Giveaway wheel ===== */
(function () {
'use strict';
const root = document.getElementById('wh-root');
if (!root) return;
const R = window.ROSTERS || {};                       // {key: {name, members:[...]}}
const keys = Object.keys(R);
const h = (tag, props, ...kids) => {
  const e = document.createElement(tag);
  for (const k in props || {}) { const v = props[k]; if (v == null || v === false) continue; if (k === 'class') e.className = v; else if (k.slice(0, 2) === 'on') e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? '' : v); }
  kids.flat(2).forEach(c => { if (c != null && c !== false) e.append(c.nodeType ? c : String(c)); });
  return e;
};
const store = {
  get(d) { try { const v = localStorage.getItem('sushi.wheel'); return v ? Object.assign(d, JSON.parse(v)) : d; } catch (e) { return d; } },
  set(v) { try { localStorage.setItem('sushi.wheel', JSON.stringify(v)); } catch (e) {} }
};
const st = store.get({ guilds: keys.slice(0, 1), extras: [], off: [], remove: true });
st.guilds = (st.guilds || []).filter(k => keys.includes(k));
if (!Array.isArray(st.extras)) st.extras = []; if (!Array.isArray(st.off)) st.off = [];
const save = () => store.set(st);
const rand = n => { const a = new Uint32Array(1); crypto.getRandomValues(a); return a[0] / 4294967296 * n; };

const PAL = [['#e8603f', '#fff'], ['#f6ecd6', '#3a2412'], ['#2f4a38', '#fff'], ['#c4451c', '#fff'], ['#e4b46c', '#2a1a0c'], ['#86b95f', '#142014'], ['#ff9a7a', '#2a1208'], ['#3a2a1e', '#fbe9c8']];
let order = [], rot = 0, spinning = false, winners = [];

/* ----- entries ----- */
function pool() {                                   // [{name, src}] deduped, case-insensitive
  const seen = new Set(), out = [];
  const add = (name, src) => { const k = name.trim().toLowerCase(); if (!k || seen.has(k)) return; seen.add(k); out.push({ name: name.trim(), src }); };
  st.guilds.forEach(k => (R[k].members || []).forEach(n => add(n, R[k].name)));
  st.extras.forEach(n => add(n, 'Guest'));
  return out;
}
const active = () => order.filter(e => !st.off.includes(e.name));
function syncOrder() {                              // keep previous shuffle where possible
  const p = pool(), have = new Map(order.map(e => [e.name.toLowerCase(), e]));
  const keep = order.filter(e => p.some(x => x.name.toLowerCase() === e.name.toLowerCase()));
  p.forEach(x => { if (!have.has(x.name.toLowerCase())) keep.push(x); });
  order = keep;
}

/* ----- wheel drawing ----- */
const SIZE = 560;
const cv = h('canvas', { class: 'wh-canvas', width: SIZE * 2, height: SIZE * 2, role: 'img', 'aria-label': 'Prize wheel' });
const ctx = cv.getContext('2d');
function draw() {
  const list = active(), n = list.length, c = SIZE, r = c - 18;
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, c * 2, c * 2); ctx.translate(c, c);
  ctx.beginPath(); ctx.arc(0, 0, r + 14, 0, 7); ctx.fillStyle = '#5a3a1f'; ctx.fill(); ctx.lineWidth = 6; ctx.strokeStyle = '#cc9c54'; ctx.stroke();
  if (!n) { ctx.beginPath(); ctx.arc(0, 0, r, 0, 7); ctx.fillStyle = '#1f1710'; ctx.fill(); ctx.fillStyle = '#c0a885'; ctx.font = '600 34px sans-serif'; ctx.textAlign = 'center'; ctx.fillText('Add some names', 0, 10); return; }
  const seg = Math.PI * 2 / n;
  ctx.save(); ctx.rotate(rot - Math.PI / 2);
  list.forEach((e, i) => {
    const a0 = i * seg, p = PAL[(i % PAL.length) + (n % PAL.length === 1 && i === n - 1 ? 1 : 0)] || PAL[0];
    ctx.beginPath(); ctx.moveTo(0, 0); ctx.arc(0, 0, r, a0, a0 + seg); ctx.closePath(); ctx.fillStyle = p[0]; ctx.fill();
    ctx.lineWidth = n > 80 ? 0 : 1.5; ctx.strokeStyle = 'rgba(0,0,0,.35)'; if (n <= 80) ctx.stroke();
    if (n <= 120) {
      ctx.save(); ctx.rotate(a0 + seg / 2); ctx.textAlign = 'right'; ctx.textBaseline = 'middle'; ctx.fillStyle = p[1];
      const fs = Math.max(11, Math.min(34, seg * r * 0.5)); ctx.font = '600 ' + fs + 'px "Nunito",system-ui,sans-serif';
      let t = e.name; const maxW = r - 80;
      while (ctx.measureText(t).width > maxW && t.length > 3) t = t.slice(0, -2);
      if (t !== e.name) t = t.trimEnd() + '…';
      ctx.fillText(t, r - 22, 0); ctx.restore();
    }
  });
  ctx.restore();
  ctx.beginPath(); ctx.arc(0, 0, 46, 0, 7); ctx.fillStyle = '#1f1710'; ctx.fill(); ctx.lineWidth = 5; ctx.strokeStyle = '#cc9c54'; ctx.stroke();
  ctx.font = '40px serif'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('🍣', 0, 3);
}
const indexAt = (rotation, n) => { const seg = Math.PI * 2 / n, p = ((-rotation) % (Math.PI * 2) + Math.PI * 2) % (Math.PI * 2); return Math.min(n - 1, Math.floor(p / seg)); };

/* ----- spin ----- */
const spinBtn = h('button', { type: 'button', class: 'gm-btn pri wh-spin', onclick: spin }, 'SPIN');
const resultEl = h('div', { class: 'wh-result', role: 'status', 'aria-live': 'polite' }, 'Ready when you are.');
function spin() {
  const list = active(); if (spinning || list.length < 2) return;
  spinning = true; refresh();
  const n = list.length, seg = Math.PI * 2 / n, w = Math.floor(rand(n)), j = (rand(0.76) - 0.38);
  const target = -((w + 0.5 + j) * seg), TWO = Math.PI * 2;
  const delta = (((target - rot) % TWO) + TWO) % TWO + TWO * (5 + Math.floor(rand(3)));
  const start = rot, dur = matchMedia('(prefers-reduced-motion:reduce)').matches ? 900 : 5200 + rand(1200), t0 = performance.now();
  resultEl.textContent = 'Spinning…'; resultEl.className = 'wh-result';
  const step = now => {
    const t = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - t, 4);
    rot = start + delta * e; draw();
    if (t < 1) return requestAnimationFrame(step);
    rot = start + delta; draw(); spinning = false;
    const win = list[indexAt(rot, n)];
    winners.unshift(win.name); resultEl.replaceChildren(h('small', {}, 'And the winner is'), h('b', {}, win.name), h('small', {}, win.src === 'Guest' ? 'Guest' : win.src + ' member'));
    resultEl.className = 'wh-result won';
    if (st.remove) { st.off.push(win.name); save(); }
    refresh();
  };
  requestAnimationFrame(step);
}

/* ----- controls ----- */
const guildBtns = keys.map(k => h('button', { type: 'button', 'data-k': k, onclick: () => { if (spinning) return; const i = st.guilds.indexOf(k); i < 0 ? st.guilds.push(k) : st.guilds.splice(i, 1); st.off = []; save(); refresh(true); } }, R[k].name + ' (' + (R[k].members || []).length + ')'));
const guildSeg = h('div', { class: 'gm-seg', role: 'group', 'aria-label': 'Guilds on the wheel' }, guildBtns);
const nameIn = h('input', { type: 'text', class: 'wh-in', maxlength: '40', placeholder: 'Add a friend or guest (separate several with commas)', 'aria-label': 'Add a name',
  onkeydown: e => { if (e.key === 'Enter') { e.preventDefault(); addExtras(); } } });
function addExtras() {
  const names = nameIn.value.split(/[,\n]/).map(s => s.replace(/\s+/g, ' ').trim().slice(0, 40)).filter(Boolean);
  if (!names.length) return;
  const have = new Set(pool().map(e => e.name.toLowerCase()));
  names.forEach(n => { if (!have.has(n.toLowerCase())) { st.extras.push(n); have.add(n.toLowerCase()); } });
  nameIn.value = ''; save(); refresh(true);
}
const addBtn = h('button', { type: 'button', class: 'gm-btn', onclick: addExtras }, 'Add');
const rmChk = h('input', { type: 'checkbox', onchange: () => { st.remove = rmChk.checked; save(); } });
rmChk.checked = !!st.remove;
const listEl = h('div', { class: 'wh-chips', role: 'group', 'aria-label': 'People on the wheel' });
const countEl = h('span', { class: 'gm-lab' });
const histEl = h('ol', { class: 'wh-hist' });
const btn = (t, f, cls) => h('button', { type: 'button', class: 'gm-btn' + (cls ? ' ' + cls : ''), onclick: f }, t);

function refresh(reorder) {
  if (reorder) syncOrder();
  guildBtns.forEach(b => b.setAttribute('aria-pressed', String(st.guilds.includes(b.dataset.k))));
  listEl.replaceChildren(...order.map(e => {
    const on = !st.off.includes(e.name), guest = e.src === 'Guest';
    const chip = h('button', { type: 'button', class: 'wh-chip' + (on ? '' : ' off') + (guest ? ' guest' : ''), 'aria-pressed': String(on), title: on ? 'Click to take off the wheel' : 'Click to put back', disabled: spinning,
      onclick: () => { const i = st.off.indexOf(e.name); i < 0 ? st.off.push(e.name) : st.off.splice(i, 1); save(); refresh(); } }, e.name);
    if (!guest) return chip;
    return h('span', { class: 'wh-g' }, chip, h('button', { type: 'button', class: 'wh-x', 'aria-label': 'Remove ' + e.name, disabled: spinning, onclick: () => { st.extras = st.extras.filter(x => x !== e.name); st.off = st.off.filter(x => x !== e.name); save(); refresh(true); } }, '×'));
  }));
  const n = active().length;
  countEl.textContent = n + ' on the wheel' + (order.length - n ? ' · ' + (order.length - n) + ' off' : '');
  spinBtn.disabled = spinning || n < 2; spinBtn.textContent = spinning ? '…' : 'SPIN';
  histEl.replaceChildren(...winners.map(w => h('li', {}, w)));
  histEl.parentElement && (histEl.parentElement.hidden = !winners.length);
  draw();
}

const histBox = h('div', { class: 'wh-hbox', hidden: true }, h('div', { class: 'gm-lab' }, 'Winners so far'), histEl, btn('Clear', () => { winners = []; refresh(); }));
const side = h('div', { class: 'wh-side' },
  h('div', { class: 'gm-field' }, h('span', { class: 'gm-lab' }, 'Who is on the wheel'), guildSeg),
  h('div', { class: 'wh-add' }, nameIn, addBtn),
  h('label', { class: 'wh-opt' }, rmChk, ' Take the winner off the wheel after each spin'),
  h('div', { class: 'gm-bar', style: 'margin:4px 0' }, countEl,
    btn('All on', () => { st.off = []; save(); refresh(); }), btn('Shuffle', () => { for (let i = order.length - 1; i > 0; i--) { const j = Math.floor(rand(i + 1)); [order[i], order[j]] = [order[j], order[i]]; } refresh(); }),
    btn('Reset guests', () => { if (!st.extras.length || confirm('Remove all added guests?')) { st.extras = []; st.off = []; save(); refresh(true); } })),
  listEl, histBox);
const wheelBox = h('div', { class: 'wh-stage' }, h('div', { class: 'wh-wrap' }, h('div', { class: 'wh-ptr', 'aria-hidden': 'true' }), cv), spinBtn, resultEl);
root.append(h('div', { class: 'wh-grid' }, wheelBox, side));
cv.addEventListener('click', spin);
refresh(true);
})();
'''
REVIEWS_EP = (cfg.get("reviews_endpoint") or "").strip()
ROSTERS = {}
for _g in guilds:
    _f = f"{_g['data']}/latest.json"
    ROSTERS[_g["key"]] = {"name": _g["name"], "members": [m["name"] for m in (json.load(open(_f))["members"] if os.path.exists(_f) else [])]}
ARCADE_JS = "window.ROSTERS=" + js_json(ROSTERS) + ";\nwindow.REVIEWS_EP=" + js_json(REVIEWS_EP) + ";\n" + ARCADE_JS_RAW
ARCADE_SECS = (
    "<section class=sec id=games><h2 class=title>Sushi Arcade</h2>"
    "<p class=sub>Just for fun, nothing to do with the guilds. Play the bot, a friend on this screen, or a friend online.</p><div id=gm-root></div></section>\n"
    "<section class=sec id=chef><h2 class=title>Compliments to the Chef</h2>"
    "<p class=sub>Enjoyed the site? Leave a star rating and a few kind words.</p><div id=rv-root></div></section>\n"
    "<section class=sec id=wheel><h2 class=title>Giveaway Wheel</h2>"
    "<p class=sub>Pick a winner fairly: choose which guilds are on the wheel, add friends and guests, then spin.</p><div id=wh-root></div></section>")

# sidebar logo + subtitle follow the guild being viewed (html[data-guild] is set by the page script); no guild = first
_k0 = guilds[0]["key"]
brand_css = f'.brand [data-g]{{display:none}}\n.brand .logo[data-g="{_k0}"]{{display:block}}\n.brand span[data-g="{_k0}"]{{display:inline}}\n'
for _g in guilds:
    _k = _g["key"]
    brand_css += (f'html[data-guild="{_k}"] .brand [data-g]{{display:none}}\n'
                  f'html[data-guild="{_k}"] .brand .logo[data-g="{_k}"]{{display:block}}\n'
                  f'html[data-guild="{_k}"] .brand span[data-g="{_k}"]{{display:inline}}\n')
page = TEMPLATE
for tok, val in {
    "__TITLE__": E_(" & ".join(g["name"] for g in guilds)),
    "__FONTFACES__": fontfaces,
    "__THEMES__": themes,
    "__BRAND__": E_(guilds[0]["name"]),
    "__LOGO__": "".join(f'<img class=logo data-g="{E_(g["key"])}" src="{ver(f)}" alt="{E_(g["name"])} logo">'
                        for i, g in enumerate(guilds) for f in [guild_logo(g, i)] if f),
    "__BRANDCSS__": brand_css,
    "__MUSHGIF__": ver("mushroom.gif") if has("mushroom.gif") else "",
    "__BRANDCLS__": " haslogo" if logo_html else "",
    "__H1ATTR__": " class=sr" if logo_html else "",
    "__HEAD_EXTRA__": head_extra.replace("{}", E_(" & ".join(g["name"] for g in guilds))),
    "__BRANDSUB__": "".join(f'<span data-g="{E_(g["key"])}">{E_(g["server_label"])} · {p["count"]} members</span>'
                            for g, p in zip(guilds, parts)),
    "__NAV__": nav,
    "__UPDATED__": E_(first["updated"] or "-"),
    "__SECTIONS__": "\n".join(p["sections"] for p in parts) + "\n" + apply_sec + "\n" + ARCADE_SECS,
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
    "__ARCADECSS__": ARCADE_CSS,
    "__ARCADEJS__": ARCADE_JS,
}.items():
    page = page.replace(tok, val)
os.makedirs("docs", exist_ok=True)
open("docs/index.html", "w", encoding="utf-8").write(page)
print("built docs/index.html for: " + ", ".join(g["name"] for g in guilds))

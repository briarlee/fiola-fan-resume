#!/usr/bin/env python3
"""Rebuild the whole /nz-data-centres/ section from nz-data-centres/data.json.

Run from anywhere:  python3 scripts/build-dashboard.py

One run regenerates:
  * the pre-rendered blocks in nz-data-centres/index.html (between the
    <!--BEGIN:x--> / <!--END:x--> markers) and its JSON-LD;
  * one page per project and operating facility: /nz-data-centres/<id>/
  * operator pages:  /nz-data-centres/operators/<slug>/  (+ index)
  * region pages:    /nz-data-centres/regions/<slug>/    (+ index)
  * question pages:  /nz-data-centres/questions/<slug>/  (+ index)
  * the changelog:   /nz-data-centres/updates/  (from the "updates" array)
  * the shared stylesheet nz-data-centres/site.css
  * the CSV download nz-data-centres/nz-data-centres.csv
  * sitemap.xml entries for the section (other entries are kept as they are).

The browser script in index.html renders the same cards from data.json, so
render_card() here and renderCard() there must stay in step.

Text fields may use two small markups:
  [n]                -> citation link to the n-th entry of that item's "sources"
  {{kind:slug|text}} -> internal link; kind is rec, op, reg, q, dash, csv, updates
A field set to null is shown as "Not publicly disclosed."
Weekly job: edit data.json, add an entry at the top of "updates", bump
meta.last_updated, run this script, commit and push.
"""
import csv
import hashlib
import html
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SECTION = ROOT / "nz-data-centres"
PAGE = SECTION / "index.html"
DATA = SECTION / "data.json"
SITEMAP = ROOT / "sitemap.xml"
MANIFEST = SECTION / "_build-manifest.json"   # underscore: not published by GitHub Pages (Jekyll)
SITE = "https://fiolafan.com"
BASE = "/nz-data-centres/"
URL = SITE + BASE
CSV_NAME = "nz-data-centres.csv"
JSON_NAME = "nz-data-centres.json"
LLMS = ROOT / "llms.txt"
ND = "Not publicly disclosed."
TODAY = datetime.now(ZoneInfo("Pacific/Auckland")).date().isoformat()

# Order of the board columns (left to right).
STATUS_ORDER = ["under_construction", "consenting", "planned", "operational"]


# ---------------------------------------------------------------- helpers
def esc(s):
    return html.escape(str(s), quote=True)


def fmt_date(iso):
    if not iso:
        return "n/a"
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def fmt_pdate(s):
    """Partial dates: 2026, 2026-08 or 2026-08-18."""
    if not s:
        return ""
    parts = s.split("-")
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return date(int(parts[0]), int(parts[1]), 1).strftime("%b %Y")
    return fmt_date(s)


def fmt_mw(n):
    return f"{n:,.0f}"


def status_label(data, sid):
    for s in data["statuses"]:
        if s["id"] == sid:
            return s["label"]
    return sid


def operators(data):
    return sorted({p["operator_group"] for p in data["projects"]})


def total_mw(projects):
    return sum(p["capacity_mw"] or 0 for p in projects)


def rec_url(slug):
    return f"{BASE}{slug}/"


def op_url(slug):
    return f"{BASE}operators/{slug}/"


def reg_url(slug):
    return f"{BASE}regions/{slug}/"


def q_url(slug):
    return f"{BASE}questions/{slug}/"


def strip_markup(text):
    text = re.sub(r"\{\{[a-z]+:[^|}]*\|([^}]*)\}\}", r"\1", text)
    text = re.sub(r"\s*\[\d+\]", "", text)
    return text.strip()


class Ctx:
    def __init__(self, data):
        self.data = data
        self.records = {r["id"]: r for r in data["projects"] + data.get("facilities", [])}
        self.ops = {o["slug"]: o for o in data.get("operators", [])}
        self.op_by_group = {o["group"]: o for o in data.get("operators", [])}
        self.regs = {r["slug"]: r for r in data.get("regions", [])}
        self.faqs = {q["slug"]: q for q in data.get("faqs", [])}
        facs = data.get("facilities", [])
        self.vars = {
            "n_projects": str(len(data["projects"])),
            "n_facilities": str(len(facs)),
            "n_records": str(len(self.records)),
            "proj_mw": fmt_mw(total_mw(data["projects"])),
            "fac_mw": fmt_mw(total_mw(facs)),
        }

    def link(self, kind, slug, text):
        if kind == "rec":
            assert slug in self.records, f"unknown record {slug}"
            href = rec_url(slug)
        elif kind == "op":
            assert slug in self.ops, f"unknown operator {slug}"
            href = op_url(slug)
        elif kind == "reg":
            assert slug in self.regs, f"unknown region {slug}"
            href = reg_url(slug)
        elif kind == "q":
            assert slug in self.faqs, f"unknown question {slug}"
            href = q_url(slug)
        elif kind == "dash":
            href = BASE
        elif kind == "csv":
            href = BASE + CSV_NAME
        elif kind == "updates":
            href = BASE + "updates/"
        else:
            raise SystemExit(f"unknown link kind {kind}")
        return f'<a href="{href}">{text}</a>'

    def rich(self, text, nsrc=0, where=""):
        if text is None:
            return esc(ND)
        for k, v in self.vars.items():
            text = text.replace("{" + k + "}", v)
        out = esc(text)

        def cite(m):
            n = int(m.group(1))
            if not 1 <= n <= nsrc:
                raise SystemExit(f"citation [{n}] out of range in {where}: {text[:80]}")
            return f'<sup class="cite"><a href="#src-{n}" aria-label="Source {n}">[{n}]</a></sup>'

        out = re.sub(r"\s?\[(\d+)\]", cite, out)
        out = re.sub(r"\{\{([a-z]+):([^|}]*)\|([^}]*)\}\}", lambda m: self.link(m.group(1), m.group(2), m.group(3)), out)
        return out


def meta_desc(text, limit=158):
    text = re.sub(r"\s+", " ", strip_markup(text)).strip()
    if len(text) <= limit:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for s in sentences:
        if len(out) + len(s) + (1 if out else 0) > limit:
            break
        out = (out + " " + s).strip()
    if len(out) >= 95:
        return out
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut.rstrip(",;:. ") + "…"


# ---------------------------------------------------------------- dashboard blocks

def compute_stats(data):
    ps = data["projects"]
    fs = data.get("facilities", [])
    uc = [p for p in ps if p["status"] == "under_construction"]
    con = [p for p in ps if p["status"] == "consenting"]
    plan = [p for p in ps if p["status"] == "planned"]
    op_disclosed = [f for f in fs if f.get("capacity_mw") is not None]
    op_mw = sum(f["capacity_mw"] for f in op_disclosed)
    uc_mw = total_mw(uc)
    con_mw = total_mw(con)
    plan_mw = total_mw(plan)
    largest_op = max(op_disclosed, key=lambda f: f["capacity_mw"]) if op_disclosed else None
    with_mw_ps = [p for p in ps if p.get("capacity_mw") is not None]
    largest_proj = max(with_mw_ps, key=lambda p: p["capacity_mw"]) if with_mw_ps else None
    akl_fs = [f for f in fs if f.get("region") == "auckland"]
    akl_ps = [p for p in ps if p.get("region") == "auckland"]
    return {
        "last_updated": data["meta"]["last_updated"],
        "last_updated_fmt": fmt_date(data["meta"]["last_updated"]),
        "n_projects": len(ps),
        "n_facilities": len(fs),
        "n_total": len(ps) + len(fs),
        "n_op_disclosed": len(op_disclosed),
        "n_op_undisclosed": len(fs) - len(op_disclosed),
        "op_mw": op_mw,
        "n_uc": len(uc),
        "uc_mw": uc_mw,
        "n_con": len(con),
        "con_mw": con_mw,
        "n_plan": len(plan),
        "plan_mw": plan_mw,
        "largest_op": largest_op,
        "largest_proj": largest_proj,
        "n_akl_fs": len(akl_fs),
        "n_akl_ps": len(akl_ps),
    }


def render_answer_summary(data):
    s = compute_stats(data)
    lop = s["largest_op"]
    lpr = s["largest_proj"]
    lop_txt = f'{lop["operator"]} {lop["name"]} ({fmt_mw(lop["capacity_mw"])} MW operating, Auckland)' if lop else "not disclosed"
    lpr_txt = f'{lpr["operator"]} {lpr["name"]} ({fmt_mw(lpr["capacity_mw"])} MW design, Southland)' if lpr else "not disclosed"
    return (
        '<div class="inshort">'
        f'<strong class="kicker">In short &middot; Updated {esc(s["last_updated_fmt"])}</strong>'
        f'<p>As of {esc(s["last_updated_fmt"])}, this tracker documents <strong>{s["n_total"]} entries</strong> across New Zealand: '
        f'<strong>{s["n_facilities"]} operating facility entries</strong> (totalling <strong>{fmt_mw(s["op_mw"])} MW</strong> of disclosed operating capacity across {s["n_op_disclosed"]} entries with published figures, including TenPeaks&rsquo; 11-site portfolio; {s["n_op_undisclosed"]} operating entries such as Microsoft, AWS and DCI AKL01 do not disclose MW) and '
        f'<strong>{s["n_projects"]} new-build or expansion projects</strong> &mdash; '
        f'<strong>{s["n_uc"]} under construction</strong> ({fmt_mw(s["uc_mw"])} MW disclosed design capacity, including DCI AKL02 staged build), '
        f'<strong>{s["n_con"]} in consenting</strong> ({fmt_mw(s["con_mw"])} MW), and '
        f'<strong>{s["n_plan"]} planned</strong> ({fmt_mw(s["plan_mw"])} MW disclosed across projects with published figures). '
        f'The largest operating facility with published capacity is <strong>{esc(lop_txt)}</strong>, and the largest project under construction is <strong>{esc(lpr_txt)}</strong> (followed by CDC &amp; Contact&rsquo;s proposed 250 MW Stratford project).</p>'
        '<p class="inshort-note">Capacity basis note: operator figures mix operating capacity, IT load, design capacity and campus potential; substation MVA ratings are never summed with MW. Download the structured dataset as '
        f'<a href="{BASE}{CSV_NAME}" download>CSV</a> or <a href="{BASE}{JSON_NAME}" download>JSON</a> (CC BY 4.0).</p>'
        '</div>'
    )


def build_main_faq_items(data):
    s = compute_stats(data)
    d_str = s["last_updated_fmt"]
    lop = s["largest_op"]
    lpr = s["largest_proj"]
    return [
        {
            "q": "How many data centres are there in New Zealand?",
            "a": (f"As of {d_str}, this tracker documents {s['n_facilities']} operating facility entries "
                  f"(including TenPeaks' 11-site network and Chorus's EdgeCentre colocation network) and {s['n_projects']} new-build or expansion projects, "
                  "each linked to a public primary source. Inclusion scope: the operating entries cover named commercial, colocation and hyperscale data centre facilities with published capacity, major carrier-neutral hubs, or recent public updates; "
                  "small regional telco exchanges without commercial colocation, enterprise server rooms and micro DNS nodes are excluded. There is no official government count; industry directories list between 18 and 67 sites depending on whether such small sites are included (BMI counted 62 in Q3 2026)."),
            "href": q_url("how-many-data-centres-in-new-zealand"),
            "link_text": "See full count comparison",
        },
        {
            "q": "How much data centre capacity does New Zealand have?",
            "a": (f"As of {d_str}, disclosed operating capacity in this tracker totals {fmt_mw(s['op_mw'])} MW across {s['n_op_disclosed']} operating entries with published figures "
                  f"({s['n_op_undisclosed']} operating entries including Microsoft, AWS, DCI AKL01, Datacom Highbrook, Data Vault, Datacentre220 and Chorus EdgeCentre do not disclose MW). "
                  f"BMI estimated 172 MW of live capacity in Q3 2026. In the project pipeline, {fmt_mw(s['uc_mw'])} MW of disclosed design capacity is under construction, "
                  f"{fmt_mw(s['con_mw'])} MW is in consenting, and {fmt_mw(s['plan_mw'])} MW is disclosed across planned projects (figures reflect each operator's stated basis; substation MVA is not summed with MW). "
                  f"The {fmt_mw(s['plan_mw'])} MW planned figure sums the 6 planned projects with a disclosed MW figure (15 + 15 + 40 + 24 + 15 + 3); the CDC Silverdale Campus One expansion (22 MW now, 60 MW+ planned) is excluded because it expands an operating campus already counted at 22 MW, and Data Igloo Karioi has no published MW figure. "
                  f"Announced project capacity totals {fmt_mw(s['uc_mw'] + s['con_mw'] + s['plan_mw'])} MW = {fmt_mw(s['uc_mw'])} + {fmt_mw(s['con_mw'])} + {fmt_mw(s['plan_mw'])}."),
            "href": q_url("new-zealand-data-centre-capacity-mw"),
            "link_text": "See capacity breakdown & caveats",
        },
        {
            "q": "What is the largest data centre in New Zealand?",
            "a": (f"As of {d_str}, the largest operating data centre with a published figure is {lop['operator']} {lop['name']} in Auckland at {fmt_mw(lop['capacity_mw'])} MW operating capacity. "
                  f"The largest project under construction is {lpr['operator']} {lpr['name']} in Southland at {fmt_mw(lpr['capacity_mw'])} MW design capacity (240 MW IT in its consent summary; 360 MVA substation agreement with Transpower), "
                  "followed by CDC Data Centres and Contact Energy's proposed 250 MW Stratford project in Taranaki."),
            "href": q_url("largest-data-centre-in-new-zealand"),
            "link_text": "Compare New Zealand's largest sites",
        },
        {
            "q": "Which data centres and operators are in Auckland?",
            "a": (f"As of {d_str}, Auckland accounts for {s['n_akl_fs']} operating facility entries and {s['n_akl_ps']} tracked expansion or new-build projects. "
                  "Major Auckland operators include CDC Data Centres (98 MW operating across Silverdale Campus One and Hobsonville Campuses One and Two), Microsoft (New Zealand North region at Westgate), "
                  "AWS (Asia Pacific New Zealand Region), DCI Data Centers (AKL01 operating; AKL02 staged build in Albany), TenPeaks Data Centres (South/Takanini, Central/Aotea, North/Dairy Flat), "
                  "Datacom (Orbit and Highbrook), Datacentre220 (220 Queen Street), Chorus EdgeCentre, Data Vault, Goodman NZ, NEXTDC and RP Financial."),
            "href": reg_url("auckland"),
            "link_text": "Browse all Auckland data centres",
        },
        {
            "q": "Which data centres are under construction in New Zealand?",
            "a": (f"As of {d_str}, {s['n_uc']} projects are under construction ({fmt_mw(s['uc_mw'])} MW disclosed design capacity): "
                  "Datagrid's Makarewa AI data centre campus in Southland (300 MW design; earthworks underway and Transpower substation agreement signed Dec 2026), "
                  "DCI Data Centers' staged AKL02 campus in Albany, Auckland (40 MW ultimate design; Stage 1 of 10 MW data hall / 5 MW fitted out completed, site still listed under Sites In Development by DCI), "
                  "and Microsoft's second Westgate data centre in Auckland (capacity not disclosed; Icon Construction building for 2028 completion)."),
            "href": q_url("data-centre-construction-auckland"),
            "link_text": "See Auckland construction details",
        },
        {
            "q": "Why are operators building data centres in New Zealand?",
            "a": (f"As of {d_str}, developers cite New Zealand's high-renewable electricity grid, cool climate, subsea fibre connectivity, and local sovereign cloud demand from Microsoft, AWS and domestic operators. "
                  "However, grid connection queues (Transpower reported nearly 6,000 MW of data centre connection inquiries, with 1,830 MW at application stage or beyond in December 2026) and resource consenting remain the main delivery bottlenecks. "
                  "Research findings (Master's research summary, University of Auckland, 2026): in the publicly available Auckland consent records reviewed, bundled consents typically took around six months, and most were processed non-notified; "
                  "in the Transpower connection data obtained for the research, waits from first enquiry to the start of formal investigation ranged from weeks to around three years. "
                  "Scope: the consent evidence covers publicly available Auckland records only, not every council, and the connection data has gaps. "
                  "See the accompanying research note on NZ data centre consenting and grid-connection timelines."),
            "href": "/research/nz-data-centre-development-risk/",
            "link_text": "Read the research note",
        },
    ]


def render_main_faq(data):
    items = build_main_faq_items(data)
    s = compute_stats(data)
    cards = []
    for it in items:
        cards.append(
            '<article class="faq-card">'
            f'<h3>{esc(it["q"])}</h3>'
            f'<p>{esc(it["a"])}</p>'
            f'<a class="faq-more" href="{esc(it["href"])}">{esc(it["link_text"])} &rarr;</a>'
            '</article>'
        )
    cite = (
        '<div class="cite-box">'
        '<strong>How to cite this dataset (CC BY 4.0):</strong> Free to quote and reuse with attribution.'
        f'<code>New Zealand Data Centres Tracker (2026). Updated {esc(s["last_updated_fmt"])}. Available at {URL} (CC BY 4.0).</code>'
        '</div>'
    )
    return '<div class="faq-grid">\n' + "\n".join(cards) + '\n</div>\n' + cite


def render_summary(data):
    ps = data["projects"]
    uc = sum(1 for p in ps if p["status"] == "under_construction")
    cells = [
        (str(len(ps)), "Projects tracked", "New builds and expansions"),
        (f"{fmt_mw(total_mw(ps))} MW", "Announced capacity", "Indicative; see notes below"),
        (str(uc), "Under construction", "Projects with works underway"),
        (fmt_date(data["meta"]["last_updated"]), "Last updated", "Data checked against sources"),
    ]
    out = []
    for big, lbl, sub in cells:
        out.append(
            f'<div class="stat"><div class="big">{esc(big)}</div>'
            f'<div class="lbl"><strong>{esc(lbl)}</strong><br>{esc(sub)}</div></div>'
        )
    return "\n".join(out)


def render_filters(data):
    chips = ['<button type="button" class="chip is-active" data-status="all" aria-pressed="true">All</button>']
    for sid in STATUS_ORDER:
        if not any(p["status"] == sid for p in data["projects"]):
            continue
        chips.append(
            f'<button type="button" class="chip" data-status="{esc(sid)}" aria-pressed="false">{esc(status_label(data, sid))}</button>'
        )
    opts = ['<option value="all">All operators</option>'] + [
        f'<option value="{esc(o)}">{esc(o)}</option>' for o in operators(data)
    ]
    return (
        '<div class="chips" role="group" aria-label="Filter by status">' + "".join(chips) + "</div>\n"
        '<label class="op-filter">Operator <select id="op-filter">' + "".join(opts) + "</select></label>"
    )


def _op_slug_map(data):
    return {o["group"]: o["slug"] for o in data.get("operators", [])}


def _reg_map(data):
    return {r["slug"]: r for r in data.get("regions", [])}


def render_card(p, data):
    sid = p["status"]
    href = rec_url(p["id"])
    op_slug = _op_slug_map(data).get(p["operator_group"])
    reg_slug = p.get("region")
    op_html = (f'<a href="{esc(op_url(op_slug))}">{esc(p["operator"])}</a>' if op_slug else esc(p["operator"]))
    loc_html = (f'<a href="{esc(reg_url(reg_slug))}">{esc(p["location"])}</a>' if reg_slug in _reg_map(data) else esc(p["location"]))
    parts = [f'<article class="pcard s-{esc(sid)}" id="{esc(p["id"])}" data-status="{esc(sid)}" data-op="{esc(p["operator_group"])}">']
    parts.append(f'<h4 class="pname"><a href="{esc(href)}">{esc(p["name"])}</a></h4>')
    parts.append(f'<p class="pop" translate="no">{op_html}</p>')
    parts.append(f'<p class="ploc">{loc_html}</p>')
    cap = p["capacity_label"] or "n/a"
    parts.append(
        '<dl class="pfacts">'
        f'<div><dt>Capacity</dt><dd class="cap">{esc(cap)}</dd></div>'
        f'<div><dt>Type</dt><dd>{esc(p["type"])}</dd></div>'
        "</dl>"
    )
    parts.append(f'<p class="pnote">{esc(p["status_note"])}</p>')
    if p.get("capacity_note"):
        parts.append(f'<p class="pnote muted">{esc(p["capacity_note"])}</p>')
    if p.get("target"):
        parts.append(f'<p class="ptarget">{esc(p["target"])}</p>')
    parts.append(
        '<div class="pfoot">' +
        (f'<span class="pdate">Last update: {esc(fmt_date(p["last_update"]))}</span>' if p["last_update"] else '<span class="pdate"></span>') +
        f'<a class="pmore" href="{esc(href)}">Consent, builder, power and timeline &rarr;</a>'
        f'<a class="psrc" href="{esc(p["source_url"])}" target="_blank" rel="noopener">Source: {esc(p["source_name"])} &#8599;</a>'
        "</div>"
    )
    parts.append("</article>")
    return "".join(parts)


def render_board(data):
    cols = []
    for sid in STATUS_ORDER:
        ps = [p for p in data["projects"] if p["status"] == sid]
        if not ps:
            continue  # never render an empty status group
        mw = total_mw(ps)
        meta = f"{len(ps)} project{'s' if len(ps) != 1 else ''}"
        if mw:
            meta += f" &middot; {fmt_mw(mw)} MW"
        body = "\n".join(render_card(p, data) for p in ps)
        cols.append(
            f'<div class="col" data-col="{esc(sid)}">'
            f'<div class="col-head s-{esc(sid)}"><h3>{esc(status_label(data, sid))}</h3><span>{meta}</span></div>\n'
            f"{planned_footnote(ps) if sid == 'planned' else ''}"
            f"{body}</div>"
        )
    return "\n".join(cols)


def planned_footnote(ps):
    """Explain the planned MW sum: rows without a numeric MW are excluded (see meta.capacity_note)."""
    known = [p for p in ps if p.get("capacity_mw") is not None]
    unknown = [p for p in ps if p.get("capacity_mw") is None]
    if not unknown:
        return ""
    parts = " + ".join(fmt_mw(p["capacity_mw"]) for p in known)
    skipped = "; ".join(f'{p["operator"]} {p["name"]} (&ldquo;{esc(p["capacity_label"] or "n/a")}&rdquo;)' for p in unknown)
    return (f'<p class="col-note">The {fmt_mw(total_mw(ps))} MW planned total sums the {len(known)} planned projects with a disclosed MW figure '
            f'({parts}). Not included: {skipped}. Expansions of operating campuses are not added here, to avoid double-counting capacity already in the operating table, '
            f'and projects with no published MW figure cannot be summed. See <a href="#notes">notes on the data</a>.</p>\n')


def render_charts(data):
    """Inline SVG charts for disclosed MW by stage and tracked entries by region (zero external JS)."""
    s = compute_stats(data)
    ps = data["projects"]
    fs = data.get("facilities", [])
    uc_known = sum(1 for p in ps if p["status"] == "under_construction" and p.get("capacity_mw") is not None)
    con_known = sum(1 for p in ps if p["status"] == "consenting" and p.get("capacity_mw") is not None)
    plan_known = sum(1 for p in ps if p["status"] == "planned" and p.get("capacity_mw") is not None)

    stage_rows = [
        ("Operating (disclosed)", s["op_mw"], f'{s["n_op_disclosed"]}/{s["n_facilities"]} entries', "#00796B"),
        ("Under construction", s["uc_mw"], f'{uc_known}/{s["n_uc"]} projects', "#FF6F00"),
        ("Consenting", s["con_mw"], f'{con_known}/{s["n_con"]} projects', "#26A69A"),
        ("Planned (disclosed)", s["plan_mw"], f'{plan_known}/{s["n_plan"]} projects', "#607D8B"),
    ]
    max_mw = max((r[1] for r in stage_rows), default=1) or 1
    bar_x, bar_max_w = 152, 235
    s_svg = [
        '<svg class="chart-svg" viewBox="0 0 520 196" role="img" aria-labelledby="chart-stage-title chart-stage-desc">',
        '<title id="chart-stage-title">Disclosed New Zealand data centre capacity (MW) by stage</title>',
        '<desc id="chart-stage-desc">Horizontal bar chart comparing disclosed operating capacity against under construction, consenting, and planned project MW.</desc>',
    ]
    for i, (lbl, mw, sub, color) in enumerate(stage_rows):
        y = 18 + i * 44
        w = max(4, round((mw / max_mw) * bar_max_w))
        s_svg.append(f'<text x="0" y="{y + 15}" font-size="12.5" font-weight="600" fill="#263238">{esc(lbl)}</text>')
        s_svg.append(f'<text x="0" y="{y + 30}" font-size="10.5" fill="#546E7A">{esc(sub)}</text>')
        s_svg.append(f'<rect x="{bar_x}" y="{y + 4}" width="{bar_max_w}" height="20" rx="4" fill="#ECEFF1"/>')
        s_svg.append(f'<rect x="{bar_x}" y="{y + 4}" width="{w}" height="20" rx="4" fill="{color}"/>')
        s_svg.append(f'<text x="{bar_x + w + 8}" y="{y + 18}" font-size="12.5" font-weight="700" fill="#00796B">{esc(fmt_mw(mw))} MW</text>')
    s_svg.append("</svg>")

    # Chart 2: entries (operating vs pipeline) + disclosed MW by region
    reg_rows = []
    for g in data.get("regions", []):
        rf = [x for x in fs if x.get("region") == g["slug"]]
        rp = [x for x in ps if x.get("region") == g["slug"]]
        rmw = total_mw(rf) + total_mw(rp)
        reg_rows.append((g["name"], len(rf), len(rp), rmw))
    reg_rows.sort(key=lambda r: (-(r[1] + r[2]), -r[3], r[0]))
    max_cnt = max((r[1] + r[2] for r in reg_rows), default=1) or 1
    r_bar_x, r_bar_max_w = 180, 220
    r_svg = [
        '<svg class="chart-svg" viewBox="0 0 540 226" role="img" aria-labelledby="chart-reg-title chart-reg-desc">',
        '<title id="chart-reg-title">Tracked New Zealand data centres and projects by region</title>',
        '<desc id="chart-reg-desc">Stacked horizontal bar chart of operating facility entries and pipeline projects across seven New Zealand regions.</desc>',
    ]
    for i, (name, nf, np_, rmw) in enumerate(reg_rows):
        y = 12 + i * 30
        tot = nf + np_
        wf = round((nf / max_cnt) * r_bar_max_w)
        wp = round((np_ / max_cnt) * r_bar_max_w)
        if tot and wf + wp < 4:
            if nf:
                wf = 4
            else:
                wp = 4
        mw_lbl = f"{fmt_mw(rmw)} MW" if rmw else "n/a MW"
        r_svg.append(f'<text x="0" y="{y + 15}" font-size="12" font-weight="600" fill="#263238">{esc(name)}</text>')
        r_svg.append(f'<rect x="{r_bar_x}" y="{y + 3}" width="{r_bar_max_w}" height="16" rx="3" fill="#ECEFF1"/>')
        if wf:
            r_svg.append(f'<rect x="{r_bar_x}" y="{y + 3}" width="{wf}" height="16" rx="3" fill="#00796B"/>')
        if wp:
            r_svg.append(f'<rect x="{r_bar_x + wf}" y="{y + 3}" width="{wp}" height="16" rx="3" fill="#FF6F00"/>')
        r_svg.append(f'<text x="{r_bar_x + wf + wp + 8}" y="{y + 15}" font-size="11.5" font-weight="600" fill="#263238">{tot} &middot; {esc(mw_lbl)}</text>')
    r_svg.append("</svg>")

    return (
        '<div class="chart-grid">\n'
        '  <figure class="chart-card">'
        '<h3>Disclosed capacity by stage (MW)</h3>'
        + "".join(s_svg) +
        '<figcaption class="chart-cap">Sums published MW figures only; substation MVA is excluded and sites without disclosed MW are omitted from MW bars.</figcaption>'
        '</figure>\n'
        '  <figure class="chart-card">'
        '<h3>Tracked entries &amp; disclosed MW by region</h3>'
        '<p class="chart-legend"><span class="lg-op">Operating entries</span> <span class="lg-pl">Pipeline projects</span></p>'
        + "".join(r_svg) +
        '<figcaption class="chart-cap">Counts operating entries plus new-build/expansion projects per region; MW shows combined disclosed figures (mixed bases).</figcaption>'
        '</figure>\n'
        '</div>'
    )


def _match_news_links(n, data):
    """Return up to 3 relevant internal (href, label) links for a news item."""
    hay = (n.get("headline", "") + " " + n.get("summary", "")).lower()
    links = []
    seen = set()

    def add(href, label):
        if href not in seen and len(links) < 3:
            seen.add(href)
            links.append((href, label))

    # Match operators first
    op_terms = [
        ("cdc", "cdc-data-centres", "CDC Data Centres"),
        ("datagrid", "datagrid", "Datagrid"),
        ("microsoft", "microsoft", "Microsoft"),
        ("aws", "amazon-web-services", "AWS"),
        ("amazon web services", "amazon-web-services", "AWS"),
        ("tenpeaks", "tenpeaks-data-centres", "TenPeaks"),
        ("dci", "dci-data-centers", "DCI Data Centers"),
        ("datacom", "datacom", "Datacom"),
        ("datacentre220", "datacentre220", "Datacentre220"),
        ("chorus", "chorus", "Chorus"),
        ("data vault", "data-vault", "Data Vault"),
        ("goodman", "goodman-nz", "Goodman NZ"),
        ("nextdc", "nextdc", "NEXTDC"),
        ("rp financial", "rp-financial", "RP Financial"),
        ("wynyard", "rp-financial", "RP Financial"),
        ("data igloo", "data-igloo", "Data Igloo"),
        ("karioi", "data-igloo", "Data Igloo"),
    ]
    valid_ops = {o["slug"] for o in data.get("operators", [])}
    for term, slug, lbl in op_terms:
        if slug in valid_ops and re.search(r"\b" + re.escape(term) + r"\b", hay):
            add(op_url(slug), lbl)

    # Match regions
    reg_terms = [
        ("auckland", "auckland", "Auckland"),
        ("westgate", "auckland", "Auckland"),
        ("silverdale", "auckland", "Auckland"),
        ("hobsonville", "auckland", "Auckland"),
        ("penrose", "auckland", "Auckland"),
        ("southland", "southland", "Southland"),
        ("makarewa", "southland", "Southland"),
        ("invercargill", "southland", "Southland"),
        ("taranaki", "taranaki", "Taranaki"),
        ("stratford", "taranaki", "Taranaki"),
        ("hamilton", "waikato", "Waikato"),
        ("waikato", "waikato", "Waikato"),
        ("wellington", "wellington", "Wellington"),
        ("christchurch", "canterbury", "Canterbury"),
        ("canterbury", "canterbury", "Canterbury"),
        ("ruapehu", "manawatu-whanganui", "Manawatū-Whanganui"),
        ("karioi", "manawatu-whanganui", "Manawatū-Whanganui"),
    ]
    valid_regs = {r["slug"] for r in data.get("regions", [])}
    for term, slug, lbl in reg_terms:
        if slug in valid_regs and re.search(r"\b" + re.escape(term) + r"\b", hay):
            add(reg_url(slug), lbl)

    # Match key policy/grid/AI FAQs if still room
    if len(links) < 3 and any(k in hay for k in ("compact", "rules", "moratorium", "pause", "protest", "guidelines")):
        add(q_url("data-centre-rules-new-zealand"), "NZ data centre rules")
    if len(links) < 3 and any(k in hay for k in ("grid", "transpower", "bring your own power", "generation", "power", "electricity")):
        add(q_url("data-centre-electricity-demand-new-zealand"), "NZ electricity demand")
    if len(links) < 3 and any(k in hay for k in ("ai ", "ai-", "artificial intelligence")):
        add(q_url("ai-data-centres-new-zealand"), "AI data centres in NZ")
    if len(links) < 3 and any(k in hay for k in ("consent", "fast-track")):
        add(q_url("data-centre-resource-consent-nz"), "Resource consenting")
    return links


def render_news(data):
    items = sorted(data["news"], key=lambda n: n["date"], reverse=True)
    out = []
    for n in items:
        rel = _match_news_links(n, data)
        rel_html = ""
        if rel:
            rel_html = ' &middot; Related: ' + ", ".join(f'<a href="{esc(h)}">{esc(l)}</a>' for h, l in rel)
        out.append(
            '<article class="ncard">'
            f'<div class="nmeta"><time datetime="{esc(n["date"])}">{esc(fmt_date(n["date"]))}</time>'
            f'<span class="ntag">{esc(n.get("tag", ""))}</span></div>'
            f'<h3 class="nhead"><a href="{esc(n["url"])}" target="_blank" rel="noopener">{esc(n["headline"])}</a></h3>'
            f'<p class="nsum">{esc(n["summary"])}</p>'
            f'<p class="nsrc">Source: {esc(n["source_name"])}{rel_html}</p>'
            "</article>"
        )
    return "\n".join(out)


def render_explore(data):
    n = len(data["projects"]) + len(data.get("facilities", []))
    tiles = [
        (BASE + "report/", "2026 Market & Pipeline Report", "Full NZ data centre snapshot: live vs planned MW, AI builds, grid and consent bottlenecks"),
        (BASE + "questions/", "Questions answered", f'{len(data.get("faqs", []))} sourced guides covering AI campuses, colocation, power, water, consents and rules'),
        (BASE + "operators/", "Operators", f'{len(data.get("operators", []))} operators and developers, with every site they run or plan'),
        (BASE + "regions/", "Regions", f'Auckland, Hamilton, Wellington, Christchurch, Southland and more ({len(data.get("regions", []))} regions)'),
        (BASE + "updates/", "Update log", "What changed in the data, and when"),
        (BASE + CSV_NAME, "Download the data (CSV / JSON)", f"All {n} projects and facilities in CSV (and JSON below), CC BY 4.0"),
    ]
    out = []
    for href, h, sub in tiles:
        dl = ' download' if href.endswith(".csv") else ""
        out.append(f'<a class="xtile" href="{esc(href)}"{dl}><strong>{esc(h)}</strong><span>{esc(sub)}</span></a>')
    return '<div class="xgrid">' + "\n".join(out) + "</div>"


def render_facilities_table(data):
    op_map = _op_slug_map(data)
    reg_map = _reg_map(data)
    rows = []
    for f in sorted(data.get("facilities", []), key=lambda f: (-(f["capacity_mw"] or 0), f["name"])):
        op_slug = op_map.get(f["operator_group"])
        op_cell = f'<a href="{esc(op_url(op_slug))}">{esc(f["operator"])}</a>' if op_slug else esc(f["operator"])
        reg_slug = f.get("region")
        loc_cell = f'<a href="{esc(reg_url(reg_slug))}">{esc(f["location"])}</a>' if reg_slug in reg_map else esc(f["location"])
        rows.append(
            f'<tr><td><a href="{esc(rec_url(f["id"]))}">{esc(f["name"])}</a></td>'
            f'<td translate="no">{op_cell}</td><td>{loc_cell}</td>'
            f'<td class="num">{esc(f["capacity_label"])}</td>'
            f'<td><a href="{esc(f["source_url"])}" target="_blank" rel="noopener">{esc(f["source_name"])} &#8599;</a></td></tr>'
        )
    return ('<div class="tbl-wrap"><table class="dtable"><thead><tr><th>Facility</th><th>Operator</th><th>Location</th>'
            '<th>Capacity</th><th>Source</th></tr></thead><tbody>\n' + "\n".join(rows) + "\n</tbody></table></div>")


def render_ldjson(data):
    ps = data["projects"]
    recs = ps + data.get("facilities", [])
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "CollectionPage",
                "@id": URL + "#page",
                "url": URL,
                "name": "NZ Data Centres Tracker: Projects, MW & News",
                "description": "Tracker of New Zealand data centres: new-build and expansion projects with capacity in MW, status and sources, plus NZ data centre news.",
                "inLanguage": "en-NZ",
                "dateModified": data["meta"]["last_updated"],
                "isPartOf": {"@type": "WebSite", "@id": SITE + "/#website", "name": "fiolafan.com", "url": SITE + "/"},
                "about": {"@type": "Thing", "name": "Data centres in New Zealand"},
                "mainEntity": {
                    "@type": "ItemList",
                    "name": "New Zealand data centre projects",
                    "numberOfItems": len(ps),
                    "itemListElement": [
                        {"@type": "ListItem", "position": i + 1, "name": f'{p["operator"]}: {p["name"]} ({p["location"]})', "url": SITE + rec_url(p["id"])}
                        for i, p in enumerate(ps)
                    ],
                },
            },
            {
                "@type": "Dataset",
                "@id": URL + "#dataset",
                "name": "New Zealand data centre projects and facilities",
                "description": (f"Hand-compiled dataset of {len(ps)} New Zealand data centre projects (new builds and expansions) and "
                                f"{len(data.get('facilities', []))} operating facilities: operator, region, location, status, capacity in MW "
                                "as published, status notes and a public source link for every row. Updated weekly."),
                "url": URL,
                "keywords": ["New Zealand", "data centres", "data center", "Auckland", "capacity MW", "resource consent", "hyperscale"],
                "license": "https://creativecommons.org/licenses/by/4.0/",
                "isAccessibleForFree": True,
                "inLanguage": "en-NZ",
                "dateModified": data["meta"]["last_updated"],
                "spatialCoverage": {"@type": "Place", "name": "New Zealand"},
                "creator": {"@type": "Organization", "name": "fiolafan.com", "url": SITE + "/"},
                "maintainer": {"@id": SITE + "/#person"},
                "isBasedOn": SITE + "/research/nz-data-centre-development-risk/",
                "variableMeasured": ["status", "capacity_mw", "region", "operator"],
                "distribution": [
                    {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": URL + CSV_NAME},
                    {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": URL + JSON_NAME},
                ],
            },
            {
                "@type": "FAQPage",
                "@id": URL + "#faq",
                "mainEntity": [
                    {
                        "@type": "Question",
                        "name": it["q"],
                        "acceptedAnswer": {"@type": "Answer", "text": it["a"]},
                    }
                    for it in build_main_faq_items(data)
                ],
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Home", "item": SITE + "/"},
                    {"@type": "ListItem", "position": 2, "name": "New Zealand Data Centres", "item": URL},
                ],
            },
        ],
    }
    assert len(recs) >= len(ps)
    body = json.dumps(graph, indent=2, ensure_ascii=False)
    return '    <script type="application/ld+json">\n' + body + '\n    </script>'


def replace_block(text, name, content):
    pat = re.compile(rf"(<!--BEGIN:{name}-->)(.*?)(<!--END:{name}-->)", re.S)
    if not pat.search(text):
        raise SystemExit(f"marker {name} not found in {PAGE}")
    return pat.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}", text, count=1)


# ---------------------------------------------------------------- shared page shell
SUB_CSS = r"""
/* === Sub-pages (generated) === */
.dc-side .profile-section { text-align: left; margin-bottom: 28px; }
.dc-side .profile-name { font-size: 2em; line-height: 1.05; margin-bottom: 8px; }
.dc-side .profile-name a { color: var(--white); text-decoration: none; }
.dc-side .profile-title { font-size: 0.9em; margin-bottom: 0; }
.sub h1.page-title { font-size: 2.4em; text-transform: none; letter-spacing: 0.5px; }
.sub h2 { font-size: 1.55em; margin: 0 0 16px; padding-bottom: 10px; }
.sub section { margin-bottom: 38px; max-width: 62em; }
.sub p, .sub li { font-size: 1em; line-height: 1.7; }
.sub section p + p { margin-top: 10px; }
.sub a { color: var(--primary-color); }
.crumbs ol { list-style: none; display: flex; flex-wrap: wrap; gap: 6px; font-size: 0.85em; color: var(--text-light); margin-bottom: 18px; }
.crumbs li + li::before { content: '\203A'; margin-right: 6px; color: #90A4AE; }
.crumbs a { color: var(--text-light); text-decoration: none; border-bottom: 1px dotted #90A4AE; }
.answer { background: var(--white); border-left: 5px solid var(--accent-color); border-radius: 8px; box-shadow: var(--shadow); padding: 18px 22px; font-size: 1.08em; line-height: 1.7; margin: 0 0 30px; max-width: 62em; }
.answer strong.lbl { display: block; font-size: 0.75em; letter-spacing: 1.5px; text-transform: uppercase; color: var(--accent-color); margin-bottom: 4px; }
.checked { font-size: 0.88em; color: var(--text-light); margin: -4px 0 26px; }
.kv { background: var(--white); border-radius: 8px; box-shadow: var(--shadow); padding: 6px 20px; border-top: 3px solid var(--secondary-color); max-width: 62em; margin-bottom: 38px; }
.kv div { display: grid; grid-template-columns: 210px 1fr; gap: 14px; padding: 10px 0; border-bottom: 1px solid #ECEFF1; }
.kv div:last-child { border-bottom: 0; }
.kv dt { font-size: 0.8em; text-transform: uppercase; letter-spacing: 1px; color: var(--text-light); font-weight: 500; padding-top: 2px; }
.kv dd { font-size: 0.97em; color: var(--text-dark); }
.kv dd.cap { font-weight: 700; color: var(--primary-color); }
.tbl-wrap { overflow-x: auto; background: var(--white); border-radius: 8px; box-shadow: var(--shadow); }
.dtable { width: 100%; border-collapse: collapse; font-size: 0.93em; }
.dtable th { text-align: left; font-size: 0.78em; text-transform: uppercase; letter-spacing: 1px; color: var(--text-light); font-weight: 500; padding: 12px 14px; border-bottom: 2px solid var(--secondary-color); background: #F7F9FA; }
.dtable td { padding: 11px 14px; border-bottom: 1px solid #ECEFF1; vertical-align: top; line-height: 1.5; }
.dtable tr:last-child td { border-bottom: 0; }
.dtable td.num { white-space: nowrap; font-weight: 600; color: var(--primary-color); }
.dtable a { color: var(--primary-color); text-decoration: none; border-bottom: 1px dotted rgba(0,121,107,0.5); }
.timeline { list-style: none; border-left: 3px solid var(--secondary-color); padding-left: 0; margin-left: 6px; }
.timeline li { position: relative; padding: 0 0 16px 22px; }
.timeline li::before { content: ''; position: absolute; left: -8px; top: 7px; width: 13px; height: 13px; border-radius: 50%; background: var(--accent-color); border: 2px solid var(--white); }
.timeline time { display: block; font-size: 0.82em; font-weight: 700; color: var(--primary-color); letter-spacing: 0.5px; }
.sources { padding-left: 22px; font-size: 0.92em; }
.sources li { margin-bottom: 6px; scroll-margin-top: 20px; }
.sources li:target { background: #FFF3E0; }
.sources .host { color: var(--text-light); font-size: 0.9em; }
sup.cite { font-size: 0.7em; line-height: 0; margin-left: 1px; }
sup.cite a { text-decoration: none; }
.plist { list-style: none; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.plist li { background: var(--white); border-radius: 8px; box-shadow: var(--shadow); padding: 14px 16px; border-left: 4px solid var(--secondary-color); line-height: 1.5; }
.plist li.s-under_construction { border-left-color: var(--accent-color); }
.plist li.s-planned { border-left-color: #90A4AE; }
.plist li.s-operational { border-left-color: var(--primary-color); }
.plist a.t { font-weight: 700; color: var(--text-dark); text-decoration: none; }
.plist a.t:hover { color: var(--primary-color); text-decoration: underline; }
.plist .m { display: block; font-size: 0.86em; color: var(--text-light); margin-top: 3px; }
.relh { font-size: 1.05em; margin: 20px 0 10px; color: var(--text-dark); }
.relh a { color: var(--primary-color); }
.blist { padding-left: 22px; }
.blist li { margin-bottom: 8px; }
.upd { background: var(--white); border-radius: 8px; box-shadow: var(--shadow); padding: 18px 22px; margin-bottom: 18px; border-left: 4px solid var(--secondary-color); max-width: 62em; }
.upd h3 { font-size: 1.1em; margin-bottom: 8px; }
.upd time { font-size: 0.85em; font-weight: 700; color: var(--primary-color); }
.qlist { list-style: none; }
.qlist li { background: var(--white); border-radius: 8px; box-shadow: var(--shadow); padding: 16px 20px; margin-bottom: 14px; max-width: 62em; }
.qlist a { font-weight: 700; font-size: 1.05em; color: var(--text-dark); text-decoration: none; }
.qlist a:hover { color: var(--primary-color); text-decoration: underline; }
.qlist p { font-size: 0.93em; color: var(--text-light); margin-top: 4px; }
@media (max-width: 992px) {
  .dc-side { padding: 18px 20px; }
  .dc-side .profile-section { margin-bottom: 10px; }
  .dc-side .profile-name { font-size: 1.5em; }
  .dc-side .sidebar-section { margin-bottom: 10px; }
  .dc-side .sidebar-section h3 { display: none; }
  .dc-side .skill-list { display: flex; flex-wrap: wrap; gap: 6px; }
  .dc-side .skill-item { margin: 0; padding: 6px 10px; }
  .dc-side .side-related { display: none; }
  .sub h1.page-title { font-size: 1.9em; }
  .kv div { grid-template-columns: 1fr; gap: 2px; }
  .plist { grid-template-columns: 1fr; }
}

        /* === Mobile section header (dashboard + sub-pages); desktop sidebar unchanged === */
        .dc-side .side-home { display: none; }
        @media (max-width: 992px) {
          .dc-side { padding: 14px 18px 14px; }
          .dc-side .profile-section { display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 10px; text-align: left; }
          .dc-side .profile-name { font-size: 1.55em; line-height: 1.05; margin-bottom: 0; }
          .dc-side .profile-title { display: none; }
          .dc-side .side-home { display: inline-block; flex: none; font-size: 13px; font-weight: 500; color: rgba(255,255,255,0.92); text-decoration: none; padding: 4px 11px; border: 1px solid rgba(255,255,255,0.35); border-radius: 999px; line-height: 1.3; }
          .dc-side .sidebar-section { margin-bottom: 0; }
          .dc-side .sidebar-section h3 { display: none; }
          .dc-side nav.sidebar-section .skill-list { display: flex; flex-wrap: wrap; gap: 6px 8px; }
          .dc-side nav.sidebar-section .skill-item { margin: 0; padding: 5px 12px; font-size: 13px; line-height: 1.35; border-radius: 999px; border: 1px solid rgba(255,255,255,0.28); background: rgba(255,255,255,0.10); }
          .dc-side nav.sidebar-section .skill-item:nth-child(n+6) { display: none; }
          .dc-side .skill-item:hover, .dc-side .skill-item:active, .dc-side .skill-item:focus, .dc-side .skill-item:focus-within { transform: none; }
          .dc-side .side-related, .dc-side .back-link { display: none; }
          .main-content.dash { padding: 24px 18px 24px; }
          .dash header .eyebrow { margin-bottom: 6px; }
          h1.page-title { font-size: 2.2em; margin-bottom: 12px; }
          .dash .lede { font-size: 1.02em; line-height: 1.65; }
          .dash .disclaimer { margin-bottom: 18px; padding: 10px 14px; }
          .inshort { padding: 14px 16px; margin: 14px 0 18px; font-size: 0.95em; }
          .stat-row { gap: 10px; margin-bottom: 18px; }
          .stat { padding: 12px 14px; }
          html, body { overflow-x: clip; }
        }
"""

DASH_CSS = r"""
        .pname a { color: inherit; text-decoration: none; }
        .pname a:hover { color: var(--primary-color); text-decoration: underline; }
        .pop a, .ploc a { color: inherit; text-decoration: none; border-bottom: 1px dotted rgba(0,121,107,0.4); }
        .pop a:hover, .ploc a:hover { color: var(--primary-color); border-bottom-style: solid; }
        .nsrc a { color: var(--primary-color); text-decoration: none; border-bottom: 1px dotted rgba(0,121,107,0.45); }
        .nsrc a:hover { border-bottom-style: solid; }
        .pmore { color: var(--accent-color); font-weight: 600; text-decoration: none; align-self: flex-start; margin: 2px 0 2px; }
        .pmore:hover { text-decoration: underline; }
        .chart-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; margin: 0 0 26px; }
        .chart-card { background: var(--white); border-radius: 8px; box-shadow: var(--shadow); padding: 18px 20px 14px; border-top: 3px solid var(--primary-color); margin: 0; }
        .chart-card h3 { font-size: 1.02em; font-weight: 700; color: var(--primary-color); margin: 0 0 8px; }
        .chart-svg { width: 100%; height: auto; display: block; font-family: 'Roboto', sans-serif; }
        .chart-legend { display: flex; gap: 16px; font-size: 0.8em; color: var(--text-light); margin: 0 0 6px; }
        .chart-legend span { display: inline-flex; align-items: center; gap: 6px; }
        .chart-legend span::before { content: ''; width: 11px; height: 11px; border-radius: 2px; display: inline-block; }
        .chart-legend .lg-op::before { background: #00796B; }
        .chart-legend .lg-pl::before { background: #FF6F00; }
        .chart-cap { font-size: 0.8em; color: var(--text-light); line-height: 1.5; margin-top: 8px; }
        .xgrid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
        .xtile { display: block; background: var(--white); border-radius: 8px; box-shadow: var(--shadow); padding: 16px 18px; border-top: 3px solid var(--secondary-color); text-decoration: none; color: var(--text-dark); }
        .xtile strong { display: block; color: var(--primary-color); margin-bottom: 4px; }
        .xtile span { font-size: 0.88em; color: var(--text-light); line-height: 1.5; }
        .xtile:hover { border-top-color: var(--accent-color); }
        .tbl-wrap { overflow-x: auto; background: var(--white); border-radius: 8px; box-shadow: var(--shadow); }
        .dtable { width: 100%; border-collapse: collapse; font-size: 0.92em; }
        .dtable th { text-align: left; font-size: 0.78em; text-transform: uppercase; letter-spacing: 1px; color: var(--text-light); font-weight: 500; padding: 12px 14px; border-bottom: 2px solid var(--secondary-color); background: #F7F9FA; }
        .dtable td { padding: 10px 14px; border-bottom: 1px solid #ECEFF1; vertical-align: top; }
        .dtable td.num { white-space: nowrap; font-weight: 600; color: var(--primary-color); }
        .dtable a { color: var(--primary-color); text-decoration: none; border-bottom: 1px dotted rgba(0,121,107,0.5); }
        @media (max-width: 992px) { .xgrid, .chart-grid { grid-template-columns: 1fr; } }
"""

BASE_CSS = ROOT / "scripts" / "base.css"


def extract_style(page):
    if BASE_CSS.exists():
        base = BASE_CSS.read_text(encoding="utf-8")
    else:
        m = re.search(r"<style>(.*?)</style>", page, re.S)
        base = m.group(1) if m else ""
    base = base.replace(DASH_CSS, "")
    return base.strip() + "\n" + DASH_CSS + SUB_CSS


def extract_analytics(page):
    m = re.search(r"(<script>\s*!function\(t,e\).*?</script>)", page, re.S)
    return m.group(1) if m else ""


def extract_footer(page):
    m = re.search(r"(<footer>.*?</footer>)", page, re.S)
    return m.group(1)


class Shell:
    def __init__(self, page):
        self.analytics = extract_analytics(page)
        # Same footer markup as the rest of the site, without the personal name line.
        self.footer = ('<footer>\n        <p>&copy; 2026 fiolafan.com &bull; <a href="/" style="color: var(--primary-color);">Home</a> &bull; '
                       f'<a href="{BASE}" style="color: var(--primary-color);">NZ data centres</a> &bull; '
                       f'<a href="{BASE}report/" style="color: var(--primary-color);">2026 Report</a> &bull; '
                       '<a href="/research/nz-data-centre-development-risk/" style="color: var(--primary-color);">Research</a></p>\n    </footer>')

    def sidebar(self):
        items = [
            (BASE, "Dashboard"),
            (BASE + "report/", "2026 Report"),
            (BASE + "questions/", "Questions"),
            (BASE + "operators/", "Operators"),
            (BASE + "regions/", "Regions"),
            (BASE + "updates/", "Updates"),
            (BASE + CSV_NAME, "Download CSV"),
            (BASE + JSON_NAME, "Download JSON"),
        ]
        lis = "".join(f'<li class="skill-item"><a class="toc-link" href="{h}">{t}</a></li>' for h, t in items)
        return (
            '<aside class="sidebar dc-side">\n'
            '        <div class="profile-section">\n'
            f'            <p class="profile-name"><a href="{BASE}">NZ Data Centres</a></p>\n'
            '            <p class="profile-title">Projects, operators, consents and power, compiled from public sources</p>\n'
            '            <a class="side-home" href="/">&larr; Home</a>\n'
            '        </div>\n'
            f'        <nav class="sidebar-section" aria-label="Section"><h3>Explore</h3><ul class="skill-list">{lis}</ul></nav>\n'
            '        <div class="sidebar-section side-related"><h3>Related</h3><ul class="skill-list"><li class="skill-item">'
            '<a class="toc-link" href="/research/nz-data-centre-development-risk/">Research: data centre development risk</a></li></ul></div>\n'
            '        <p class="back-link"><a href="/">&larr; fiolafan.com home</a></p>\n'
            '    </aside>'
        )

    def render(self, path, title, desc, body, ld, crumbs):
        canonical = SITE + path
        crumb_ld = {
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "name": n, "item": SITE + h}
                for i, (h, n) in enumerate(crumbs)
            ],
        }
        graph = {"@context": "https://schema.org", "@graph": ld + [crumb_ld]}
        crumb_html = "".join(
            (f'<li><a href="{esc(h)}">{esc(n)}</a></li>' if i < len(crumbs) - 1 else f'<li aria-current="page">{esc(n)}</li>')
            for i, (h, n) in enumerate(crumbs)
        )
        return f"""<!DOCTYPE html>
<html lang="en-NZ">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{esc(title)}</title>
    <meta name="description" content="{esc(desc)}">
    <link rel="canonical" href="{esc(canonical)}">
    <link rel="icon" href="/favicon.ico" sizes="any">
    <link rel="icon" type="image/png" sizes="32x32" href="/assets/favicon-32.png">
    <link rel="apple-touch-icon" href="/apple-touch-icon.png">
    <meta property="og:title" content="{esc(title)}">
    <meta property="og:description" content="{esc(desc)}">
    <meta property="og:type" content="article">
    <meta property="og:url" content="{esc(canonical)}">
    <meta property="og:locale" content="en_NZ">
    <meta property="og:image" content="{SITE}/assets/og-nz-data-centres.png">
    <meta property="og:image:alt" content="New Zealand Data Centres Tracker">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:image" content="{SITE}/assets/og-nz-data-centres.png">
    <script type="application/ld+json">
{json.dumps(graph, indent=1, ensure_ascii=False)}
    </script>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Roboto:wght@300;400;500;700&family=Saira+Extra+Condensed:wght@500;700&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="{BASE}site.css">
{self.analytics}
</head>
<body>
    {self.sidebar()}

    <main class="main-content dash sub">
        <nav class="crumbs" aria-label="Breadcrumb"><ol>{crumb_html}</ol></nav>
{body}
    </main>

    {self.footer}
</body>
</html>
"""


def sources_html(sources):
    lis = []
    for i, s in enumerate(sources, 1):
        host = urlparse(s["url"]).netloc.replace("www.", "")
        lis.append(f'<li id="src-{i}"><a href="{esc(s["url"])}" target="_blank" rel="noopener">{esc(s["name"])}</a> <span class="host">{esc(host)}</span></li>')
    return '<section id="sources"><h2>Sources</h2><ol class="sources">' + "".join(lis) + "</ol></section>"


def plist(ctx, recs):
    out = []
    for r in recs:
        meta = f'{r["operator"]} · {r["location"]} · {status_label(ctx.data, r["status"])} · {r["capacity_label"] or "n/a"}'
        out.append(f'<li class="s-{esc(r["status"])}"><a class="t" href="{esc(rec_url(r["id"]))}">{esc(r["name"])}</a>'
                   f'<span class="m">{esc(meta)}</span></li>')
    return '<ul class="plist">' + "".join(out) + "</ul>"


def sort_recs(recs):
    order = {s: i for i, s in enumerate(STATUS_ORDER)}
    return sorted(recs, key=lambda r: (order.get(r["status"], 9), -(r["capacity_mw"] or 0), r["name"]))


# ---------------------------------------------------------------- page builders
def build_record(ctx, shell, r):
    d = ctx.data
    srcs = r.get("sources") or [{"name": r["source_name"], "url": r["source_url"]}]
    n = len(srcs)
    w = r["id"]
    op = ctx.op_by_group[r["operator_group"]]
    reg = ctx.regs[r["region"]]
    kind = "Project" if r["record_type"] == "project" else "Operating facility"
    st = status_label(d, r["status"])
    title = r.get("seo_title") or f'{r["operator"]} {r["name"]} data centre'
    h1 = r.get("h1") or title
    body = []
    body.append('        <header>')
    body.append(f'            <p class="eyebrow">{esc(kind)} &middot; {esc(st)} &middot; {esc(reg["name"])}</p>')
    body.append(f'            <h1 class="page-title">{esc(h1)}</h1>')
    body.append(f'            <p class="lede">{ctx.rich(r.get("summary") or r["status_note"], n, w)}</p>')
    chk = f'Last checked against sources: {fmt_date(r.get("last_checked") or d["meta"]["last_updated"])}'
    if r.get("last_update"):
        chk += f' &middot; Latest dated development: {esc(fmt_pdate(r["last_update"]))}'
    body.append(f'            <p class="checked">{chk}</p>')
    body.append('        </header>')
    rows = [
        ("Operator", f'<a href="{esc(op_url(op["slug"]))}" translate="no">{esc(r["operator"])}</a>'),
        ("Owner", ctx.rich(r.get("owner"), n, w)),
        ("Location", esc(r["location"]) + f' (<a href="{esc(reg_url(reg["slug"]))}">{esc(reg["name"])}</a>)'),
        ("Type", esc(r["type"])),
        ("Status", f'{esc(st)}. {esc(r["status_note"])}'),
        ("Headline capacity", f'<span>{esc(r["capacity_label"] or "n/a")}</span>'),
    ]
    if r.get("target"):
        rows.append(("Target", esc(r["target"])))
    kv = "".join(
        f'<div><dt>{k}</dt><dd{" class=\"cap\"" if k == "Headline capacity" else ""}>{v}</dd></div>' for k, v in rows
    )
    body.append(f'        <dl class="kv" aria-label="Key facts">{kv}</dl>')
    stages = r.get("capacity_stages") or []
    if stages:
        trs = "".join(f'<tr><td>{esc(s["stage"])}</td><td class="num">{ctx.rich(s["value"], n, w)}</td></tr>' for s in stages)
        body.append('        <section id="capacity"><h2>Capacity by stage</h2>'
                    '<div class="tbl-wrap"><table class="dtable"><thead><tr><th>Stage or measure</th><th>Figure</th></tr></thead>'
                    f'<tbody>{trs}</tbody></table></div>'
                    f'<p class="section-note" style="margin-top:12px">{esc(r.get("capacity_note") or d["meta"]["capacity_note"])}</p></section>')
    undisclosed = []
    if r.get("consent"):
        body.append(f'        <section id="consent"><h2>Consent and approvals</h2><p>{ctx.rich(r.get("consent"), n, w)}</p></section>')
    else:
        undisclosed.append("Consent and approvals")
    if r.get("contractor"):
        body.append(f'        <section id="construction"><h2>Construction and contractors</h2><p>{ctx.rich(r.get("contractor"), n, w)}</p></section>')
    else:
        undisclosed.append("Construction and contractors")
    tl = r.get("timeline") or []
    if tl:
        lis = "".join(f'<li><time>{esc(fmt_pdate(t["date"]))}</time><span>{ctx.rich(t["text"], n, w)}</span></li>' for t in tl)
        body.append(f'        <section id="timeline"><h2>Timeline</h2><ol class="timeline">{lis}</ol></section>')
    else:
        undisclosed.append("Project timeline")
    if r.get("power"):
        body.append(f'        <section id="power"><h2>Power and grid connection</h2><p>{ctx.rich(r.get("power"), n, w)}</p></section>')
    else:
        undisclosed.append("Power and grid connection")
    if undisclosed:
        items = ", ".join(undisclosed)
        body.append(
            f'        <section id="coverage"><h2>Public-source coverage</h2>'
            f'<p>The following details are not publicly disclosed in the cited primary sources: {esc(items)}. '
            f'This tracker records only verifiable public disclosures rather than estimates.</p></section>'
        )
    body.append("        " + sources_html(srcs))
    # related
    same_op = [x for x in ctx.records.values() if x["operator_group"] == r["operator_group"] and x["id"] != r["id"]]
    same_reg = [x for x in ctx.records.values() if x["region"] == r["region"] and x["id"] != r["id"] and x not in same_op]
    rel = []
    if same_op:
        rel.append(f'<h3 class="relh">More from <a href="{esc(op_url(op["slug"]))}" translate="no">{esc(op["name"])}</a></h3>' + plist(ctx, sort_recs(same_op)[:6]))
    if same_reg:
        rel.append(f'<h3 class="relh">Other data centres in <a href="{esc(reg_url(reg["slug"]))}">{esc(reg["name"])}</a></h3>' + plist(ctx, sort_recs(same_reg)[:6]))
    qs = [ctx.faqs[q] for q in r.get("related_faqs", []) if q in ctx.faqs]
    if qs:
        rel.append('<h3 class="relh">Related questions</h3><ul class="blist">' + "".join(
            f'<li><a href="{esc(q_url(q["slug"]))}">{esc(q["question"])}</a></li>' for q in qs) + "</ul>")
    body.append('        <section id="related"><h2>Related</h2>' + "".join(rel) + "</section>")
    body.append(f'        <p class="notes">Compiled from the public sources listed above. Where a fact is not in a public source it is marked &ldquo;not publicly disclosed&rdquo; rather than estimated. The full dataset is available as <a href="{BASE}{CSV_NAME}" download>CSV</a> or <a href="{BASE}{JSON_NAME}" download>JSON</a>.</p>')
    path = rec_url(r["id"])
    raw_desc = r.get("meta_description") or (r.get("summary") or r["status_note"])
    if not r.get("meta_description"):
        plain = strip_markup(raw_desc)
        if len(plain) < 100:
            cap_str = r["capacity_label"] or "capacity not disclosed"
            raw_desc = f'{plain} Located in {r["location"]} ({reg["name"]}); status: {st.lower()}, {cap_str}. Tracked with consent, grid and source links.'
    desc = meta_desc(raw_desc)
    place = {"@type": "Place", "name": f'{r["operator"]} {r["name"]}',
             "address": {"@type": "PostalAddress", "addressLocality": r["location"], "addressCountry": "NZ"}}
    ld = [{"@type": "WebPage", "@id": SITE + path + "#page", "url": SITE + path, "name": title, "description": desc,
           "inLanguage": "en-NZ", "dateModified": r.get("last_checked") or d["meta"]["last_updated"],
           "isPartOf": {"@id": URL + "#page"}, "about": place}]
    crumbs = [("/", "Home"), (BASE, "NZ data centres"), (reg_url(reg["slug"]), reg["name"]), (path, r["name"])]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, crumbs)


def glance_html(ctx, recs, label, kind="region", slug=None):
    """Data-driven summary, related news and cross-links so region/operator pages stay informative and well-linked."""
    if not recs:
        return ""
    parts = []
    for sid in STATUS_ORDER:
        part = [x for x in recs if x["status"] == sid]
        if part:
            m = total_mw(part)
            parts.append(f'{len(part)} {esc(status_label(ctx.data, sid).lower())}' + (f' ({fmt_mw(m)} MW published, mixed measures)' if m else ''))
    ops = sorted({x["operator_group"] for x in recs})
    regs = sorted({x["region"] for x in recs})
    out = ['        <section><h2>At a glance</h2>']
    if kind == "operator":
        reg_links = ", ".join(f'<a href="{esc(reg_url(rg))}">{esc(ctx.regs[rg]["name"])}</a>' for rg in regs if rg in ctx.regs)
        out.append(
            f'<p>{esc(label)} has {len(recs)} tracked site{"s" if len(recs)!=1 else ""} and project{"s" if len(recs)!=1 else ""} '
            f'across {len(regs)} New Zealand region{"s" if len(regs)!=1 else ""} ({reg_links}): ' + "; ".join(parts) + '.</p>'
        )
    else:
        op_links = ", ".join(f'<a href="{esc(op_url(ctx.op_by_group[o]["slug"]))}" translate="no">{esc(o)}</a>' for o in ops if o in ctx.op_by_group)
        out.append(
            f'<p>{esc(label)} currently lists {len(recs)} tracked site{"s" if len(recs)!=1 else ""} and project{"s" if len(recs)!=1 else ""} '
            f'from {len(ops)} operator{"s" if len(ops)!=1 else ""} ({op_links}): ' + "; ".join(parts) + '.</p>'
        )
    out.append(
        '<p>Capacity figures are included only where an operator, regulator or council has published a megawatt (MW) value. '
        'Substation MVA ratings are never summed with MW, and unpublished values remain labelled &ldquo;Not publicly disclosed&rdquo;. '
        f'You can download the full dataset as <a href="{BASE}{CSV_NAME}" download>CSV</a> or <a href="{BASE}{JSON_NAME}" download>JSON</a> (CC BY 4.0), '
        'or read the accompanying <a href="/research/nz-data-centre-development-risk/">New Zealand data centre development risk research</a>.</p>'
    )
    # Related news items mentioning this operator or region
    target_href = (op_url(slug) if kind == "operator" else reg_url(slug)) if slug else None
    if target_href:
        rel_news = []
        for n in sorted(ctx.data.get("news", []), key=lambda x: x["date"], reverse=True):
            matched_hrefs = {h for h, _ in _match_news_links(n, ctx.data)}
            if target_href in matched_hrefs:
                rel_news.append(n)
            if len(rel_news) >= 4:
                break
        if rel_news:
            nlis = "".join(
                f'<li><strong>{esc(fmt_date(n["date"]))}</strong> &mdash; '
                f'<a href="{esc(n["url"])}" target="_blank" rel="noopener">{esc(n["headline"])}</a> '
                f'({esc(n["source_name"])})</li>'
                for n in rel_news
            )
            out.append(f'<h3>Recent related news</h3><ul class="blist">{nlis}</ul>')
    # Cross-links to other regions (on region pages) or key FAQs
    if kind == "region":
        other_regs = [g for g in ctx.regs.values() if g["slug"] != slug]
        if other_regs:
            rlis = " &middot; ".join(f'<a href="{esc(reg_url(g["slug"]))}">{esc(g["name"])}</a>' for g in other_regs)
            out.append(f'<h3>Other New Zealand regions</h3><p>{rlis} &middot; <a href="{BASE}regions/">All regions</a></p>')
    faqs = "".join(f'<li><a href="{esc(q_url(q["slug"]))}">{esc(q["question"])}</a></li>' for q in list(ctx.faqs.values())[:5])
    out.append(f'<h3>Related questions</h3><ul class="blist">{faqs}</ul></section>')
    return "\n".join(out)


def build_operator(ctx, shell, o):
    recs = sort_recs([x for x in ctx.records.values() if x["operator_group"] == o["group"]])
    n = len(o.get("sources", []))
    mw = total_mw(recs)
    projects = [x for x in recs if x["record_type"] == "project"]
    facs = [x for x in recs if x["record_type"] == "facility"]
    _nm = o["name"]
    if re.search(r'data\s*cent', _nm, re.I):
        title = f'{_nm}: NZ sites, projects and capacity'
    else:
        title = f'{_nm} data centres in NZ: sites and capacity'
        if len(title) > 60:
            title = f'{_nm}: NZ data centres & capacity'
    desc = meta_desc(f'{len(recs)} {o["name"]} data centre sites and projects in New Zealand, with status, capacity, consent and source links. ' + strip_markup(o["about"]))
    body = ['        <header>',
            '            <p class="eyebrow">Operator</p>',
            f'            <h1 class="page-title"><span translate="no">{esc(o["name"])}</span>' + ('' if re.search(r'data\s*cent', o["name"], re.I) else ' data centres') + ' in New Zealand</h1>',
            f'            <p class="lede">{ctx.rich(o["about"], n, o["slug"])}</p>',
            f'            <p class="checked">{len(projects)} project{"s" if len(projects)!=1 else ""} and {len(facs)} operating facilit{"ies" if len(facs)!=1 else "y"} listed'
            + (f' &middot; {fmt_mw(mw)} MW published in total (mixed measures)' if mw else '') + '</p>',
            '        </header>']
    if facs:
        body.append('        <section><h2>Operating facilities</h2>' + plist(ctx, facs) + '</section>')
    if projects:
        body.append('        <section><h2>Projects</h2>' + plist(ctx, projects) + '</section>')
    body.append(glance_html(ctx, recs, o["name"], kind="operator", slug=o["slug"]))
    if o.get("website"):
        body.append(f'        <section><h2>Official site</h2><p><a href="{esc(o["website"])}" target="_blank" rel="noopener nofollow">{esc(urlparse(o["website"]).netloc)}</a></p></section>')
    if o.get("sources"):
        body.append("        " + sources_html(o["sources"]))
    path = op_url(o["slug"])
    ld = [{"@type": "CollectionPage", "url": SITE + path, "name": title, "description": desc, "inLanguage": "en-NZ",
           "dateModified": ctx.data["meta"]["last_updated"], "isPartOf": {"@id": URL + "#page"},
           "about": {"@type": "Organization", "name": o["name"]},
           "mainEntity": {"@type": "ItemList", "numberOfItems": len(recs), "itemListElement": [
               {"@type": "ListItem", "position": i + 1, "name": x["name"], "url": SITE + rec_url(x["id"])} for i, x in enumerate(recs)]}}]
    crumbs = [("/", "Home"), (BASE, "NZ data centres"), (BASE + "operators/", "Operators"), (path, o["name"])]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, crumbs)


def build_region(ctx, shell, g):
    recs = sort_recs([x for x in ctx.records.values() if x["region"] == g["slug"]])
    n = len(g.get("sources", []))
    title = g.get("seo_title") or g["h1"]
    intro_plain = strip_markup(g["intro"])
    if len(intro_plain) < 110:
        intro_plain = f'{intro_plain} {len(recs)} tracked sites and projects in {g["name"]} with capacity, status and public sources.'
    desc = meta_desc(intro_plain)
    ops = sorted({x["operator_group"] for x in recs})
    body = ['        <header>',
            '            <p class="eyebrow">Region</p>',
            f'            <h1 class="page-title">{esc(g["h1"])}</h1>',
            f'            <p class="lede">{ctx.rich(g["intro"], n, g["slug"])}</p>',
            f'            <p class="checked">{len(recs)} sites and projects listed &middot; Operators: ' +
            ", ".join(f'<a href="{esc(op_url(ctx.op_by_group[o]["slug"]))}" translate="no">{esc(o)}</a>' for o in ops) + '</p>',
            '        </header>']
    for sid in STATUS_ORDER:
        part = [x for x in recs if x["status"] == sid]
        if part:
            body.append(f'        <section><h2>{esc(status_label(ctx.data, sid))}</h2>' + plist(ctx, part) + '</section>')
    body.append(glance_html(ctx, recs, g["name"], kind="region", slug=g["slug"]))
    if g.get("sources"):
        body.append("        " + sources_html(g["sources"]))
    path = reg_url(g["slug"])
    ld = [{"@type": "CollectionPage", "url": SITE + path, "name": title, "description": desc, "inLanguage": "en-NZ",
           "dateModified": ctx.data["meta"]["last_updated"], "isPartOf": {"@id": URL + "#page"},
           "about": {"@type": "Place", "name": g["name"] + ", New Zealand"},
           "mainEntity": {"@type": "ItemList", "numberOfItems": len(recs), "itemListElement": [
               {"@type": "ListItem", "position": i + 1, "name": x["name"], "url": SITE + rec_url(x["id"])} for i, x in enumerate(recs)]}}]
    crumbs = [("/", "Home"), (BASE, "NZ data centres"), (BASE + "regions/", "Regions"), (path, g["name"])]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, crumbs)


def build_faq(ctx, shell, q):
    n = len(q["sources"])
    w = q["slug"]
    body = ['        <header>',
            '            <p class="eyebrow">Question</p>',
            f'            <h1 class="page-title">{esc(q["question"])}</h1>',
            '        </header>',
            f'        <div class="answer"><strong class="lbl">Short answer</strong>{ctx.rich(q["answer"], n, w)}</div>']
    for s in q["sections"]:
        inner = ""
        for p in s.get("paras", []):
            inner += f"<p>{ctx.rich(p, n, w)}</p>"
        if s.get("list"):
            inner += '<ul class="blist">' + "".join(f"<li>{ctx.rich(li, n, w)}</li>" for li in s["list"]) + "</ul>"
        body.append(f'        <section><h2>{esc(s["h2"])}</h2>{inner}</section>')
    rel = [ctx.records[x] for x in q.get("related", []) if x in ctx.records]
    others = [x for x in ctx.faqs.values() if x["slug"] != q["slug"]]
    relhtml = ""
    if rel:
        relhtml += '<h3 class="relh">Projects and facilities mentioned</h3>' + plist(ctx, rel)
    relhtml += '<h3 class="relh">Other questions</h3><ul class="blist">' + "".join(
        f'<li><a href="{esc(q_url(x["slug"]))}">{esc(x["question"])}</a></li>' for x in others) + "</ul>"
    body.append("        " + sources_html(q["sources"]))
    body.append(f'        <section id="related"><h2>Related</h2>{relhtml}</section>')
    path = q_url(q["slug"])
    title = q["seo_title"]
    desc = meta_desc(q["meta_description"])
    ans = strip_markup(ctx.rich(q["answer"], n, w))
    ans = re.sub(r"<[^>]+>", "", html.unescape(ans))
    ans = re.sub(r"\s*\[\d+\]", "", ans)
    ld = [{"@type": "FAQPage", "url": SITE + path, "name": title, "inLanguage": "en-NZ",
           "dateModified": ctx.data["meta"]["last_updated"], "isPartOf": {"@id": URL + "#page"},
           "mainEntity": [{"@type": "Question", "name": q["question"],
                           "acceptedAnswer": {"@type": "Answer", "text": ans}}]}]
    crumbs = [("/", "Home"), (BASE, "NZ data centres"), (BASE + "questions/", "Questions"), (path, q["question"])]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, crumbs)


def build_hub_operators(ctx, shell):
    s = compute_stats(ctx.data)
    rows = []
    for o in sorted(ctx.ops.values(), key=lambda o: o["name"].lower()):
        recs = [x for x in ctx.records.values() if x["operator_group"] == o["group"]]
        mw = total_mw(recs)
        reg_links = ", ".join(
            f'<a href="{esc(reg_url(rg))}">{esc(ctx.regs[rg]["name"])}</a>'
            for rg in sorted({x["region"] for x in recs}) if rg in ctx.regs
        )
        rows.append(f'<tr><td><a href="{esc(op_url(o["slug"]))}" translate="no">{esc(o["name"])}</a></td>'
                    f'<td class="num">{len(recs)}</td><td class="num">{fmt_mw(mw) + " MW" if mw else "n/a"}</td>'
                    f'<td>{reg_links}</td></tr>')
    faqs = "".join(f'<li><a href="{esc(q_url(q["slug"]))}">{esc(q["question"])}</a></li>' for q in list(ctx.faqs.values())[:5])
    body = ['        <header><p class="eyebrow">Operators</p><h1 class="page-title">New Zealand data centre operators and developers</h1>',
            f'        <p class="lede">Every operator and developer in this dataset ({len(ctx.ops)} organisations across {s["n_total"]} tracked sites and projects), with published megawatt capacity and regional footprint. Capacity figures mix IT load, design capacity and campus potential, so totals are indicative only.</p></header>',
            '        <section><div class="tbl-wrap"><table class="dtable"><thead><tr><th>Operator</th><th>Sites and projects</th><th>Published MW</th><th>Regions</th></tr></thead><tbody>'
            + "".join(rows) + '</tbody></table></div></section>',
            '        <section><h2>How operators are tracked</h2>'
            '<p>This directory covers hyperscale cloud operators (such as Microsoft and Amazon Web Services), wholesale and colocation data centre operators (including CDC Data Centres, DCI Data Centers, TenPeaks Data Centres, Datacom, Data Vault and NEXTDC), and infrastructure developers advancing large-scale campuses in New Zealand (such as Datagrid, Goodman NZ, RP Financial and Data Igloo).</p>'
            '<p>Each operator page links to every publicly disclosed operating facility, expansion and new-build project, along with primary sources. Where an operator does not publish a megawatt rating, the figure is recorded as &ldquo;Not publicly disclosed&rdquo; rather than estimated, and substation MVA ratings are never added to MW. '
            f'Explore the full <a href="{BASE}">project tracker</a>, browse <a href="{BASE}regions/">data centres by region</a>, or download the dataset as <a href="{BASE}{CSV_NAME}" download>CSV</a> / <a href="{BASE}{JSON_NAME}" download>JSON</a>.</p>'
            f'<h3>Related questions</h3><ul class="blist">{faqs}</ul></section>']
    path = BASE + "operators/"
    title = "New Zealand Data Centre Operators and Developers (2026 List)"
    desc = meta_desc(f"List of {len(ctx.ops)} New Zealand data centre operators and developers, including CDC, Datacom, Microsoft, AWS, TenPeaks and Datagrid, with sites and capacity.")
    ld = [{"@type": "CollectionPage", "url": SITE + path, "name": title, "description": desc, "inLanguage": "en-NZ",
           "dateModified": ctx.data["meta"]["last_updated"], "isPartOf": {"@id": URL + "#page"}}]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, [("/", "Home"), (BASE, "NZ data centres"), (path, "Operators")])


def build_hub_regions(ctx, shell):
    s = compute_stats(ctx.data)
    lis = []
    for g in ctx.regs.values():
        recs = [x for x in ctx.records.values() if x["region"] == g["slug"]]
        mw = total_mw(recs)
        lis.append(f'<li class="s-operational"><a class="t" href="{esc(reg_url(g["slug"]))}">{esc(g["name"])}</a>'
                   f'<span class="m">{len(recs)} sites and projects &middot; {fmt_mw(mw) + " MW published" if mw else "capacity not disclosed"}</span></li>')
    faqs = "".join(f'<li><a href="{esc(q_url(q["slug"]))}">{esc(q["question"])}</a></li>' for q in list(ctx.faqs.values())[:5])
    body = ['        <header><p class="eyebrow">Regions</p><h1 class="page-title">Data centres by region in New Zealand</h1>',
            f'        <p class="lede">Find New Zealand data centre projects and operating facilities across {len(ctx.regs)} regions, from Auckland and Hamilton to Wellington, Christchurch and Southland.</p></header>',
            '        <section><ul class="plist">' + "".join(lis) + '</ul></section>',
            '        <section><h2>Regional distribution across New Zealand</h2>'
            f'<p>New Zealand&rsquo;s existing commercial and hyperscale data centre footprint is concentrated in <a href="{esc(reg_url("auckland"))}">Auckland</a> ({s["n_akl_fs"]} operating entries and {s["n_akl_ps"]} tracked projects), supported by secondary colocation hubs in <a href="{esc(reg_url("waikato"))}">Hamilton (Waikato)</a>, <a href="{esc(reg_url("wellington"))}">Wellington</a> and <a href="{esc(reg_url("canterbury"))}">Christchurch (Canterbury)</a>.</p>'
            f'<p>Larger greenfield proposals are increasingly looking beyond Auckland toward regions with available land, cooling advantages and renewable electricity generation or grid access, notably <a href="{esc(reg_url("southland"))}">Southland</a> (Datagrid&rsquo;s Makarewa campus), <a href="{esc(reg_url("taranaki"))}">Taranaki</a> (the proposed Stratford campus) and <a href="{esc(reg_url("manawatu-whanganui"))}">Manawatū-Whanganui</a> (Karioi). '
            f'Browse <a href="{BASE}operators/">all {len(ctx.ops)} operators</a>, return to the <a href="{BASE}">NZ data centres tracker</a>, or read the <a href="/research/nz-data-centre-development-risk/">development risk research</a>.</p>'
            f'<h3>Related questions</h3><ul class="blist">{faqs}</ul></section>']
    path = BASE + "regions/"
    title = "Data Centres by Region in New Zealand: Auckland to Southland"
    desc = "New Zealand data centres by region: Auckland, Waikato, Wellington, Canterbury, Southland, Taranaki and Manawatū-Whanganui, with sites and capacity."
    ld = [{"@type": "CollectionPage", "url": SITE + path, "name": title, "description": desc, "inLanguage": "en-NZ",
           "dateModified": ctx.data["meta"]["last_updated"], "isPartOf": {"@id": URL + "#page"}}]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, [("/", "Home"), (BASE, "NZ data centres"), (path, "Regions")])


def build_hub_questions(ctx, shell):
    lis = []
    for q in ctx.faqs.values():
        short = re.sub(r"\s*\[\d+\]", "", strip_markup(q["answer"]))
        lis.append(f'<li><a href="{esc(q_url(q["slug"]))}">{esc(q["question"])}</a><p>{esc(short)}</p></li>')
    body = ['        <header><p class="eyebrow">Questions</p><h1 class="page-title">New Zealand data centres: questions answered</h1>',
            '        <p class="lede">Short, sourced answers to common questions about data centres in New Zealand. Each answer links to the projects and sources behind it.</p></header>',
            '        <section><ul class="qlist">' + "".join(lis) + '</ul></section>']
    path = BASE + "questions/"
    title = "New Zealand Data Centres: Questions Answered"
    desc = "Sourced answers on New Zealand data centres: how many there are, the largest, Microsoft and AWS locations, construction in Auckland, power, consents and rules."
    ld = [{"@type": "CollectionPage", "url": SITE + path, "name": title, "description": desc, "inLanguage": "en-NZ",
           "dateModified": ctx.data["meta"]["last_updated"], "isPartOf": {"@id": URL + "#page"}}]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, [("/", "Home"), (BASE, "NZ data centres"), (path, "Questions")])


def build_updates(ctx, shell):
    ups = sorted(ctx.data.get("updates", []), key=lambda u: u["date"], reverse=True)
    arts = []
    for u in ups:
        items = "".join(f"<li>{ctx.rich(i, 0, 'updates')}</li>" for i in u.get("items", []))
        arts.append(f'<article class="upd" id="u-{esc(u["date"])}"><time datetime="{esc(u["date"])}">{esc(fmt_date(u["date"]))}</time>'
                    f'<h3>{esc(u["title"])}</h3><ul class="blist">{items}</ul></article>')
    body = ['        <header><p class="eyebrow">Update log</p><h1 class="page-title">NZ data centre tracker: updates</h1>',
            '        <p class="lede">A dated record of changes to the dataset: new projects, status changes, corrected figures and new pages. Dates are New Zealand time.</p></header>',
            '        <section>' + "".join(arts) + '</section>']
    path = BASE + "updates/"
    title = "NZ Data Centre Tracker: Update Log"
    latest = fmt_date(ups[0]["date"]) if ups else ""
    desc = f"Dated log of changes to the New Zealand data centre tracker: new projects, status changes and corrections. Latest update {latest}."
    ld = [{"@type": "WebPage", "url": SITE + path, "name": title, "description": desc, "inLanguage": "en-NZ",
           "dateModified": ups[0]["date"] if ups else ctx.data["meta"]["last_updated"],
           "isPartOf": {"@id": URL + "#page"}}]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, [("/", "Home"), (BASE, "NZ data centres"), (path, "Updates")])


# ---------------------------------------------------------------- csv, sitemap
CSV_FIELDS = ["record_type", "id", "name", "operator", "operator_group", "region", "location", "type", "status",
              "capacity_mw", "capacity_label", "capacity_note", "status_note", "target", "last_update", "last_checked",
              "source_name", "source_url", "page_url"]


def write_csv(ctx):
    path = SECTION / CSV_NAME
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in ctx.data["projects"] + ctx.data.get("facilities", []):
            row = dict(r)
            row["region"] = ctx.regs[r["region"]]["name"]
            row["page_url"] = SITE + rec_url(r["id"])
            row["capacity_mw"] = "" if r.get("capacity_mw") is None else r["capacity_mw"]
            w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in CSV_FIELDS})
    return path



def write_json(ctx):
    path = SECTION / JSON_NAME
    s = compute_stats(ctx.data)
    records = []
    for r in ctx.data["projects"] + ctx.data.get("facilities", []):
        row = dict(r)
        row["region"] = ctx.regs[r["region"]]["name"]
        row["page_url"] = SITE + rec_url(r["id"])
        records.append({k: row.get(k) for k in CSV_FIELDS})
    payload = {
        "title": "New Zealand Data Centres Tracker",
        "url": URL,
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "last_updated": ctx.data["meta"]["last_updated"],
        "capacity_note": ctx.data["meta"]["capacity_note"],
        "summary": {
            "total_records": s["n_total"],
            "operating_facility_entries": s["n_facilities"],
            "disclosed_operating_mw": s["op_mw"],
            "disclosed_operating_entries": s["n_op_disclosed"],
            "undisclosed_operating_entries": s["n_op_undisclosed"],
            "projects_tracked": s["n_projects"],
            "under_construction_projects": s["n_uc"],
            "under_construction_disclosed_design_mw": s["uc_mw"],
            "consenting_projects": s["n_con"],
            "consenting_disclosed_mw": s["con_mw"],
            "planned_projects": s["n_plan"],
            "planned_disclosed_mw": s["plan_mw"],
        },
        "records": records,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def build_report(ctx, shell):
    """Flagship market & pipeline summary report combining tracker data with consenting/grid research."""
    d = ctx.data
    s = compute_stats(d)
    ps = d["projects"]
    fs = d.get("facilities", [])
    pipe_mw = s["uc_mw"] + s["con_mw"] + s["plan_mw"]

    # Regional breakdown table
    reg_rows = []
    for g in d.get("regions", []):
        rf = [x for x in fs if x.get("region") == g["slug"]]
        rp = [x for x in ps if x.get("region") == g["slug"]]
        omw = total_mw(rf)
        pmw = total_mw(rp)
        reg_rows.append(
            f'<tr><td><a href="{esc(reg_url(g["slug"]))}">{esc(g["name"])}</a></td>'
            f'<td class="num">{len(rf)}</td><td class="num">{fmt_mw(omw) + " MW" if omw else "n/a"}</td>'
            f'<td class="num">{len(rp)}</td><td class="num">{fmt_mw(pmw) + " MW" if pmw else "n/a"}</td></tr>'
        )

    # Top projects table
    top_proj = sorted(ps, key=lambda p: (-(p.get("capacity_mw") or 0), p["name"]))[:8]
    proj_rows = []
    for p in top_proj:
        op_s = ctx.op_by_group[p["operator_group"]]["slug"]
        proj_rows.append(
            f'<tr><td><a href="{esc(rec_url(p["id"]))}">{esc(p["name"])}</a></td>'
            f'<td translate="no"><a href="{esc(op_url(op_s))}">{esc(p["operator"])}</a></td>'
            f'<td><a href="{esc(reg_url(p["region"]))}">{esc(ctx.regs[p["region"]]["name"])}</a></td>'
            f'<td>{esc(status_label(d, p["status"]))}</td>'
            f'<td class="num">{esc(p["capacity_label"] or "n/a")}</td></tr>'
        )

    op_links = ", ".join(
        f'<a href="{esc(op_url(o["slug"]))}" translate="no">{esc(o["name"])}</a>'
        for o in sorted(ctx.ops.values(), key=lambda x: x["name"].lower())
    )

    body = [
        '        <header>',
        '            <p class="eyebrow">Annual market overview &middot; Public-source synthesis</p>',
        '            <h1 class="page-title">New Zealand Data Centre Market &amp; Pipeline Report (2026)</h1>',
        f'            <p class="lede">An independent, public-source snapshot of New Zealand&rsquo;s data centre (also written data center) market as of {esc(s["last_updated_fmt"])}: live operating capacity, the {fmt_mw(pipe_mw)} MW announced project pipeline, AI-scale campus proposals, and the consenting and Transpower grid bottlenecks shaping what actually gets built.</p>',
        f'            <p class="checked">Updated {esc(s["last_updated_fmt"])} &middot; {s["n_total"]} tracked entries ({s["n_facilities"]} operating, {s["n_projects"]} projects) &middot; CC BY 4.0 open data</p>',
        '            <p class="disclaimer">Compiled from public company releases, council consent records, Transpower and MBIE publications, and news reporting. This is a personal project; views and summaries are independent and do not represent any employer.</p>',
        '        </header>',

        '        <div class="answer"><strong class="lbl">Executive summary</strong>'
        f'As of {esc(s["last_updated_fmt"])}, New Zealand has <strong>{fmt_mw(s["op_mw"])} MW of disclosed operating capacity</strong> across {s["n_op_disclosed"]} published operating entries (out of {s["n_facilities"]} tracked operating entries; {s["n_op_undisclosed"]} entries including Microsoft, AWS, DCI AKL01, Datacentre220 and Chorus EdgeCentre do not disclose MW). '
        f'BMI estimated 172 MW of live capacity in Q3 2026, while MBIE estimated live electricity demand at roughly 104 MW in 2025, forecast to exceed 400 MW by 2035. '
        f'Against that base sits <strong>{fmt_mw(pipe_mw)} MW of disclosed announced project capacity</strong> across {s["n_projects"]} tracked projects &mdash; {fmt_mw(s["uc_mw"])} MW under construction, {fmt_mw(s["con_mw"])} MW in consenting and {fmt_mw(s["plan_mw"])} MW planned &mdash; heavily skewed toward two multi-hundred-megawatt regional campuses (<a href="{esc(rec_url("datagrid-makarewa"))}">Datagrid Makarewa</a> and <a href="{esc(rec_url("cdc-contact-stratford"))}">Stratford</a>).</div>',

        '        <section id="visuals"><h2>Capacity and regional snapshot</h2>',
        render_charts(d),
        '        </section>',

        '        <section id="pipeline-vs-reality"><h2>1. Announced pipeline vs energised capacity</h2>',
        f'            <p>Headline megawatt totals can overstate near-term electricity draw. Of the <strong>{fmt_mw(pipe_mw)} MW</strong> disclosed across New Zealand&rsquo;s {s["n_projects"]} tracked projects, two proposed regional campuses &mdash; <a href="{esc(rec_url("datagrid-makarewa"))}">Datagrid&rsquo;s Makarewa AI campus</a> (300 MW design; 240 MW IT in consent documents; 360 MVA Transpower substation agreement) and <a href="{esc(rec_url("cdc-contact-stratford"))}">CDC &amp; Contact Energy&rsquo;s Stratford proposal</a> (250 MW) &mdash; represent more than three-quarters of the disclosed pipeline.</p>',
        '            <p>Multiple gating factors separate an announcement from live IT load: staged multi-year hall fit-out (such as <a href="/nz-data-centres/dci-akl02/">DCI AKL02</a>, where Stage 1 delivers 10 MW data hall / 5 MW fitted out within a 40 MW ultimate design), final investment decisions (FID) tied to anchor customer contracts (Datagrid expects FID most probably in early 2027), and capital discipline on uncontracted sites (seen in <a href="/nz-data-centres/nextdc-ak1/">NEXTDC AK1</a> being placed on hold in October 2026 and <a href="/nz-data-centres/goodman-penrose/">Goodman Penrose</a> retaining development optionality without committing to build).</p>',
        '            <div class="tbl-wrap"><table class="dtable"><thead><tr><th>Project</th><th>Operator</th><th>Region</th><th>Status</th><th>Published capacity</th></tr></thead><tbody>'
        + "".join(proj_rows) + '</tbody></table></div>',
        '        </section>',

        '        <section id="regional-split"><h2>2. Regional landscape: Auckland concentration vs greenfield corridors</h2>',
        f'            <p>Live commercial and hyperscale capacity remains heavily anchored in <a href="{esc(reg_url("auckland"))}">Auckland</a> ({s["n_akl_fs"]} operating entries and {s["n_akl_ps"]} tracked projects), driven by international subsea cable landings, enterprise proximity, and the Microsoft New Zealand North and AWS Asia Pacific (New Zealand) cloud regions. Secondary colocation hubs operate in <a href="{esc(reg_url("waikato"))}">Hamilton (Waikato)</a>, <a href="{esc(reg_url("wellington"))}">Wellington</a> and <a href="{esc(reg_url("canterbury"))}">Christchurch (Canterbury)</a>.</p>',
        '            <p>By contrast, New Zealand&rsquo;s largest AI-scale proposals are targeting regional sites close to renewable generation, cooler ambient climates and available high-voltage transmission &mdash; notably <a href="/nz-data-centres/regions/southland/">Southland</a> (Makarewa), <a href="/nz-data-centres/regions/taranaki/">Taranaki</a> (Stratford) and <a href="/nz-data-centres/regions/manawatu-whanganui/">Manawatū-Whanganui</a> (Karioi).</p>',
        '            <div class="tbl-wrap"><table class="dtable"><thead><tr><th>Region</th><th>Operating entries</th><th>Disclosed operating MW</th><th>Pipeline projects</th><th>Disclosed pipeline MW</th></tr></thead><tbody>'
        + "".join(reg_rows) + '</tbody></table></div>',
        '        </section>',

        '        <section id="operators-overview"><h2>3. Operator &amp; colocation landscape</h2>',
        f'            <p>This tracker follows {len(ctx.ops)} organisations across four main market segments: global hyperscalers (<a href="{esc(op_url("microsoft"))}">Microsoft</a>, <a href="{esc(op_url("amazon-web-services"))}">AWS</a>), wholesale and government-approved campus operators (<a href="{esc(op_url("cdc-data-centres"))}">CDC Data Centres</a>, <a href="{esc(op_url("dci-data-centers"))}">DCI Data Centers</a>), domestic enterprise, carrier-neutral and edge colocation networks (<a href="{esc(op_url("datacom"))}">Datacom</a>, <a href="{esc(op_url("tenpeaks-data-centres"))}">TenPeaks Data Centres</a>, <a href="{esc(op_url("data-vault"))}">Data Vault</a>, <a href="{esc(op_url("datacentre220"))}">Datacentre220</a>, <a href="{esc(op_url("chorus"))}">Chorus</a>), and greenfield campus developers (<a href="{esc(op_url("datagrid"))}">Datagrid</a>, <a href="{esc(op_url("goodman-nz"))}">Goodman NZ</a>, <a href="{esc(op_url("rp-financial"))}">RP Financial</a>, <a href="{esc(op_url("nextdc"))}">NEXTDC</a>, <a href="{esc(op_url("data-igloo"))}">Data Igloo</a>).</p>',
        f'            <p>Browse all {len(ctx.ops)} operator profiles: {op_links}. For buyer and colocation comparisons, see <a href="{esc(q_url("colocation-data-centres-new-zealand"))}">colocation providers in New Zealand</a> and <a href="{esc(q_url("ai-data-centres-new-zealand"))}">AI data centres in New Zealand</a>.</p>',
        '        </section>',

        '        <section id="bottlenecks"><h2>4. Delivery bottlenecks: consenting, grid timing, power &amp; water</h2>',
        '            <ul class="blist">'
        '<li><strong>Planning and resource consenting:</strong> Research reviewing publicly available Auckland consent records found bundled data centre consents typically took around six months, with most processed non-notified. However, regional greenfield campuses face sharper scrutiny over water abstraction and environmental effects. See <a href="/research/nz-data-centre-development-risk/">NZ data centre development risk research</a> and <a href="/nz-data-centres/questions/data-centre-resource-consent-nz/">how consenting works</a>.</li>'
        '<li><strong>Transpower grid connection &amp; critical path:</strong> In Transpower connection data analysed in the accompanying research, waits from initial enquiry to the start of formal investigation ranged from weeks to around three years. Where a substantial transmission upgrade is required, grid delivery and long-lead electrical equipment can become the project critical path, adding roughly a year compared with the facility build alone.</li>'
        '<li><strong>Electricity demand &amp; &ldquo;bring your own power&rdquo;:</strong> MBIE&rsquo;s July 2026 briefing projected data centre load rising from 104 MW (2025) to over 400 MW by 2035, while Transpower&rsquo;s connection enquiry queue sits far higher. Policymakers and gentailers are pushing large projects toward new firmed renewable generation partnerships &mdash; see <a href="/nz-data-centres/questions/data-centre-electricity-demand-new-zealand/">NZ electricity demand</a> and <a href="/nz-data-centres/questions/data-centre-rules-new-zealand/">proposed national rules</a>.</li>'
        '<li><strong>Water use &amp; cooling scrutiny:</strong> New Zealand&rsquo;s cool climate supports air and closed-loop liquid cooling, but large evaporative or groundwater cooling permits draw close attention &mdash; exemplified by Environment Southland&rsquo;s March 2026 consent allowing Datagrid Makarewa up to 220 million litres per year. See <a href="/nz-data-centres/questions/data-centre-water-use-cooling-new-zealand/">water use and cooling in NZ</a>.</li>'
        '</ul>',
        '        </section>',

        '        <section id="methodology"><h2>5. Methodology, open data &amp; citation</h2>',
        f'            <p>{esc(d["meta"]["capacity_note"])}</p>',
        f'            <p>{esc(d["meta"].get("inclusion_note", ""))}</p>',
        f'            <p>Download the complete structured dataset under CC BY 4.0: <a href="{BASE}{CSV_NAME}" download>CSV ({s["n_total"]} records)</a> &middot; <a href="{BASE}{JSON_NAME}" download>JSON (with summary totals)</a> &middot; <a href="{BASE}updates/">Update log</a> &middot; <a href="{BASE}">Live project tracker</a>.</p>',
        '            <div class="cite-box"><strong>How to cite this report (CC BY 4.0):</strong>'
        f'<code>New Zealand Data Centres Tracker (2026). New Zealand Data Centre Market &amp; Pipeline Report (2026). Updated {esc(s["last_updated_fmt"])}. Available at {SITE}{BASE}report/ (CC BY 4.0).</code></div>',
        '        </section>',
    ]

    path = BASE + "report/"
    title = "New Zealand Data Centre Market & Pipeline Report (2026)"
    desc = "2026 New Zealand data centre market and pipeline report: live vs planned MW, AI campus build-out, consenting and Transpower grid risks, and regional data."
    ld = [{
        "@type": "Article",
        "@id": SITE + path + "#article",
        "headline": title,
        "name": title,
        "description": desc,
        "url": SITE + path,
        "mainEntityOfPage": SITE + path,
        "inLanguage": "en-NZ",
        "datePublished": "2026-12-22",
        "dateModified": s["last_updated"],
        "image": SITE + "/assets/og-nz-data-centres.png",
        "isAccessibleForFree": True,
        "isPartOf": {"@id": URL + "#page"},
        "publisher": {"@type": "Organization", "name": "fiolafan.com", "url": SITE + "/"},
        "about": [
            {"@type": "Thing", "name": "New Zealand data centre market"},
            {"@type": "Thing", "name": "AI data centres in New Zealand"},
            {"@type": "Thing", "name": "Data centre capacity MW New Zealand"},
        ],
    }]
    crumbs = [("/", "Home"), (BASE, "NZ data centres"), (path, "2026 Market Report")]
    return path, title, shell.render(path, title, desc, "\n".join(body), ld, crumbs)


def write_llms_txt(data):
    s = compute_stats(data)
    op_names = ", ".join(o["name"] for o in data.get("operators", []))
    content = f"""# Fiola Fan

> Fiola Fan is a Graduate Technical Operations Engineer at a data centre operator in Auckland, New Zealand, working in a live data-centre environment. She completed a Master of Civil Engineering at the University of Auckland in June 2026 and holds a PMP (issued February 2026). Her earlier career includes 14 years of capital-project work in data centre, semiconductor and manufacturing facilities (including Intel and Goodyear). She also teaches project management at the University of Auckland as a Graduate Teaching Assistant and serves on the PMI New Zealand committee.

The Master's research summarised on this site was completed before she joined her current employer. The views on the research page are her own and do not represent any employer.

Spelling note: pages use New Zealand spelling "data centre"; the same topic is also written "data center".

## Pages

- [Fiola Fan - profile](https://fiolafan.com/): Current role in data centre operations at a data centre operator in Auckland; education and certifications; earlier project work.
- [Data Centres' Development Risk in New Zealand](https://fiolafan.com/research/nz-data-centre-development-risk/): Master's research summary on what slows data centre projects in New Zealand: planning and consenting, grid connection, and a critical-path comparison of grid upgrades with data centre delivery.
- [New Zealand Data Centres: projects and news tracker](https://fiolafan.com/nz-data-centres/): Independent public-source tracker of {s["n_facilities"]} operating facility entries ({fmt_mw(s["op_mw"])} MW disclosed operating capacity) and {s["n_projects"]} new-build or expansion projects ({fmt_mw(s["uc_mw"])} MW disclosed design capacity under construction, {fmt_mw(s["con_mw"])} MW consenting, {fmt_mw(s["plan_mw"])} MW planned disclosed). Last updated: {s["last_updated"]}.
- [New Zealand Data Centre Market & Pipeline Report (2026)](https://fiolafan.com/nz-data-centres/report/): Annual synthesis combining live tracker capacity, regional tables, AI campus pipeline, consenting and Transpower grid bottlenecks.

## New Zealand Data Centres Tracker — hubs and datasets (updated {s["last_updated"]})

- [Tracker dashboard](https://fiolafan.com/nz-data-centres/): Main board of projects by status, operating facilities table, SVG capacity/regional charts, "In short" summary, core Q&As and recent news.
- [2026 Market & Pipeline Report](https://fiolafan.com/nz-data-centres/report/): Full 2026 overview of live vs announced MW, regional split, operators and grid/consent bottlenecks.
- [Questions answered](https://fiolafan.com/nz-data-centres/questions/): {len(data.get("faqs", []))} sourced answers on NZ data centre counts, total MW capacity, AI data centres, colocation providers, electricity demand, water & cooling, Auckland construction, consenting and Transpower connections.
- [Operators directory](https://fiolafan.com/nz-data-centres/operators/): {len(data.get("operators", []))} operators and developers ({op_names}) with every operating and planned site.
- [Regions directory](https://fiolafan.com/nz-data-centres/regions/): Breakdown across {len(data.get("regions", []))} New Zealand regions including Auckland, Hamilton and Waikato, Wellington, Christchurch and Canterbury, Southland, Taranaki and Manawatū-Whanganui.
- [Update log](https://fiolafan.com/nz-data-centres/updates/): Chronological log of every data addition, status change and source verification.
- [Full dataset (CSV, CC BY 4.0)](https://fiolafan.com/nz-data-centres/{CSV_NAME}): Machine-readable table of all {s["n_total"]} tracked projects and operating facilities with capacity, status, notes and primary source URLs.
- [Full dataset (JSON, CC BY 4.0)](https://fiolafan.com/nz-data-centres/{JSON_NAME}): Structured JSON export with summary totals, capacity basis notes, last_updated date ({s["last_updated"]}) and all {s["n_total"]} records.

## Research in brief (high-level; see the page for caveats)

- Planning and consenting: in publicly available Auckland consent records, bundled data centre consents typically took around six months, and most were processed non-notified.
- Grid connection: in Transpower connection data obtained for the research, waits from first enquiry to the start of formal investigation ranged from weeks to around three years. The risk is often timing, not only whether capacity exists.
- Critical path: long-lead electrical equipment and grid connection timing tend to matter more than consenting. A substantial grid upgrade can become the critical path, adding roughly a year compared with the data centre build alone.
- Context: New Zealand has a highly renewable electricity grid and a cool climate, and investor interest in data centres is high; demand and renewables alone do not get a project built.

## How to cite

- Research page: Fan, F. (2026). Data Centres' Development Risk in New Zealand. Master of Civil Engineering research summary, University of Auckland. https://fiolafan.com/research/nz-data-centre-development-risk/
- Data Centres Tracker (CC BY 4.0): New Zealand Data Centres Tracker (2026). Updated {s["last_updated_fmt"]}. Available at https://fiolafan.com/nz-data-centres/ (CC BY 4.0).
"""
    LLMS.write_text(content, encoding="utf-8")
    return LLMS


def write_sitemap(entries):
    sm = SITEMAP.read_text(encoding="utf-8")
    keep = [u for u in re.findall(r"<url>.*?</url>", sm, re.S) if (SITE + BASE) not in u]
    new = []
    for loc, lastmod, freq, prio in entries:
        new.append(f"<url>\n    <loc>{loc}</loc>\n    <lastmod>{lastmod}</lastmod>\n    <changefreq>{freq}</changefreq>\n    <priority>{prio}</priority>\n  </url>")
    out = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n  '
           + "\n  ".join(keep + new) + "\n</urlset>\n")
    SITEMAP.write_text(out, encoding="utf-8")


# ---------------------------------------------------------------- main
def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    ctx = Ctx(data)
    page = PAGE.read_text(encoding="utf-8")

    # 1. dashboard
    page = replace_block(page, "inshort", render_answer_summary(data))
    page = replace_block(page, "summary", render_summary(data))
    page = replace_block(page, "charts", render_charts(data))
    page = replace_block(page, "mainfaq", render_main_faq(data))
    page = replace_block(page, "filters", render_filters(data))
    page = replace_block(page, "board", render_board(data))
    page = replace_block(page, "news", render_news(data))
    page = replace_block(page, "explore", render_explore(data))
    page = replace_block(page, "facilities", render_facilities_table(data))
    page = replace_block(page, "ldjson", render_ldjson(data))
    notes_html = "<p>" + esc(data["meta"]["capacity_note"]) + "</p>"
    if data["meta"].get("inclusion_note"):
        notes_html += "\n<p>" + esc(data["meta"]["inclusion_note"]) + "</p>"
    page = replace_block(page, "notes", notes_html)
    page = re.sub(r'(<meta property="og:updated_time" content=")[^"]*(")', rf"\g<1>{data['meta']['last_updated']}\g<2>", page)
    PAGE.write_text(page, encoding="utf-8")

    # 1b. neutral sidebar + footer on the dashboard (no personal name or photo)
    dash_shell = Shell(page)
    page = replace_block(page, "dashside", dash_shell.sidebar())
    page = replace_block(page, "dashfoot", dash_shell.footer)
    PAGE.write_text(page, encoding="utf-8")

    # 2. shared CSS + sub-pages
    (SECTION / "site.css").write_text(extract_style(page), encoding="utf-8")
    shell = Shell(page)
    pages = []
    for r in data["projects"] + data.get("facilities", []):
        pages.append(build_record(ctx, shell, r) + ("record",))
    for o in data.get("operators", []):
        pages.append(build_operator(ctx, shell, o) + ("operator",))
    for g in data.get("regions", []):
        pages.append(build_region(ctx, shell, g) + ("region",))
    for q in data.get("faqs", []):
        pages.append(build_faq(ctx, shell, q) + ("faq",))
    pages.append(build_report(ctx, shell) + ("report",))
    pages.append(build_hub_operators(ctx, shell) + ("hub",))
    pages.append(build_hub_regions(ctx, shell) + ("hub",))
    pages.append(build_hub_questions(ctx, shell) + ("hub",))
    pages.append(build_updates(ctx, shell) + ("hub",))

    titles = [t for _, t, _, _ in pages]
    dupes = {t for t in titles if titles.count(t) > 1}
    if dupes:
        raise SystemExit(f"duplicate titles: {dupes}")

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    wanted = set()
    entries = [(URL, data["meta"]["last_updated"], "weekly", "0.8")]
    for path, title, doc, kind in pages:
        out = ROOT / path.strip("/") / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(doc, encoding="utf-8")
        wanted.add(path)
        h = hashlib.sha256(doc.encode("utf-8")).hexdigest()
        prev = manifest.get(path)
        lastmod = prev["lastmod"] if prev and prev["hash"] == h else TODAY
        manifest[path] = {"hash": h, "lastmod": lastmod}
        freq = "weekly" if kind in ("hub", "faq", "report") else "monthly"
        prio = "0.8" if kind == "report" else ("0.7" if kind in ("hub", "faq") else "0.6")
        entries.append((SITE + path, lastmod, freq, prio))
    # remove pages for records that no longer exist
    for stale in [p for p in manifest if p not in wanted]:
        f = ROOT / stale.strip("/") / "index.html"
        if f.exists():
            f.unlink()
            try:
                f.parent.rmdir()
            except OSError:
                pass
        del manifest[stale]
    MANIFEST.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    write_csv(ctx)
    write_json(ctx)
    write_llms_txt(data)
    write_sitemap(entries)
    counts = {}
    for *_, kind in pages:
        counts[kind] = counts.get(kind, 0) + 1
    print(f"Rendered dashboard: {len(data['projects'])} projects, {len(data.get('facilities', []))} facilities, "
          f"{len(data['news'])} news items (last updated {data['meta']['last_updated']}).")
    print(f"Wrote {len(pages)} sub-pages {counts}, {CSV_NAME}, {JSON_NAME}, llms.txt, site.css and sitemap.xml ({len(entries)} section URLs).")


if __name__ == "__main__":
    main()

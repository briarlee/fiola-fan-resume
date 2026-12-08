#!/usr/bin/env python3
"""Regenerate the pre-rendered parts of /nz-data-centres/index.html from data.json.

Run from anywhere:  python3 scripts/build-dashboard.py
It rewrites the blocks between the <!--BEGIN:x--> / <!--END:x--> markers in
nz-data-centres/index.html, the JSON-LD block, and the dashboard <lastmod> in
sitemap.xml. The browser script in index.html renders the same markup from
data.json, so a weekly job only needs to edit data.json and run this script.
"""
import html
import json
import re
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "nz-data-centres" / "index.html"
DATA = ROOT / "nz-data-centres" / "data.json"
SITEMAP = ROOT / "sitemap.xml"
SITE = "https://fiolafan.com"
URL = SITE + "/nz-data-centres/"

# Order of the board columns (left to right).
STATUS_ORDER = ["under_construction", "consenting", "planned", "operational"]


def esc(s):
    return html.escape(str(s), quote=True)


def fmt_date(iso):
    if not iso:
        return "n/a"
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def fmt_mw(n):
    return f"{n:,.0f}".replace(",", ",")


def status_label(data, sid):
    for s in data["statuses"]:
        if s["id"] == sid:
            return s["label"]
    return sid


def operators(data):
    return sorted({p["operator_group"] for p in data["projects"]})


def total_mw(projects):
    return sum(p["capacity_mw"] or 0 for p in projects)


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


def render_card(p, data):
    sid = p["status"]
    parts = [f'<article class="pcard s-{esc(sid)}" id="{esc(p["id"])}">']
    parts.append(f'<h4 class="pname">{esc(p["name"])}</h4>')
    parts.append(f'<p class="pop" translate="no">{esc(p["operator"])}</p>')
    parts.append(f'<p class="ploc">{esc(p["location"])}</p>')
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
        f'<a class="psrc" href="{esc(p["source_url"])}" target="_blank" rel="noopener">Source: {esc(p["source_name"])} &#8599;</a>'
        "</div>"
    )
    parts.append("</article>")
    return "".join(parts)


def render_board(data):
    cols = []
    for sid in STATUS_ORDER:
        ps = [p for p in data["projects"] if p["status"] == sid]
        mw = total_mw(ps)
        meta = f"{len(ps)} project{'s' if len(ps) != 1 else ''}"
        if mw:
            meta += f" &middot; {fmt_mw(mw)} MW"
        body = "\n".join(render_card(p, data) for p in ps) if ps else '<p class="empty">No projects in this status.</p>'
        cols.append(
            f'<div class="col" data-col="{esc(sid)}">'
            f'<div class="col-head s-{esc(sid)}"><h3>{esc(status_label(data, sid))}</h3><span>{meta}</span></div>\n'
            f"{body}</div>"
        )
    return "\n".join(cols)


def render_news(data):
    items = sorted(data["news"], key=lambda n: n["date"], reverse=True)
    out = []
    for n in items:
        out.append(
            '<article class="ncard">'
            f'<div class="nmeta"><time datetime="{esc(n["date"])}">{esc(fmt_date(n["date"]))}</time>'
            f'<span class="ntag">{esc(n.get("tag", ""))}</span></div>'
            f'<h3 class="nhead"><a href="{esc(n["url"])}" target="_blank" rel="noopener">{esc(n["headline"])}</a></h3>'
            f'<p class="nsum">{esc(n["summary"])}</p>'
            f'<p class="nsrc">Source: {esc(n["source_name"])}</p>'
            "</article>"
        )
    return "\n".join(out)


def render_ldjson(data):
    ps = data["projects"]
    graph = {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "CollectionPage",
                "@id": URL + "#page",
                "url": URL,
                "name": "New Zealand Data Centres: Projects and News Tracker",
                "description": "Tracker of New Zealand data centre projects (new builds and expansions) and recent news, with capacity in MW, status and source links.",
                "inLanguage": "en-NZ",
                "dateModified": data["meta"]["last_updated"],
                "author": {"@type": "Person", "name": "Fiola Fan", "url": SITE + "/"},
                "isPartOf": {"@type": "WebSite", "name": "Fiola Fan", "url": SITE + "/"},
                "about": {"@type": "Thing", "name": "Data centres in New Zealand"},
                "mainEntity": {
                    "@type": "ItemList",
                    "name": "New Zealand data centre projects",
                    "numberOfItems": len(ps),
                    "itemListElement": [
                        {"@type": "ListItem", "position": i + 1, "name": f'{p["operator"]}: {p["name"]} ({p["location"]})', "url": p["source_url"]}
                        for i, p in enumerate(ps)
                    ],
                },
            },
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "Fiola Fan", "item": SITE + "/"},
                    {"@type": "ListItem", "position": 2, "name": "New Zealand Data Centres", "item": URL},
                ],
            },
        ],
    }
    body = json.dumps(graph, indent=2, ensure_ascii=False)
    return '    <script type="application/ld+json">\n' + body + '\n    </script>'


def replace_block(text, name, content):
    pat = re.compile(rf"(<!--BEGIN:{name}-->)(.*?)(<!--END:{name}-->)", re.S)
    if not pat.search(text):
        raise SystemExit(f"marker {name} not found in {PAGE}")
    return pat.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}", text, count=1)


def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    page = PAGE.read_text(encoding="utf-8")
    page = replace_block(page, "summary", render_summary(data))
    page = replace_block(page, "filters", render_filters(data))
    page = replace_block(page, "board", render_board(data))
    page = replace_block(page, "news", render_news(data))
    page = replace_block(page, "ldjson", render_ldjson(data))
    page = replace_block(page, "notes", "<p>" + esc(data["meta"]["capacity_note"]) + "</p>")
    page = re.sub(r'(<meta property="og:updated_time" content=")[^"]*(")', rf"\g<1>{data['meta']['last_updated']}\g<2>", page)
    PAGE.write_text(page, encoding="utf-8")

    sm = SITEMAP.read_text(encoding="utf-8")
    pat = re.compile(r"(<loc>" + re.escape(URL) + r"</loc>\s*<lastmod>)[^<]*(</lastmod>)")
    if pat.search(sm):
        SITEMAP.write_text(pat.sub(rf"\g<1>{data['meta']['last_updated']}\g<2>", sm), encoding="utf-8")
    print(f"Rendered {len(data['projects'])} projects and {len(data['news'])} news items "
          f"(last updated {data['meta']['last_updated']}).")


if __name__ == "__main__":
    main()

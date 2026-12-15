"""Build a self-contained report from saved observations."""

from html import escape

from audit import classify, counts, history


def write_report(path, rows):
    if path.suffix.lower() != ".html":
        raise ValueError("Choose an .html file for the report")
    latest, snapshot = rows[-1]
    totals = counts(snapshot)
    cells = []
    for name in sorted(snapshot):
        samples = []
        for number, series in rows:
            item = series[name]
            label = classify(item["checks"])
            codes = " / ".join(map(str, item["checks"]))
            samples.append(f'<td class="{label}"><strong>{label}</strong><small>{codes}<br>v{escape(item["version"])}</small></td>')
        cells.append(f'<tr><th scope="row">{escape(name)}</th>{"".join(samples)}</tr>')
    events = []
    for event in history(rows):
        detail = event["event"]
        if detail == "rollback":
            detail += f' from {event["from"]} to {event["to"]}'
        events.append(f'<li>Round {event["round"]} · <b>{escape(event["service"])}</b> {escape(detail)}</li>')
    headers = "".join(f'<th scope="col">Round {n}</th>' for n, _ in rows)
    cards = "".join(f'<div><b>{totals[k]}</b><span>{k}</span></div>' for k in totals)
    path.parent.mkdir(parents=True, exist_ok=True)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><link rel="icon" href="data:,"><title>Service fleet audits</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#f4f6f4;color:#162b34;font:16px/1.5 'Segoe UI',system-ui,sans-serif}}
main{{max-width:1120px;margin:auto;padding:clamp(18px,4vw,54px)}} h1{{font-size:clamp(2rem,6vw,3.3rem);line-height:1.1;margin:0}}
h2{{font-size:1.32rem;margin:2rem 0 .75rem}} p{{color:#40545d}} .stats{{display:flex;flex-wrap:wrap;gap:1rem}}
.stats div{{min-width:7rem;background:white;border-top:3px solid #285765;padding:.65rem 1rem}}
.stats b{{display:block;font-size:1.8rem}} .stats span{{text-transform:capitalize}} ul{{padding-left:1.3rem}} li{{margin:.25rem 0}}
.scroller{{overflow:auto}} table{{width:100%;border-collapse:collapse;background:white;text-align:left;font-variant-numeric:tabular-nums}}
th,td{{padding:.55rem .8rem;border-bottom:1px solid #d4dedb}} thead{{background:#1c3c46;color:white}}
td strong{{font-weight:600}} .down{{color:#942334}} .flapping{{color:#854800}} .healthy{{color:#225f4a}} small{{display:block;color:#465860}}
</style></head><body><main><h1>Service fleet audits</h1>
<p>{len(snapshot)} local fixture services · two HTTP observations per service per round</p>
<h2>Round {latest}</h2><section class="stats" aria-label="Latest totals">{cards}</section>
<h2>What changed across the saved audits?</h2><ul>{''.join(events) or '<li>No incidents or rollbacks recorded.</li>'}</ul>
<h2>Observations by service</h2><div class="scroller"><table><thead><tr><th scope="col">Service</th>{headers}</tr></thead>
<tbody>{''.join(cells)}</tbody></table></div></main></body></html>"""
    path.write_text(page, encoding="utf-8")

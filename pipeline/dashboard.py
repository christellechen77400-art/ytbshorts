"""Module 4 — Tableau de bord (Markdown + HTML) généré à chaque cycle, plus résumé terminal."""
from __future__ import annotations

import html
from datetime import datetime

from config import Settings
from pipeline import budget
from pipeline.state import load_posts, write_json

STATUS_LABEL = {"actif": "actif", "en_reserve": "en réserve", "elimine": "éliminé"}


def _sections(s: Settings, state: dict) -> dict:
    posts = load_posts(s)
    last_audit = (state.get("audits") or [None])[-1]
    return {
        "titre": f"Pilotage Shorts — {state['niche']['nom']}",
        "date": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "mode": "DRY_RUN (simulation, rien n'est publié)" if s.dry_run else "PRODUCTION",
        "version": state["version"],
        "budget": {"depense": budget.spent_this_month(s), "plafond": s.max_monthly_cost_eur,
                   "restant": budget.remaining(s)},
        "formats": [{"cle": k, **v} for k, v in state["sous_formats"].items()],
        "allocation": state["allocation_batch_suivant"],
        "regles": state["regles"],
        "posts": posts,
        "audit": last_audit,
        "ypp": state.get("objectifs_ypp", {}),
        "subs_total": sum(p.get("metriques", {}).get("abonnes_gagnes", 0) for p in posts),
        "vues_total": sum(p.get("metriques", {}).get("vues", 0) for p in posts),
    }


def to_markdown(d: dict) -> str:
    L = [f"# {d['titre']}", "", f"*{d['date']} — mode **{d['mode']}** — strategy_state v{d['version']}*", "",
         "## Indicateurs clés", "",
         f"- Posts créés : **{len(d['posts'])}** · vues cumulées : **{d['vues_total']:,}** · abonnés gagnés : **{d['subs_total']}**".replace(",", " "),
         f"- Objectif YPP : {d['ypp'].get('abonnes', 1000)} abonnés + {d['ypp'].get('vues_shorts_90j', 10_000_000):,} vues Shorts / 90 j".replace(",", " "),
         f"- Budget API du mois : {d['budget']['depense']:.2f} € / {d['budget']['plafond']:.2f} € (reste {d['budget']['restant']:.2f} €)",
         "", "## Sous-formats", "", "| Clé | Nom | Statut | Dernier score | Allocation batch suivant |",
         "|---|---|---|---|---|"]
    for f in d["formats"]:
        L.append(f"| {f['cle']} | {f['nom']} | {STATUS_LABEL.get(f['statut'], f['statut'])} | "
                 f"{f.get('dernier_score', '—')} | {d['allocation'].get(f['cle'], 0)} |")
    if d["audit"]:
        a = d["audit"]
        L += ["", f"## Dernier audit (n° {a['audit']})", "",
              f"Moyennes : regardé vs swipé **{a['global']['taux_regarde_vs_swipe']} %**, rétention **{a['global']['pct_retention']} %**, "
              f"score **{a['global']['score']}/100**.", ""]
        L += [f"- {r}" for r in a.get("raisons", [])]
        L += ["", f"> {a['synthese']}"]
    L += ["", "## Règles actives", "", f"- Plan toutes les {d['regles']['secondes_par_plan']} s · "
          f"phrases ≤ {d['regles'].get('mots_par_phrase_max', 12)} mots"]
    L += [f"- Hook : {r}" for r in d["regles"]["hook"]]
    L += ["", "## Posts", "", "| Post | Batch | Format | Publication | Vues | Regardé % | Rétention % | Abonnés | Score |",
          "|---|---|---|---|---|---|---|---|---|"]
    for p in d["posts"]:
        m = p.get("metriques", {})
        L.append(f"| {p['id_post']} | {p['batch']} | {p['sous_format']} | {p.get('publication_prevue', '')[:16].replace('T', ' ')} | "
                 f"{m.get('vues', '—')} | {m.get('taux_regarde_vs_swipe', '—')} | {m.get('pct_retention', '—')} | "
                 f"{m.get('abonnes_gagnes', '—')} | {p.get('score', '—')} |")
    return "\n".join(L) + "\n"


def to_html(d: dict, md: str) -> str:
    rows = []
    for line in md.splitlines():
        e = html.escape(line)
        if line.startswith("# "):
            rows.append(f"<h1>{e[2:]}</h1>")
        elif line.startswith("## "):
            rows.append(f"<h2>{e[3:]}</h2>")
        elif line.startswith("|---"):
            continue
        elif line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            tag = "th" if not rows or not rows[-1].startswith("<tr") else "td"
            rows.append("<tr>" + "".join(f"<{tag}>{html.escape(c)}</{tag}>" for c in cells) + "</tr>")
        elif line.startswith("- "):
            rows.append(f"<li>{e[2:]}</li>")
        elif line.startswith("> "):
            rows.append(f"<blockquote>{e[5:]}</blockquote>")
        elif line.strip():
            rows.append(f"<p>{e.strip('*')}</p>")
    body, in_table = [], False
    for r in rows:
        if r.startswith("<tr") and not in_table:
            body.append("<table>"); in_table = True
        if not r.startswith("<tr") and in_table:
            body.append("</table>"); in_table = False
        body.append(r)
    if in_table:
        body.append("</table>")
    content = "\n".join(body).replace("**", "")
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{html.escape(d['titre'])}</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#1f2937;line-height:1.5}}
h1{{font-size:1.6rem;margin-bottom:.2rem}} h2{{margin-top:2rem;border-bottom:1px solid #e5e7eb;padding-bottom:.3rem}}
table{{border-collapse:collapse;width:100%;font-size:.9rem}} th,td{{border-bottom:1px solid #e5e7eb;padding:.4rem .5rem;text-align:left}}
th{{background:#f9fafb}} blockquote{{border-left:3px solid #6366f1;margin:1rem 0;padding:.3rem 1rem;background:#eef2ff}}
li{{margin:.2rem 0}}
</style></head><body>
{content}
</body></html>"""


def render(s: Settings, state: dict, label: str) -> dict:
    d = _sections(s, state)
    md = to_markdown(d)
    s.reports_dir.mkdir(parents=True, exist_ok=True)
    (s.reports_dir / f"dashboard_{label}.md").write_text(md, encoding="utf-8")
    (s.reports_dir / "dashboard_latest.md").write_text(md, encoding="utf-8")
    (s.reports_dir / "dashboard_latest.html").write_text(to_html(d, md), encoding="utf-8")
    write_json(s.reports_dir / "dashboard_latest.json", {k: v for k, v in d.items() if k != "posts"})
    return {"markdown": str(s.reports_dir / "dashboard_latest.md"), "html": str(s.reports_dir / "dashboard_latest.html")}


def print_summary(s: Settings, state: dict) -> None:
    d = _sections(s, state)
    print(f"\n=== {d['titre']} — v{d['version']} — {d['mode']} ===")
    print(f"Budget : {d['budget']['depense']:.2f} € / {d['budget']['plafond']:.2f} €")
    for f in d["formats"]:
        print(f"  [{f['cle']}] {f['nom']:<45} {STATUS_LABEL.get(f['statut'], f['statut']):<11} "
              f"alloc={d['allocation'].get(f['cle'], 0)}  score={f.get('dernier_score', '—')}")

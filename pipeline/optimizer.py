"""Module 3 — Boucle d'analyse & auto-réadaptation.

Les décisions sont des règles STRICTES appliquées par le code (reproductibles, auditables).
Claude n'intervient que pour rédiger le contenu des changements (nouvelles règles de hook,
nouvelle variante de test, synthèse) ; sans clé API, un rédacteur local prend le relais.

Règles :
1. Moyenne « % regardé vs swipé » < 65 %  → réécriture des règles de hook (plus directes, choc visuel dès 0 s).
2. Moyenne « % rétention » < 70 %         → phrases raccourcies (−4 mots, min 6) et 1 plan toutes les 2,5 s max.
3. Le sous-format au score composite le plus faible est ÉLIMINÉ, mais seulement s'il est à au moins
   10 points sous le score MÉDIAN des sous-formats testés (prudence : 8 posts = petit échantillon).
   Sinon il reste en SURSIS et garde une place dans les 30 % de test.
4. Batch suivant : 70 % pour le sous-format gagnant, 30 % pour une NOUVELLE variante de test
   (partagés avec le format en sursis le cas échéant).
5. strategy_state.json est versionné, la raison exacte est consignée dans evolution_log.md.
"""
from __future__ import annotations

import string
from statistics import mean, median

from config import Settings
from pipeline import llm
from pipeline.state import load_posts, log_evolution, now_iso, save_posts, save_state
from pipeline.youtube_client import collect_metrics

WINNER_SHARE = 0.70
MIN_GAP_TO_ELIMINATE = 10.0   # points de score composite sous la médiane
METRIC_KEYS = ["vues", "taux_regarde_vs_swipe", "duree_moyenne_vue_s", "pct_retention",
               "abonnes_gagnes", "partages", "commentaires"]


def composite_score(m: dict) -> float:
    """Score /100 : attention (35) + rétention (35) + abonnés/1000 vues (15) + engagement/1000 vues (15)."""
    views = max(m["vues"], 1)
    subs_k = 1000 * m["abonnes_gagnes"] / views
    eng_k = 1000 * (m["partages"] + m["commentaires"]) / views
    return round(
        35 * min(m["taux_regarde_vs_swipe"] / 100, 1)
        + 35 * min(m["pct_retention"] / 100, 1.2) / 1.2
        + 15 * min(subs_k / 5, 1)
        + 15 * min(eng_k / 15, 1), 1)


def aggregate(posts: list[dict]) -> dict:
    agg = {k: round(mean(p["metriques"][k] for p in posts), 1) for k in METRIC_KEYS}
    agg["vues_total"] = sum(p["metriques"]["vues"] for p in posts)
    agg["score"] = round(mean(p["score"] for p in posts), 1)
    agg["nb_posts"] = len(posts)
    return agg


def _next_key(state: dict) -> str:
    used = set(state["sous_formats"])
    return next(c for c in string.ascii_uppercase if c not in used)


def _llm_rewrite(s: Settings, state: dict, ctx: dict) -> dict:
    schema = {
        "type": "object", "additionalProperties": False,
        "required": ["regles_hook", "nouvelle_variante", "synthese"],
        "properties": {
            "regles_hook": {"type": "array", "items": {"type": "string"}},
            "nouvelle_variante": {
                "type": "object", "additionalProperties": False,
                "required": ["nom", "description", "angle_hook"],
                "properties": {"nom": {"type": "string"}, "description": {"type": "string"},
                               "angle_hook": {"type": "string"}},
            },
            "synthese": {"type": "string"},
        },
    }
    return llm.call_json(
        s, label=f"audit:{ctx['audit_no']}", max_tokens=6000, schema=schema,
        system=("Tu es growth analyst YouTube Shorts. Les décisions (élimination, allocation, seuils) sont déjà "
                "prises par le code : tu rédiges uniquement le contenu demandé, concret et actionnable. "
                "Réponds selon le schéma JSON."),
        prompt=(f"Niche : {state['niche']['nom']}.\nRésultats par sous-format : {ctx['par_format']}\n"
                f"Moyennes du batch : {ctx['global']}\nDécisions : {ctx['decisions']}\n"
                f"Règles de hook actuelles : {state['regles']['hook']}\n"
                f"Gagnant : {ctx['gagnant']} = {state['sous_formats'][ctx['gagnant']]}\n"
                f"Historique des audits : {state.get('audits', [])[-3:]}\n\n"
                "1) regles_hook : 3 à 5 règles de hook (si réécriture demandée : plus directes, choc visuel dès 0 s ; "
                "sinon affine légèrement les actuelles).\n"
                "2) nouvelle_variante : un nouveau sous-format de test dérivé du gagnant, testant UNE seule variable.\n"
                "3) synthese : 3 phrases max sur ce qui a marché et pourquoi."),
    )


def _local_rewrite(state: dict, ctx: dict) -> dict:
    win = state["sous_formats"][ctx["gagnant"]]
    rules = state["regles"]["hook"]
    if ctx["reecrire_hooks"]:
        rules = [
            "0 s : choc visuel immédiat (gros plan, contraste fort, mouvement rapide) — aucun plan d'ambiance.",
            "Texte écran de 4 mots max, chiffre ou négation (« Arrête de… », « 0 € »).",
            "Première phrase = résultat final montré AVANT l'explication.",
            "Interdits : présentation, question vague, « dans cette vidéo ».",
        ]
    return {
        "regles_hook": rules,
        "nouvelle_variante": {
            "nom": f"{win['nom']} — version démo directe",
            "description": f"Même structure que « {win['nom']} » mais on montre le résultat dès 0 s puis on remonte le fil.",
            "angle_hook": "Résultat en 10 secondes, regarde",
        },
        "synthese": (f"Le sous-format {ctx['gagnant']} domine (score {ctx['par_format'][ctx['gagnant']]['score']}). "
                     + (f"Le sous-format {ctx['elimine']} est éliminé. " if ctx["elimine"]
                        else f"Aucun format éliminé (écart insuffisant), {ctx['sursis']} reste en sursis. ")
                     + "Variante de test dérivée du gagnant ajoutée."),
    }


def pending_audit_posts(s: Settings, state: dict) -> list[dict]:
    posts = [p for p in load_posts(s) if p.get("statut") in {"programme", "programme_simule"} and not p.get("audite")]
    return posts[: s.audit_every_n_posts] if len(posts) >= s.audit_every_n_posts else []


def run_audit(s: Settings, state: dict, posts: list[dict] | None = None) -> dict | None:
    posts = posts or pending_audit_posts(s, state)
    if not posts:
        print(f"[audit] Pas encore {s.audit_every_n_posts} posts publiés non audités : rien à faire.")
        return None
    audit_no = len(state.get("audits", [])) + 1

    metrics = collect_metrics(s, posts, state)
    for p in posts:
        p["metriques"] = metrics[p["id_post"]]
        p["score"] = composite_score(p["metriques"])

    formats_in_batch = sorted({p["sous_format"] for p in posts})
    par_format = {k: aggregate([p for p in posts if p["sous_format"] == k]) for k in formats_in_batch}
    glob = aggregate(posts)
    ranking = sorted(par_format, key=lambda k: par_format[k]["score"], reverse=True)
    winner = ranking[0]
    weakest = ranking[-1] if len(ranking) > 1 else None
    med = round(median(par_format[k]["score"] for k in ranking), 1)
    gap = round(med - par_format[weakest]["score"], 1) if weakest else 0.0
    loser = weakest if weakest and gap >= MIN_GAP_TO_ELIMINATE else None
    on_probation = weakest if weakest and not loser else None

    seuils = state["seuils"]
    rewrite_hooks = glob["taux_regarde_vs_swipe"] < seuils["regarde_vs_swipe_min"]
    speed_up = glob["pct_retention"] < seuils["retention_min"]

    decisions, reasons = [], []
    if rewrite_hooks:
        reasons.append(f"% regardé vs swipé moyen = {glob['taux_regarde_vs_swipe']} % < {seuils['regarde_vs_swipe_min']} % "
                       "→ réécriture des règles de hook (plus directes, choc visuel dès 0 s).")
    else:
        reasons.append(f"% regardé vs swipé moyen = {glob['taux_regarde_vs_swipe']} % ≥ {seuils['regarde_vs_swipe_min']} % → hooks conservés.")
    if speed_up:
        reasons.append(f"% rétention moyen = {glob['pct_retention']} % < {seuils['retention_min']} % "
                       "→ phrases raccourcies et 1 plan toutes les 2,5 s.")
    else:
        reasons.append(f"% rétention moyen = {glob['pct_retention']} % ≥ {seuils['retention_min']} % → rythme conservé.")
    if loser:
        decisions.append(f"élimination de {loser}")
        reasons.append(f"Sous-format {loser} « {state['sous_formats'][loser]['nom']} » ÉLIMINÉ : score le plus faible "
                       f"({par_format[loser]['score']}/100), {gap} points sous la médiane ({med}) ≥ {MIN_GAP_TO_ELIMINATE:.0f}.")
    if on_probation:
        decisions.append(f"sursis pour {on_probation}")
        reasons.append(f"Sous-format {on_probation} « {state['sous_formats'][on_probation]['nom']} » en SURSIS : dernier "
                       f"({par_format[on_probation]['score']}/100) mais seulement {gap} points sous la médiane ({med}) "
                       f"< {MIN_GAP_TO_ELIMINATE:.0f} → pas d'élimination sur un si petit échantillon, il reste testé.")
    reasons.append(f"Gagnant : {winner} « {state['sous_formats'][winner]['nom']} » (score {par_format[winner]['score']}/100, "
                   f"{par_format[winner]['vues']:.0f} vues moyennes).")

    ctx = {"audit_no": audit_no, "par_format": par_format, "global": glob, "gagnant": winner,
           "elimine": loser, "sursis": on_probation, "reecrire_hooks": rewrite_hooks, "decisions": decisions}
    written = _llm_rewrite(s, state, ctx) if llm.available(s) else _local_rewrite(state, ctx)

    # --- Application des décisions au state ---
    new_state = {**state}
    fmts = {k: dict(v) for k, v in state["sous_formats"].items()}
    for k in formats_in_batch:
        fmts[k]["dernier_score"] = par_format[k]["score"]
    if loser:
        fmts[loser].update({"statut": "elimine", "elimine_le": now_iso(), "raison": f"score {par_format[loser]['score']} (audit {audit_no})"})
    for k, v in fmts.items():
        if v["statut"] == "actif" and k != winner:
            v["statut"] = "en_reserve"   # ni gagnant ni éliminé : conservé, 0 % d'allocation
    fmts[winner]["statut"] = "actif"
    new_key = _next_key({"sous_formats": fmts})
    fmts[new_key] = {**written["nouvelle_variante"], "statut": "actif", "origine": f"audit_{audit_no}_variante_de_{winner}",
                     "cree_le": now_iso()}
    new_state["sous_formats"] = fmts

    if on_probation:
        fmts[on_probation].update({"statut": "actif", "sursis_audit": audit_no})
    n_win = round(s.batch_size * WINNER_SHARE)
    n_test = s.batch_size - n_win
    if on_probation and n_test >= 2:
        n_prob = n_test // 2
        alloc = {winner: n_win, new_key: n_test - n_prob, on_probation: n_prob}
    else:
        alloc = {winner: n_win, new_key: n_test}
    new_state["allocation_batch_suivant"] = alloc
    test_txt = ", ".join(f"{k} = {v}" for k, v in alloc.items() if k != winner)
    reasons.append(f"Allocation du batch suivant : {winner} = {n_win} posts (70 %), test (30 %) : {test_txt} "
                   f"(nouvelle variante {new_key} « {written['nouvelle_variante']['nom']} »).")

    regles = dict(state["regles"])
    regles["hook"] = written["regles_hook"]
    adj = dict(state.get("ajustements", {"hooks_reecrits": 0, "rythme_accelere": 0}))
    if rewrite_hooks:
        adj["hooks_reecrits"] = adj.get("hooks_reecrits", 0) + 1
    if speed_up:
        regles["mots_par_phrase_max"] = max(6, regles.get("mots_par_phrase_max", 12) - 4)
        regles["secondes_par_plan"] = min(regles.get("secondes_par_plan", 3.0), 2.5)
        regles["montage"] = [r for r in regles["montage"] if not r.startswith("Un nouveau plan")] + \
                            [f"Un nouveau plan toutes les {regles['secondes_par_plan']} secondes maximum."]
        regles["redaction"] = [r for r in regles["redaction"] if not r.startswith("Phrases de")] + \
                              [f"Phrases de {regles['mots_par_phrase_max']} mots maximum."]
        adj["rythme_accelere"] = adj.get("rythme_accelere", 0) + 1
    new_state["regles"] = regles
    new_state["ajustements"] = adj
    new_state["dernier_audit_post"] = int(posts[-1]["id_post"][1:])

    audit_record = {
        "audit": audit_no, "date": now_iso(), "posts": [p["id_post"] for p in posts],
        "global": glob, "par_format": par_format, "gagnant": winner, "elimine": loser, "sursis": on_probation,
        "mediane": med, "ecart_dernier_mediane": gap,
        "nouvelle_variante": new_key, "hooks_reecrits": rewrite_hooks, "rythme_accelere": speed_up,
        "synthese": written["synthese"], "source_redaction": "llm" if llm.available(s) else "locale",
        "raisons": reasons,
    }
    new_state["audits"] = state.get("audits", []) + [audit_record]
    new_state = save_state(s, new_state, reason=f"Audit {audit_no} : gagnant {winner}, éliminé {loser or 'aucun'}, sursis {on_probation or 'aucun'}, variante {new_key}")

    # --- Persistance des métriques par post ---
    audited = {p["id_post"]: p for p in posts}
    all_posts = load_posts(s)
    for p in all_posts:
        if p["id_post"] in audited:
            p.update({"metriques": audited[p["id_post"]]["metriques"], "score": audited[p["id_post"]]["score"],
                      "audite": audit_no})
    save_posts(s, all_posts)

    log_evolution(s, f"Audit {audit_no} → strategy_state v{new_state['version']}", reasons + [f"Synthèse : {written['synthese']}"])
    return {**audit_record, "version": new_state["version"]}

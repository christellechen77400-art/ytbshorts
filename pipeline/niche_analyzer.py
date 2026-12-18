"""Module 1 — Radar & sélection de niche.

Score chaque niche sur 100 (pondérations ci-dessous), classe, garde le Top 3, enregistre le gagnant
par défaut dans strategy_state.json avec ses 3 sous-formats de test (A, B, C) et ses règles de
monétisation. Option : `--refine` demande à Claude d'ajuster les sous-formats au contexte du moment.
"""
from __future__ import annotations

from config import Settings
from pipeline import llm
from pipeline.state import log_evolution, now_iso, read_json, save_state

# Pondérations (total 100). Les critères pénalisants (saturation, risque) sont inversés.
WEIGHTS = {
    "rpm_shorts_eur": 25,
    "affiliation": 25,
    "facilite_ia": 15,
    "saturation": 15,             # inversé
    "risque_demonetisation": 15,  # inversé
    "tendance": 5,
}
RPM_CAP_EUR = 0.25  # RPM Shorts considéré comme « excellent » (note 10/10)


def score_niche(n: dict) -> dict:
    notes = {
        "rpm_shorts_eur": min(n["rpm_shorts_eur"] / RPM_CAP_EUR, 1.0) * 10,
        "affiliation": n["affiliation"],
        "facilite_ia": n["facilite_ia"],
        "saturation": 10 - n["saturation"],
        "risque_demonetisation": 10 - n["risque_demonetisation"],
        "tendance": n["tendance"],
    }
    detail = {k: round(notes[k] / 10 * w, 1) for k, w in WEIGHTS.items()}
    return {"id": n["id"], "nom": n["nom"], "score": round(sum(detail.values()), 1), "detail": detail}


def rank_niches(s: Settings) -> tuple[list[dict], dict]:
    catalog = read_json(s.niches_catalog)
    by_id = {n["id"]: n for n in catalog["niches"]}
    ranking = sorted((score_niche(n) for n in catalog["niches"]), key=lambda r: r["score"], reverse=True)
    return ranking, by_id


DEFAULT_RULES = {
    "hook": [
        "Texte à l'écran lisible en moins de 2 secondes (6 mots max).",
        "Première phrase = promesse ou tension, jamais d'introduction (« Salut », « Aujourd'hui »…).",
        "Mouvement ou changement visuel dès la 1re seconde.",
    ],
    "montage": [
        "Un nouveau plan toutes les 3 secondes environ.",
        "Sous-titres dynamiques, 2 à 4 mots par ligne, mot-clé surligné.",
        "Boucle : la dernière phrase relance la première pour favoriser le re-visionnage.",
    ],
    "redaction": [
        "Voix off de 90 à 115 mots (32-42 s).",
        "Phrases de 12 mots maximum.",
        "Un seul message par vidéo, un exemple concret chiffré.",
    ],
}
SECONDS_PER_CUT = 3.0


def build_initial_state(s: Settings, winner: dict, ranking: list[dict]) -> dict:
    formats = {
        key: {**fmt, "statut": "actif", "origine": "initial", "cree_le": now_iso()}
        for key, fmt in winner["sous_formats"].items()
    }
    # Batch 1 : répartition aussi égale que possible (8 posts → 3/3/2).
    keys = list(formats)
    base, extra = divmod(s.batch_size, len(keys))
    allocation = {k: base + (1 if i < extra else 0) for i, k in enumerate(keys)}
    return {
        "version": 0,
        "created_at": now_iso(),
        "niche": {
            "id": winner["id"],
            "nom": winner["nom"],
            "audience": winner["audience"],
            "score": next(r["score"] for r in ranking if r["id"] == winner["id"]),
        },
        "top3": ranking[:3],
        "langue": s.default_language,
        "monetisation": winner["monetisation"],
        "sous_formats": formats,
        "allocation_batch_suivant": allocation,
        "regles": {**DEFAULT_RULES, "secondes_par_plan": SECONDS_PER_CUT, "mots_par_phrase_max": 12},
        "seuils": {"regarde_vs_swipe_min": 65.0, "retention_min": 70.0},
        "objectifs_ypp": {"abonnes": 1000, "vues_shorts_90j": 10_000_000,
                          "note": "Palier intermédiaire (fan funding) : 500 abonnés + 3 M vues Shorts/90 j."},
        "batch_courant": 0,
        "posts_publies": 0,
        "dernier_audit_post": 0,
        "audits": [],
    }


def refine_formats_with_llm(s: Settings, state: dict) -> dict:
    """Optionnel : Claude ajuste les 3 sous-formats initiaux (garde les clés A, B, C)."""
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["sous_formats"],
        "properties": {"sous_formats": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["cle", "nom", "description", "angle_hook"],
                "properties": {"cle": {"type": "string", "enum": ["A", "B", "C"]},
                               "nom": {"type": "string"}, "description": {"type": "string"},
                               "angle_hook": {"type": "string"}},
            },
        }},
    }
    out = llm.call_json(
        s, label="niche:affinage_formats", max_tokens=4000,
        system="Tu es stratège YouTube Shorts francophone. Réponds uniquement selon le schéma JSON.",
        prompt=(f"Niche retenue : {state['niche']['nom']} ({state['niche']['audience']}).\n"
                f"Sous-formats actuels : {state['sous_formats']}\n"
                "Améliore ces 3 sous-formats pour maximiser rétention et monétisation (affiliation). "
                "Garde les clés A, B, C, des noms courts et un angle de hook percutant."),
        schema=schema,
    )
    for f in out["sous_formats"]:
        state["sous_formats"][f["cle"]].update({k: f[k] for k in ("nom", "description", "angle_hook")})
    return state


def run(s: Settings, niche_id: str | None = None, refine: bool = False) -> dict:
    ranking, by_id = rank_niches(s)
    chosen_id = niche_id or ranking[0]["id"]
    if chosen_id not in by_id:
        raise SystemExit(f"Niche inconnue : {chosen_id}. Choix possibles : {', '.join(by_id)}")

    print("\n=== Module 1 — Radar de niches (score /100) ===")
    for i, r in enumerate(ranking, 1):
        mark = "  ← gagnant" if r["id"] == chosen_id else ""
        print(f"{i:>2}. {r['nom']:<45} {r['score']:>5.1f}{mark}")

    state = build_initial_state(s, by_id[chosen_id], ranking)
    if refine and llm.available(s):
        state = refine_formats_with_llm(s, state)
    state = save_state(s, state, reason=f"Initialisation : niche « {state['niche']['nom']} » sélectionnée")

    top3 = ", ".join(f"{r['nom']} ({r['score']})" for r in ranking[:3])
    log_evolution(s, "Initialisation (Module 1)", [
        f"Top 3 des niches : {top3}.",
        f"Niche retenue : **{state['niche']['nom']}** ({'choix manuel' if niche_id else 'gagnant par défaut'}).",
        "Sous-formats de test : " + "; ".join(f"{k} = {v['nom']}" for k, v in state["sous_formats"].items()) + ".",
        f"Allocation du Batch 1 : {state['allocation_batch_suivant']}.",
        f"Règle de monétisation : {state['monetisation']['cta_regle']}",
    ])
    return state

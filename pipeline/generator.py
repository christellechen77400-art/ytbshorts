"""Module 2a — Génération du batch de scripts (JSON structuré) à partir de strategy_state.json."""
from __future__ import annotations

import random
import re

from config import Settings
from pipeline import llm
from pipeline.state import load_posts, now_iso, write_json

WORDS_MIN, WORDS_MAX = 90, 115
SCENES_MIN, SCENES_MAX = 4, 6

POST_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["posts"],
    "properties": {
        "posts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["sous_format", "sujet", "titre_seo", "description_hashtags", "texte_ecran_hook",
                             "voix_off", "scenes_visuelles", "cta_commentaire_epingle"],
                "properties": {
                    "sous_format": {"type": "string"},
                    "sujet": {"type": "string"},
                    "titre_seo": {"type": "string"},
                    "description_hashtags": {"type": "string"},
                    "texte_ecran_hook": {"type": "string"},
                    "voix_off": {"type": "string"},
                    "scenes_visuelles": {"type": "array", "items": {"type": "string"}},
                    "cta_commentaire_epingle": {"type": "string"},
                },
            },
        }
    },
}

SYSTEM_PROMPT = """Tu es scénariste expert YouTube Shorts francophones, obsédé par la rétention.
Tu écris des scripts de 32 à 42 secondes, sans visage, produits à 100 % par IA.
Contraintes absolues pour chaque post :
- texte_ecran_hook : 6 mots maximum, lisible en moins de 2 secondes, crée une tension immédiate.
- voix_off : entre 90 et 115 mots, pas d'introduction, phrases courtes, un seul message, un exemple concret.
- scenes_visuelles : 4 à 6 prompts d'images/vidéos IA, format vertical 9:16, très visuels, sans texte incrusté,
  sans logo de marque ni personne réelle identifiable.
- titre_seo : moins de 70 caractères, mot-clé au début, se termine par #shorts.
- description_hashtags : 2 phrases + 3 à 5 hashtags pertinents ; mentionner « lien affilié » si un produit est cité.
- cta_commentaire_epingle : invite à commenter un mot-clé précis pour recevoir la ressource (pas de lien brut).
- Contenu original et utile (pas de contenu réutilisé ni répétitif), faits vérifiables, aucune promesse de gains.
Réponds uniquement selon le schéma JSON."""


def word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'’-]+\b", text))


def quality_check(post: dict, rules: dict) -> list[str]:
    issues = []
    wc = word_count(post["voix_off"])
    if not WORDS_MIN <= wc <= WORDS_MAX:
        issues.append(f"voix_off = {wc} mots (attendu {WORDS_MIN}-{WORDS_MAX})")
    n = len(post["scenes_visuelles"])
    if not SCENES_MIN <= n <= SCENES_MAX:
        issues.append(f"{n} scènes (attendu {SCENES_MIN}-{SCENES_MAX})")
    if len(post["texte_ecran_hook"].split()) > 6:
        issues.append("hook écran > 6 mots")
    if len(post["titre_seo"]) > 100:
        issues.append("titre > 100 caractères (limite YouTube)")
    max_words = rules.get("mots_par_phrase_max", 12)
    long_sentences = [x for x in re.split(r"[.!?]+", post["voix_off"]) if len(x.split()) > max_words + 3]
    if long_sentences:
        issues.append(f"{len(long_sentences)} phrase(s) trop longue(s) (> {max_words} mots)")
    return issues


def _allocation_plan(state: dict) -> list[str]:
    """Entrelace les sous-formats (A B C A B C A B) pour ne pas biaiser le test par jour/créneau."""
    remaining = {k: int(v) for k, v in state["allocation_batch_suivant"].items() if int(v) > 0}
    plan: list[str] = []
    while remaining:
        for key in list(remaining):
            plan.append(key)
            remaining[key] -= 1
            if not remaining[key]:
                del remaining[key]
    return plan


# ------------------------------------------------------------------ mode simulé

MOCK_TOPICS = {
    "ia_outils": [
        ("un site qui transforme un PDF en quiz", "NotebookLM"), ("une IA qui résume une réunion", "un assistant de notes"),
        ("un outil qui détoure une photo en 1 clic", "un éditeur d'images IA"), ("une IA qui écrit tes mails", "un assistant d'écriture"),
        ("un outil qui crée une présentation", "un générateur de slides"), ("une IA qui traduit une vidéo", "un outil de doublage"),
        ("un outil qui automatise Excel", "un assistant tableur"), ("une IA qui prépare un entretien", "un coach IA"),
        ("un site qui crée un logo", "un générateur de logos"), ("un outil qui organise ta semaine", "un agenda IA"),
        ("une IA qui corrige ton CV", "un correcteur de CV"), ("un outil qui transcrit l'audio", "un outil de transcription"),
    ],
}


def _mock_voice_over(topic: str, tool: str, short: bool) -> str:
    if short:
        sentences = [
            "Arrête de perdre des heures.", f"Il existe {topic}.", f"Ça s'appelle {tool}.",
            "Et c'est gratuit pour commencer.", "Étape une : tu ouvres le site.",
            "Étape deux : tu déposes ton fichier.", "Étape trois : tu cliques sur générer.",
            "Dix secondes plus tard, c'est fait.", "Avant, il me fallait une heure.",
            "Maintenant, deux minutes.", "J'ai testé dix outils similaires.", "Celui-là est le plus simple.",
            "Il marche sur téléphone.", "Il marche sur ordinateur.", "Pas besoin de compte payant.",
            "Pas besoin de savoir coder.", "Garde cette vidéo.", "Tu vas en avoir besoin.",
            "Ma liste complète est épinglée.", "Elle est gratuite.", "Je la mets à jour chaque semaine.",
            "Teste-le ce soir.", "Dis-moi ton résultat en commentaire.", "Je lis tout.",
        ]
    else:
        sentences = [
            "Tu perds probablement des heures chaque semaine.",
            f"Pourtant, il existe {topic}.",
            f"Ça s'appelle {tool} et presque personne ne l'utilise bien.",
            "Première étape, tu ouvres le site et tu déposes simplement ton fichier.",
            "Deuxième étape, tu choisis le résultat que tu veux obtenir en une phrase.",
            "Troisième étape, tu cliques sur générer et tu attends à peine dix secondes.",
            "Avant, cette tâche me prenait au moins une heure, maintenant deux minutes.",
            "J'ai comparé une dizaine d'outils similaires et celui-ci reste le plus simple.",
            "Il fonctionne sur téléphone comme sur ordinateur, sans compte payant.",
            "Tu n'as besoin d'aucune compétence technique pour obtenir un résultat propre.",
            "Enregistre cette vidéo pour la retrouver au moment où tu en auras besoin.",
            "Ma liste complète d'outils est dans le commentaire épinglé.",
            "Elle est gratuite et mise à jour chaque semaine.",
        ]
    words: list[str] = []
    for sentence in sentences:
        if len(words) + len(sentence.split()) > WORDS_MAX:
            break
        words += sentence.split()
    return " ".join(words)


def _mock_post(state: dict, fmt_key: str, idx: int, rng: random.Random) -> dict:
    niche = state["niche"]
    fmt = state["sous_formats"][fmt_key]
    topics = MOCK_TOPICS.get(niche["id"]) or [(f"une astuce {niche['nom'].lower()} n°{i}", "cette méthode") for i in range(12)]
    topic, tool = topics[idx % len(topics)]
    short = state["regles"].get("mots_par_phrase_max", 12) <= 8
    n_scenes = 6 if state["regles"].get("secondes_par_plan", 3.0) <= 2.5 else rng.choice([4, 5, 6])
    hook = fmt.get("hook_ecran") or " ".join(fmt["angle_hook"].split()[:6])
    scenes = [
        f"Gros plan dynamique sur un écran de smartphone affichant {topic}, lumière néon, 9:16, style cinématique",
        "Personne de dos devant un bureau encombré, horloge qui tourne en accéléré, 9:16",
        "Interface épurée d'un outil web futuriste, curseur qui clique, particules lumineuses, 9:16",
        "Barre de progression qui se remplit instantanément, effet de vitesse, 9:16",
        "Comparaison écran divisé : pile de documents à gauche, résultat net à droite, 9:16",
        "Main qui pose un téléphone sur une table, sourire satisfait hors champ, lumière chaude, 9:16",
    ][:n_scenes]
    return {
        "sous_format": fmt_key,
        "sujet": topic,
        "titre_seo": f"{tool.capitalize()} : {topic} (gratuit) #shorts"[:95],
        "description_hashtags": (f"{fmt['nom']} : {topic}. Ma liste complète d'outils est dans le commentaire épinglé "
                                 "(certains liens sont affiliés). #ia #productivité #outilsia #astuce"),
        "texte_ecran_hook": hook,
        "voix_off": _mock_voice_over(topic, tool, short),
        "scenes_visuelles": scenes,
        "cta_commentaire_epingle": "Commente « OUTILS » et je t'envoie ma liste des 30 meilleurs outils IA gratuits 👇 (lien affilié dans ma page liens)",
    }


# ------------------------------------------------------------------ point d'entrée

def generate_batch(s: Settings, state: dict) -> dict:
    plan = _allocation_plan(state)
    existing = load_posts(s)
    start = len(existing) + 1
    batch_no = state.get("batch_courant", 0) + 1
    previous_topics = [p.get("sujet", "") for p in existing][-40:]

    if llm.available(s):
        source = f"llm:{s.llm_model}"
        formats_desc = "\n".join(
            f"- {k} « {v['nom']} » : {v['description']} (angle de hook : {v['angle_hook']}) → {plan.count(k)} post(s)"
            for k, v in state["sous_formats"].items() if plan.count(k)
        )
        prompt = (
            f"Niche : {state['niche']['nom']} — audience : {state['niche']['audience']}. Langue : {state['langue']}.\n"
            f"Génère exactement {len(plan)} posts, dans cet ordre de sous-formats : {plan}.\n"
            f"Sous-formats :\n{formats_desc}\n\n"
            f"Règles de hook (version courante) : {state['regles']['hook']}\n"
            f"Règles de montage : {state['regles']['montage']} (1 plan toutes les {state['regles']['secondes_par_plan']} s)\n"
            f"Règles de rédaction : {state['regles']['redaction']}\n"
            f"Monétisation : {state['monetisation']}\n"
            f"Sujets déjà traités (ne pas répéter) : {previous_topics}"
        )
        raw = llm.call_json(s, system=SYSTEM_PROMPT, prompt=prompt, schema=POST_SCHEMA,
                            label=f"generation:batch_{batch_no:03d}", max_tokens=32000)["posts"]
    else:
        source = "simulation_locale"
        rng = random.Random(s.sim_seed + batch_no)
        raw = [_mock_post(state, key, start + i - 1, rng) for i, key in enumerate(plan)]

    posts = []
    for i, p in enumerate(raw[: len(plan)]):
        post = {
            "id_post": f"P{start + i:03d}",
            "batch": batch_no,
            "strategy_version": state["version"],
            "sous_format": p.get("sous_format") if p.get("sous_format") in state["sous_formats"] else plan[i],
            **{k: p[k] for k in ("sujet", "titre_seo", "description_hashtags", "texte_ecran_hook",
                                 "voix_off", "scenes_visuelles", "cta_commentaire_epingle")},
        }
        post["nb_mots_voix_off"] = word_count(post["voix_off"])
        post["controle_qualite"] = quality_check(post, state["regles"]) or ["OK"]
        post["statut"] = "script"
        posts.append(post)

    batch = {"batch": batch_no, "genere_le": now_iso(), "source": source,
             "strategy_version": state["version"], "allocation": state["allocation_batch_suivant"], "posts": posts}
    write_json(s.output_dir / "batches" / f"batch_{batch_no:03d}.json", batch)
    (s.output_dir / "batches" / f"batch_{batch_no:03d}.md").write_text(to_markdown(batch, state), encoding="utf-8")
    return batch


def to_markdown(batch: dict, state: dict) -> str:
    """Version lisible du batch, pour la relecture humaine."""
    L = [f"# Batch {batch['batch']} — {state['niche']['nom']}", "",
         f"Source : {batch['source']} · stratégie v{batch['strategy_version']} · allocation {batch['allocation']}", ""]
    for p in batch["posts"]:
        fmt = state["sous_formats"].get(p["sous_format"], {}).get("nom", "")
        L += [f"## {p['id_post']} — format {p['sous_format']} « {fmt} »", "",
              f"**Titre :** {p['titre_seo']}  ", f"**Hook écran (0-2 s) :** {p['texte_ecran_hook']}  ",
              f"**Contrôle qualité :** {', '.join(p['controle_qualite'])} ({p['nb_mots_voix_off']} mots)", "",
              f"**Voix off :** {p['voix_off']}", "", "**Scènes :**"]
        L += [f"{i}. {sc}" for i, sc in enumerate(p["scenes_visuelles"], 1)]
        L += ["", f"**Description :** {p['description_hashtags']}  ",
              f"**Commentaire épinglé :** {p['cta_commentaire_epingle']}", "", "---", ""]
    return "\n".join(L)

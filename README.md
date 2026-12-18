# Pipeline YouTube Shorts en boucle fermée

**Analyse de marché → Production → Publication → Mesure → Réadaptation**, en autonomie, avec garde-fous.

Objectif : atteindre la monétisation (YPP : 1 000 abonnés + 10 M vues Shorts sur 90 jours ; affiliation et produit numérique dès le 1er post) en laissant les données décider du format gagnant.

## Démarrage rapide (aucune clé nécessaire)

```bash
python3 main.py simulate --reset     # test complet en DRY_RUN : niche → batch 1 → audit simulé → batch 2
python3 -m unittest discover -s tests -v
open reports/dashboard_latest.html   # tableau de bord
```

Python 3.10+ uniquement : le mode DRY_RUN n'utilise que la bibliothèque standard.

## Architecture

```
main.py                     CLI : init | generate | produce | publish | audit | cycle | simulate | status
                            | doctor | youtube-login | render
check_setup.py              diagnostic des clés et fichiers OAuth (aucune valeur affichée)
config.py                   lecture de .env, garde-fous
strategy_state.json         « cerveau » versionné (niche, sous-formats, allocation, règles, audits)
evolution_log.md            raison exacte de chaque pivot
data/niches.json            catalogue de niches + sous-formats + règles de monétisation
pipeline/niche_analyzer.py  Module 1 — radar et score /100 des niches
pipeline/generator.py       Module 2 — batch de scripts JSON (Claude, ou générateur local)
pipeline/video_provider.py  Module 2 — vidéo 1080x1920 : mock | ffmpeg | kling | everygen | skydive
pipeline/media.py           Module 2 — images par scène (local | replicate) et voix ElevenLabs horodatée
pipeline/youtube_client.py  Module 2-3 — programmation, upload Data API v3, métriques Analytics API + simulateur
pipeline/optimizer.py       Module 3 — règles strictes de réadaptation
pipeline/budget.py          Module 4 — plafond MAX_MONTHLY_COST_EUR (registre state/cost_ledger.json)
pipeline/dashboard.py       Module 4 — tableau de bord Markdown + HTML à chaque cycle
pipeline/llm.py             appel Claude (sortie JSON structurée, repli automatique en cas de refus)
n8n/workflow_shorts.json    option : orchestration n8n (cron quotidien + alerte ntfy si échec)
docs/exemple_simulation/    résultat du test DRY_RUN livré avec le projet
```

Fichiers produits à l'exécution (non versionnés) : `state/posts.json` (tous les posts + métriques), `state/history/` (chaque version de la stratégie), `output/batches/`, `output/videos/<id_post>/` (render_plan.json, subtitles.srt, final.mp4), `reports/`.

## Les 4 modules

### 1. Radar & sélection de niche
Score /100 = RPM Shorts (25) + affiliation (25) + facilité IA (15) + faible saturation (15) + faible risque de démonétisation (15) + tendance (5). Le Top 3 est enregistré, le gagnant devient la niche par défaut avec 3 sous-formats A/B/C et ses règles de monétisation.
Résultat actuel : **IA & outils de productivité (72,5)**, devant Finance perso (69) et Business en ligne (64).
`python3 main.py init --niche finance_perso` pour forcer une autre niche ; `--refine` pour que Claude affine les sous-formats.

### 2. Production automatisée
- Scripts : `id_post`, `sous_format`, `titre_seo`, `description_hashtags`, `texte_ecran_hook` (≤ 6 mots), `voix_off` (90-115 mots), `scenes_visuelles` (4-6 prompts 9:16), `cta_commentaire_epingle`, avec contrôle qualité automatique.
- Sous-formats entrelacés (A B C A B C…) pour ne pas biaiser le test par jour ou par créneau.
- Vidéo (`VIDEO_PROVIDER=ffmpeg`) : vrai MP4 1080x1920 prêt à publier.
  - Une image par scène : `IMAGE_PROVIDER=replicate` (IA FLUX schnell, ≈ 0,003 € l'image) ou `local` (gratuit : vos images déposées dans `output/videos/<id_post>/images/scene_1.jpg`…, sinon des dégradés).
  - Effet Ken Burns (zoom avant/arrière, panoramiques, « punch » à 0 s) ; coupes calées sur le début des mots, toutes les N s selon `strategy_state.json`.
  - Voix `TTS_PROVIDER=elevenlabs` (horodatage de chaque caractère) → sous-titres synchronisés mot à mot, mot prononcé surligné en jaune ; hook écran 0-2 s.
  - Musique optionnelle, son normalisé à −14 LUFS.
  - Images et voix déjà produites sont réutilisées : relancer un rendu ne refacture rien. `python3 main.py render --post P001` rend un seul post pour contrôle.
  - Les fournisseurs API (Kling, EveryGen, Skydive) génèrent un clip par scène puis FFmpeg assemble ; le format exact de la requête est à adapter dans `ApiVideoProvider._request_clip`.
- Publication : upload privé + `publishAt` (programmation native YouTube), 5 Shorts/semaine du lundi au vendredi, en alternant 12 h 30 et 18 h 30 ; divulgation « contenu synthétique » activée ; CTA publié en commentaire (épinglage manuel : non exposé par l'API).

### 3. Boucle d'analyse & réadaptation
Déclenchée tous les 8 posts (J+11, J+22…), 48 h après le dernier post du palier. Règles appliquées **par le code** (Claude ne fait que rédiger) :

| Condition | Action |
|---|---|
| % regardé vs swipé moyen < 65 % | règles de hook réécrites (plus directes, choc visuel dès 0 s) |
| % rétention moyen < 70 % | phrases −4 mots (min 6) et 1 plan toutes les 2,5 s max |
| dernier format ≥ 10 points sous la **médiane** | il est **éliminé** |
| dernier format < 10 points sous la médiane | **sursis** : pas d'élimination sur un petit échantillon, il garde 1 place de test |
| toujours | batch suivant : **70 %** gagnant + **30 %** test (nouvelle variante dérivée du gagnant, partagée avec le format en sursis) |

Score composite /100 : attention 35 + rétention 35 + abonnés/1000 vues 15 + (partages + commentaires)/1000 vues 15.
Chaque audit crée une nouvelle version de `strategy_state.json` (l'ancienne est archivée dans `state/history/`) et une entrée dans `evolution_log.md`.

> Limite honnête : le « % regardé vs swipé » de YouTube Studio n'est pas fourni tel quel par l'API Analytics. Il est approché par `engagedViews / views`. Avec 8 posts et 3 formats, l'échantillon reste petit : le premier audit donne une tendance, la confirmation vient aux audits suivants.

### 4. Garde-fous & pilotage
- `DRY_RUN=true` par défaut : aucune requête YouTube ; métriques simulées (graine fixe, reproductible). Images et voix payantes ne sont appelées que si leurs clés sont dans `.env`, sous le plafond. `simulate` n'en consomme jamais.
- `python3 main.py doctor` (+ `--online`) : vérifie outils, paquets, clés et OAuth sans jamais afficher une valeur.
- `MAX_MONTHLY_COST_EUR` : chaque appel est estimé **avant** d'être lancé et refusé s'il ferait dépasser le plafond ; coûts réels enregistrés dans `state/cost_ledger.json`. Estimation pessimiste d'un batch de 8 scripts sur Claude Opus 5.5 : ≈ 0,60 € (coût réel attendu nettement inférieur).
- Tableau de bord `reports/dashboard_latest.html` / `.md` à chaque cycle ; `python3 main.py status` en terminal.

## Passer en production (dans l'ordre)

Chaque étape se vérifie avec `python3 main.py doctor --online` (aucune valeur secrète affichée).

1. Sur votre Mac : cloner le dépôt, `brew install ffmpeg`, `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`, `cp .env.example .env`.
2. Clé Claude dans `.env` (`ANTHROPIC_API_KEY`), puis `python3 main.py init --reset` et `python3 main.py generate` : relire `output/batches/batch_001.md` (≈ 0,15 € par batch).
3. Rendu d'un post pour contrôle : `python3 main.py produce` (gratuit avec `IMAGE_PROVIDER=local`) ou `python3 main.py render --post P001`.
4. Voix : `TTS_PROVIDER=elevenlabs` + `ELEVENLABS_API_KEY` + `ELEVENLABS_VOICE_ID`, puis `render --post P001`. Optionnel : images IA avec `IMAGE_PROVIDER=replicate` + `REPLICATE_API_TOKEN`.
5. YouTube : projet Google Cloud → activer *YouTube Data API v3* et *YouTube Analytics API* → écran de consentement OAuth (votre compte en utilisateur test) → identifiant OAuth « Application de bureau » → fichier téléchargé en `secrets/client_secret.json` → `python3 main.py youtube-login`. Tant que le projet Google n'a pas passé l'audit de conformité de l'API, YouTube peut verrouiller en privé les vidéos uploadées : prévoir la demande d'audit.
6. Passer `DRY_RUN=false`, lancer `python3 main.py cycle` une fois à la main, vérifier dans YouTube Studio.
7. Planifier `python3 main.py cycle` chaque jour (cron : `17 9 * * * cd /chemin/ytbshorts && .venv/bin/python main.py cycle >> reports/cron.log 2>&1`, ou importer `n8n/workflow_shorts.json`).

`cycle` est idempotent : audit si un palier de 8 posts est mûr, nouveau batch si moins d'une semaine de publications est en stock, production, programmation, tableau de bord.

## Conformité YouTube (YPP)
Contenu original et transformé (pas de contenu réutilisé), divulgation IA activée, pas de promesse de gains, mention « lien affilié » dans la description et le commentaire, vérification des faits. La règle de monétisation de la niche est stockée dans `strategy_state.json` → `monetisation`.

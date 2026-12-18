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
config.py                   lecture de .env, garde-fous
strategy_state.json         « cerveau » versionné (niche, sous-formats, allocation, règles, audits)
evolution_log.md            raison exacte de chaque pivot
data/niches.json            catalogue de niches + sous-formats + règles de monétisation
pipeline/niche_analyzer.py  Module 1 — radar et score /100 des niches
pipeline/generator.py       Module 2 — batch de scripts JSON (Claude, ou générateur local)
pipeline/video_provider.py  Module 2 — vidéo 1080x1920 : mock | ffmpeg | kling | everygen | skydive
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
- Vidéo : `VIDEO_PROVIDER=ffmpeg` produit un vrai MP4 1080x1920 (plans toutes les N s, hook 0-2 s, sous-titres dynamiques 3 mots, voix ElevenLabs si configurée, musique à −20 dB). Les fournisseurs API (Kling, EveryGen, Skydive) génèrent un clip par scène puis FFmpeg assemble : le format exact de la requête est à adapter dans `ApiVideoProvider._request_clip` une fois le compte ouvert.
- Publication : upload privé + `publishAt` (programmation native YouTube), 5 Shorts/semaine du lundi au vendredi, en alternant 12 h 30 et 18 h 30 ; divulgation « contenu synthétique » activée ; CTA publié en commentaire (épinglage manuel : non exposé par l'API).

### 3. Boucle d'analyse & réadaptation
Déclenchée tous les 8 posts (J+11, J+22…), 48 h après le dernier post du palier. Règles appliquées **par le code** (Claude ne fait que rédiger) :

| Condition | Action |
|---|---|
| % regardé vs swipé moyen < 65 % | règles de hook réécrites (plus directes, choc visuel dès 0 s) |
| % rétention moyen < 70 % | phrases −4 mots (min 6) et 1 plan toutes les 2,5 s max |
| toujours | le sous-format au score composite le plus faible est **éliminé** |
| toujours | batch suivant : **70 %** gagnant + **30 %** nouvelle variante dérivée du gagnant |

Score composite /100 : attention 35 + rétention 35 + abonnés/1000 vues 15 + (partages + commentaires)/1000 vues 15.
Chaque audit crée une nouvelle version de `strategy_state.json` (l'ancienne est archivée dans `state/history/`) et une entrée dans `evolution_log.md`.

> Limite honnête : le « % regardé vs swipé » de YouTube Studio n'est pas fourni tel quel par l'API Analytics. Il est approché par `engagedViews / views`. Avec 8 posts et 3 formats, l'échantillon reste petit : le premier audit donne une tendance, la confirmation vient aux audits suivants.

### 4. Garde-fous & pilotage
- `DRY_RUN=true` par défaut : aucune requête YouTube ni appel API vidéo/voix payant ; métriques simulées (graine fixe, reproductible).
- `MAX_MONTHLY_COST_EUR` : chaque appel est estimé **avant** d'être lancé et refusé s'il ferait dépasser le plafond ; coûts réels enregistrés dans `state/cost_ledger.json`. Estimation pessimiste d'un batch de 8 scripts sur Claude Opus 5.5 : ≈ 0,60 € (coût réel attendu nettement inférieur).
- Tableau de bord `reports/dashboard_latest.html` / `.md` à chaque cycle ; `python3 main.py status` en terminal.

## Passer en production (dans l'ordre)

1. `pip install -r requirements.txt` et FFmpeg installé.
2. `cp .env.example .env`, puis remplir **vous-même** les clés (ne jamais les coller dans une conversation) :
   - Claude : clé API dans `ANTHROPIC_API_KEY` (console Anthropic).
   - YouTube : projet Google Cloud → activer *YouTube Data API v3* et *YouTube Analytics API* → identifiants OAuth « application de bureau » → `secrets/client_secret.json`. Le 1er lancement ouvre le navigateur pour autoriser la chaîne. Tant que le projet Google n'a pas passé l'audit de conformité de l'API, YouTube peut forcer les vidéos uploadées en privé : prévoir la demande d'audit.
   - Optionnel : ElevenLabs (`TTS_PROVIDER=elevenlabs`), API vidéo, musique libre de droits.
3. Toujours en `DRY_RUN=true` : `python3 main.py init --reset`, puis `python3 main.py cycle` pour vérifier les vrais scripts Claude et les vraies vidéos.
4. Passer `DRY_RUN=false` et planifier `python3 main.py cycle` une fois par jour (cron : `17 9 * * * cd /chemin/ytbshorts && python3 main.py cycle >> reports/cron.log 2>&1`, ou importer `n8n/workflow_shorts.json`).

`cycle` est idempotent : audit si un palier de 8 posts est mûr, nouveau batch si moins d'une semaine de publications est en stock, production, programmation, tableau de bord.

## Conformité YouTube (YPP)
Contenu original et transformé (pas de contenu réutilisé), divulgation IA activée, pas de promesse de gains, mention « lien affilié » dans la description et le commentaire, vérification des faits. La règle de monétisation de la niche est stockée dans `strategy_state.json` → `monetisation`.

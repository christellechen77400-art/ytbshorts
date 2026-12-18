# Passation — Pipeline YouTube Shorts

## État au 18/12/2026 (lot 1 : prêt pour le réel)
- Les 4 modules tournent en DRY_RUN : 10 tests unitaires OK, simulation complète OK (`docs/exemple_simulation/`).
- Niche par défaut : **IA & outils de productivité** (72,5/100).
- **Rendu vidéo** (`pipeline/video_provider.py` + `pipeline/media.py`) : une image par scène avec effet Ken Burns, coupes calées sur les mots, hook 0-2 s, sous-titres ASS mot à mot (mot prononcé en jaune), son à −14 LUFS. Rendu ≈ 40 s par Short. Vérifié en local avec images gratuites et voix factice en cache.
- **ElevenLabs** intégré via `/v1/text-to-speech/{voice}/with-timestamps` (sous-titres calés sur la vraie voix) ; **Replicate FLUX schnell** pour les images IA. Les deux ont été vérifiés dans les SDK officiels, mais pas encore appelés pour de vrai (clés requises, et hôtes bloqués depuis l'environnement cloud).
- **Règle de prudence** : un format n'est éliminé que s'il est ≥ 10 points sous la médiane ; sinon sursis (1 place de test).
- **Diagnostic** : `python3 main.py doctor [--online]`, sans jamais afficher de secret.
- Nouvelles commandes : `doctor`, `youtube-login`, `render --post P001`. Relecture : `output/batches/batch_NNN.md`.

## Parcours manuel de Christelle (une étape à la fois, OK avant la suivante)
0. Projet sur le Mac + dépendances + `.env`.
1. Clé Claude → `generate` → relecture des 8 scripts.
2. Rendu d'un Short gratuit (`render`).
3. ElevenLabs (clé + voix) → `render`. Optionnel : Replicate.
4. Google Cloud OAuth → `secrets/client_secret.json` → `youtube-login`.
5. `DRY_RUN=false` + 1 cycle manuel, vérification dans YouTube Studio.
6. Cron quotidien.

Étape en cours : voir la dernière réponse de la conversation (démarrage : étape 0).

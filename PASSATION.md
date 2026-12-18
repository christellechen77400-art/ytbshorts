# Passation — Pipeline YouTube Shorts

## État au 18/12/2026 (lot 0 : fondations)
- Les 4 modules sont codés et testés en DRY_RUN : 6 tests unitaires OK, simulation complète OK (`docs/exemple_simulation/`).
- Niche retenue par défaut : **IA & outils de productivité** (72,5/100) ; Top 3 complété par Finance perso (69) et Business en ligne (64).
- Simulation : l'audit 1 élimine C « Top 3 express », garde A « L'outil IA caché » comme gagnant, crée la variante D, passe en 1 plan / 2,5 s et phrases ≤ 8 mots ; Batch 2 = 6 A + 2 D.
- Rendu FFmpeg réel vérifié : MP4 1080x1920 de 40,7 s, hook 0-2 s, sous-titres dynamiques (≈ 16 s de rendu par vidéo).
- Appel Claude vérifié jusqu'à l'envoi réseau avec le SDK `anthropic` 2.22 (paramètres acceptés) ; garde-fou budget vérifié.

## Ce qui n'est PAS encore vérifié (nécessite les clés de Christelle)
- Vraie génération Claude (qualité des scripts, coût réel par batch).
- Upload et programmation YouTube, lecture YouTube Analytics (OAuth + audit de conformité Google possible).
- ElevenLabs et API vidéo (Kling / EveryGen / Skydive) : `_request_clip` est un squelette générique à adapter au contrat du fournisseur.
- Scènes visuelles : le rendu local utilise des fonds colorés ; les vrais visuels viendront de l'API vidéo ou d'un générateur d'images à brancher.

## Prochains lots proposés
1. Brancher la clé Claude, `init --reset`, un `cycle` en DRY_RUN : relire 8 vrais scripts.
2. Générateur d'images 9:16 par scène (pour des vidéos crédibles sans API vidéo payante) + voix ElevenLabs.
3. OAuth YouTube + premier upload en privé, puis `DRY_RUN=false` et cron quotidien.
4. Mise à jour du catalogue de niches à partir des vraies données après 2 audits.

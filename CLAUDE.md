# RÈGLES D'AUTOMATISATION (à respecter par toute session)
1. Mémoire sur disque : lire PASSATION.md, README.md et evolution_log.md ; tout ce qui doit survivre s'écrit dans ces fichiers.
2. Script plutôt que consigne : ce qui se répète devient une commande de main.py ou un script ; jamais de longue commande shell.
3. Recherche : une question précise, 5 min et 30 000 jetons au plus.
4. Tout en français, UTF-8.

# Projet
Pipeline YouTube Shorts en boucle fermée (Python 3.10+, stdlib en DRY_RUN). Vérification : `python3 -m unittest discover -s tests` puis `python3 main.py simulate --reset`.
Ne jamais lire ni afficher `.env` ou `secrets/`. Ne jamais passer `DRY_RUN=false` sans accord explicite.

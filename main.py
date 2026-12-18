#!/usr/bin/env python3
"""Pipeline YouTube Shorts en boucle fermée — point d'entrée.

Commandes :
  init      Module 1 : analyse des niches, sélection, strategy_state.json initial
  generate  Module 2 : batch de scripts JSON (+ programmation des créneaux)
  produce   Module 2 : rendu vidéo des scripts (VIDEO_PROVIDER)
  publish   Module 2 : upload + programmation YouTube (simulé si DRY_RUN=true)
  audit     Module 3 : métriques + réadaptation (si 8 posts publiés non audités)
  cycle     Un tour complet de boucle (à lancer par cron / n8n, ex. chaque jour à 9 h)
  simulate  Test de bout en bout en DRY_RUN : init → batch 1 → audit simulé → batch 2
  status    Résumé terminal + tableau de bord
  doctor    Diagnostic : outils, clés, OAuth (jamais de valeur affichée) ; --online teste les clés
  youtube-login  Autorise la chaîne YouTube (ouvre le navigateur une fois, crée secrets/token.json)
  render    Rend la vidéo d'un seul post pour contrôle : render --post P001
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from datetime import datetime, timedelta, timezone

from config import Settings, load_settings
from pipeline import dashboard, generator, niche_analyzer, optimizer, video_provider, youtube_client
from pipeline.budget import BudgetExceeded
from pipeline.llm import LLMError
from pipeline.media import MediaError
from pipeline.state import load_posts, load_state, save_state, upsert_posts


def reset_runtime(s: Settings) -> None:
    """Efface l'état d'exécution (posts, versions, vidéos, rapports, journal). Le catalogue est conservé."""
    for p in ("state", "output", "reports"):
        shutil.rmtree(s.root / p, ignore_errors=True)
    for f in (s.state_path, s.evolution_log):
        f.unlink(missing_ok=True)


def cmd_init(s: Settings, args) -> None:
    if getattr(args, "reset", False):
        reset_runtime(s)
    elif load_posts(s):
        sys.exit("Des posts existent déjà : utilisez `init --reset` pour repartir de zéro (l'historique sera effacé).")
    state = niche_analyzer.run(s, niche_id=args.niche, refine=args.refine)
    dashboard.render(s, state, f"v{state['version']:03d}_init")


def cmd_generate(s: Settings, _args=None) -> list[dict]:
    state = load_state(s)
    batch = generator.generate_batch(s, state)
    scheduled = [p for p in load_posts(s) if p.get("publication_prevue")]
    after = max((datetime.fromisoformat(p["publication_prevue"]) for p in scheduled), default=None)
    posts = youtube_client.schedule(s, batch["posts"], after=after)
    upsert_posts(s, posts)
    state["batch_courant"] = batch["batch"]
    save_state(s, state, reason=f"Batch {batch['batch']} généré ({len(posts)} posts, source {batch['source']})")
    issues = [f"{p['id_post']}: {', '.join(p['controle_qualite'])}" for p in posts if p["controle_qualite"] != ["OK"]]
    print(f"\n=== Module 2 — Batch {batch['batch']} : {len(posts)} scripts ({batch['source']}) ===")
    for p in posts:
        print(f"  {p['id_post']} [{p['sous_format']}] {p['publication_prevue'][:16]}  {p['nb_mots_voix_off']} mots  « {p['texte_ecran_hook']} »")
    if issues:
        print("  ⚠ Contrôle qualité : " + " | ".join(issues))
    return posts


def cmd_produce(s: Settings, _args=None) -> None:
    state = load_state(s)
    todo = [p for p in load_posts(s) if p["statut"] == "script"]
    upsert_posts(s, video_provider.produce_batch(s, state, todo))
    print(f"[produce] {len(todo)} vidéo(s) traitée(s) avec VIDEO_PROVIDER={s.video_provider}.")


def cmd_publish(s: Settings, _args=None) -> None:
    state = load_state(s)
    todo = [p for p in load_posts(s) if p["statut"] == "produit"]
    upsert_posts(s, youtube_client.publish_posts(s, todo))
    state["posts_publies"] = state.get("posts_publies", 0) + len(todo)
    save_state(s, state, reason=f"{len(todo)} post(s) programmé(s){' (simulation)' if s.dry_run else ''}")
    print(f"[publish] {len(todo)} post(s) {'programmés en simulation (DRY_RUN)' if s.dry_run else 'uploadés et programmés'}.")


def _audit_is_due(s: Settings, state: dict) -> list[dict]:
    posts = optimizer.pending_audit_posts(s, state)
    if not posts or s.dry_run:
        return posts
    # En production : attendre que le dernier post du palier soit en ligne depuis METRICS_SETTLE_HOURS.
    last = datetime.fromisoformat(posts[-1]["publication_prevue"])
    return posts if datetime.now(timezone.utc) - last >= timedelta(hours=s.metrics_settle_hours) else []


def cmd_audit(s: Settings, _args=None) -> None:
    state = load_state(s)
    posts = _audit_is_due(s, state)
    record = optimizer.run_audit(s, state, posts) if posts else None
    if not posts:
        print("[audit] Aucun palier d'audit atteint pour l'instant.")
    if record:
        print(f"\n=== Module 3 — Audit {record['audit']} → strategy_state v{record['version']} ===")
        for r in record["raisons"]:
            print(f"  • {r}")
        print(f"  Synthèse : {record['synthese']}")
    state = load_state(s)
    dashboard.render(s, state, f"v{state['version']:03d}_audit")


def cmd_cycle(s: Settings, _args=None) -> None:
    """Un tour de boucle idempotent : audit si dû, puis réapprovisionnement de la file de publication."""
    cmd_audit(s)
    upcoming = [p for p in load_posts(s) if p["statut"] in {"script", "produit"}
                or (p.get("publication_prevue") and datetime.fromisoformat(p["publication_prevue"]) > datetime.now(timezone.utc))]
    if len(upcoming) < s.posts_per_week:   # moins d'une semaine d'avance → nouveau batch
        cmd_generate(s)
    cmd_produce(s)
    cmd_publish(s)
    state = load_state(s)
    out = dashboard.render(s, state, f"v{state['version']:03d}_cycle")
    dashboard.print_summary(s, state)
    print(f"Tableau de bord : {out['html']}")


def cmd_simulate(s: Settings, args) -> None:
    if not s.dry_run:
        sys.exit("`simulate` exige DRY_RUN=true.")
    if args.reset:
        reset_runtime(s)
    # La simulation ne consomme jamais de crédits médias, quelle que soit la configuration de .env.
    s.video_provider, s.image_provider, s.tts_provider = "mock", "local", "none"
    print("################ SIMULATION DRY_RUN DE BOUT EN BOUT ################")
    cmd_init(s, args)
    cmd_generate(s); cmd_produce(s); cmd_publish(s)                 # Batch 1 : posts 1-8
    s1 = load_state(s)
    dashboard.render(s, s1, f"v{s1['version']:03d}_batch1")
    cmd_audit(s)                                                     # J+11 simulé
    cmd_generate(s)                                                  # Batch 2 réalloué 70/30
    cmd_produce(s); cmd_publish(s)
    state = load_state(s)
    out = dashboard.render(s, state, f"v{state['version']:03d}_batch2")
    dashboard.print_summary(s, state)
    print(f"\nTableau de bord : {out['html']}\nJournal : {s.evolution_log}")


def cmd_doctor(s: Settings, args) -> None:
    import check_setup
    sys.exit(check_setup.run(online=args.online))


def cmd_youtube_login(s: Settings, _args=None) -> None:
    yt, _ = youtube_client.YouTubeClient(s)._services()
    items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    print(f"Autorisation OK — chaîne : « {items[0]['snippet']['title']} »" if items
          else "Autorisation OK, mais aucune chaîne YouTube sur ce compte Google.")


def cmd_render(s: Settings, args) -> None:
    """Rend un seul post avec la configuration courante (images, voix) : contrôle qualité à faible coût."""
    state = load_state(s)
    posts = {p["id_post"]: p for p in load_posts(s)}
    post_id = args.post or next(iter(posts), None)
    if post_id not in posts:
        sys.exit(f"Post introuvable : {post_id}. Lancez d'abord `generate`.")
    if s.video_provider == "mock":
        s.video_provider = "ffmpeg"
    result = video_provider.get_provider(s).produce(posts[post_id], state)
    print(f"[render] {post_id} → {result.get('video_path')} ({result['duree_s']:.1f} s, {result['nb_plans']} plans, "
          f"voix : {result.get('voix', '—')}, images : {result.get('images', '—')})")


def cmd_status(s: Settings, _args=None) -> None:
    state = load_state(s)
    dashboard.print_summary(s, state)
    print(dashboard.render(s, state, f"v{state['version']:03d}_status")["markdown"])


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["init", "generate", "produce", "publish", "audit", "cycle", "simulate",
                                        "status", "doctor", "youtube-login", "render"])
    ap.add_argument("--niche", help="Forcer une niche (id du catalogue data/niches.json)")
    ap.add_argument("--refine", action="store_true", help="Faire affiner les sous-formats par Claude (init)")
    ap.add_argument("--reset", action="store_true", help="init / simulate : repartir d'un état vierge")
    ap.add_argument("--online", action="store_true", help="doctor : tester chaque clé par un appel gratuit")
    ap.add_argument("--post", help="render : identifiant du post (ex. P001)")
    args = ap.parse_args(argv)

    s = load_settings()
    os.chdir(s.root)
    handlers = {"init": cmd_init, "generate": cmd_generate, "produce": cmd_produce, "publish": cmd_publish,
                "audit": cmd_audit, "cycle": cmd_cycle, "simulate": cmd_simulate, "status": cmd_status,
                "doctor": cmd_doctor, "youtube-login": cmd_youtube_login, "render": cmd_render}
    try:
        handlers[args.command](s, args)
    except BudgetExceeded as exc:
        sys.exit(f"[garde-fou] {exc}")
    except LLMError as exc:
        sys.exit(f"[llm] {exc}")
    except MediaError as exc:
        sys.exit(f"[média] {exc}")


if __name__ == "__main__":
    main()

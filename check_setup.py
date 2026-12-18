#!/usr/bin/env python3
"""Diagnostic de configuration : `python3 check_setup.py` (ou `python3 main.py doctor`).

Vérifie outils, paquets, fichier .env, clés API et fichiers OAuth SANS JAMAIS afficher une valeur
secrète (seulement présent / absent / format reconnu). Avec `--online`, teste chaque clé par un
appel gratuit (liste des modèles Claude, compte ElevenLabs, compte Replicate, chaîne YouTube).

Code de sortie : 0 si la configuration actuelle peut tourner, 1 sinon.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

from config import ROOT, Settings, load_settings

OK, WARN, KO, INFO = "✅", "⚠️ ", "❌", "ℹ️ "


class Report:
    def __init__(self):
        self.blocking = 0
        self.next_steps: list[str] = []

    def line(self, status: str, label: str, detail: str = "") -> None:
        if status == KO:
            self.blocking += 1
        print(f"  {status} {label}" + (f" — {detail}" if detail else ""))

    def section(self, title: str) -> None:
        print(f"\n{title}")


def _key_state(value: str, prefixes: tuple[str, ...] = ()) -> tuple[bool, str]:
    """Décrit une clé sans la révéler."""
    if not value:
        return False, "absente"
    if prefixes and not value.startswith(prefixes):
        return True, "présente (format inhabituel, à vérifier)"
    return True, "présente"


def _get_json(url: str, headers: dict, timeout: int = 20) -> dict:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _online(label: str, fn) -> tuple[str, str]:
    try:
        return OK, fn()
    except urllib.error.HTTPError as exc:
        return KO, f"{label} refusée (HTTP {exc.code}) : clé invalide, expirée ou droits insuffisants"
    except Exception as exc:  # noqa: BLE001 — diagnostic : on affiche le type, jamais la clé
        return KO, f"{label} impossible : {type(exc).__name__}: {str(exc)[:120]}"


def check_tools(r: Report, s: Settings) -> None:
    r.section("1. Outils")
    v = sys.version_info
    r.line(OK if v >= (3, 10) else KO, f"Python {v.major}.{v.minor}", "" if v >= (3, 10) else "3.10 minimum requis")
    ff = shutil.which("ffmpeg")
    if not ff:
        r.line(KO if s.video_provider != "mock" else WARN, "FFmpeg", "introuvable (Mac : `brew install ffmpeg`)")
    else:
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        missing = [f for f in ("zoompan", "ass", "loudnorm", "gradients") if f" {f} " not in filters]
        r.line(OK if not missing else KO, "FFmpeg", "filtres OK" if not missing else f"filtres manquants : {missing} (FFmpeg avec libass requis)")
    r.line(OK if shutil.which("ffprobe") else WARN, "ffprobe")
    if shutil.which("fc-list"):
        fonts = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True).stdout
        found = s.subtitle_font.lower() in fonts.lower()
        r.line(OK if found else WARN, f"Police des sous-titres « {s.subtitle_font} »",
               "" if found else "non trouvée : une police de remplacement sera utilisée (SUBTITLE_FONT)")


def check_packages(r: Report, s: Settings) -> None:
    r.section("2. Paquets Python (production)")
    needs = {"anthropic": s.llm_provider == "anthropic" and bool(s.anthropic_api_key),
             "googleapiclient": not s.dry_run,
             "google_auth_oauthlib": not s.dry_run}
    for pkg, required in needs.items():
        present = importlib.util.find_spec(pkg) is not None
        status = OK if present else (KO if required else WARN)
        r.line(status, pkg, "" if present else "absent → `pip install -r requirements.txt`")


def check_env(r: Report, s: Settings, online: bool) -> None:
    r.section("3. Fichier .env et clés")
    env = ROOT / ".env"
    if not env.exists():
        r.line(WARN, ".env", "absent → `cp .env.example .env` (valeurs par défaut utilisées pour l'instant)")
    else:
        r.line(OK, ".env", "présent")
    r.line(INFO, f"DRY_RUN = {'true (rien n’est publié sur YouTube)' if s.dry_run else 'false (PUBLICATION RÉELLE)'}")
    r.line(INFO, f"Plafond MAX_MONTHLY_COST_EUR = {s.max_monthly_cost_eur:.2f} €")
    r.line(INFO, f"Rendu : VIDEO_PROVIDER={s.video_provider} · IMAGE_PROVIDER={s.image_provider} · TTS_PROVIDER={s.tts_provider}")

    # Claude
    has, desc = _key_state(s.anthropic_api_key, ("sk-ant-",))
    if s.llm_provider != "anthropic":
        r.line(INFO, "ANTHROPIC_API_KEY", f"non utilisée (LLM_PROVIDER={s.llm_provider})")
    else:
        r.line(OK if has else WARN, "ANTHROPIC_API_KEY", desc + ("" if has else " → scripts générés en mode simulé"))
        if has and online and importlib.util.find_spec("anthropic"):
            def claude():
                import anthropic
                ids = [m.id for m in anthropic.Anthropic(api_key=s.anthropic_api_key).models.list(limit=50)]
                return f"clé valide ; modèle {s.llm_model} {'disponible' if s.llm_model in ids else 'NON listé pour ce compte'}"
            r.line(*_online("Connexion Claude", claude))
        if not has:
            r.next_steps.append("Ajouter ANTHROPIC_API_KEY dans .env")

    # ElevenLabs
    if s.tts_provider == "elevenlabs":
        has, desc = _key_state(s.elevenlabs_api_key)
        r.line(OK if has else KO, "ELEVENLABS_API_KEY", desc)
        r.line(OK if s.elevenlabs_voice_id else KO, "ELEVENLABS_VOICE_ID", "présent" if s.elevenlabs_voice_id else "absent")
        if has and online:
            def eleven():
                sub = _get_json("https://api.elevenlabs.io/v1/user", {"xi-api-key": s.elevenlabs_api_key}).get("subscription", {})
                _get_json(f"https://api.elevenlabs.io/v1/voices/{s.elevenlabs_voice_id}", {"xi-api-key": s.elevenlabs_api_key})
                used, limit = sub.get("character_count", 0), sub.get("character_limit", 0)
                return f"clé et voix valides ; quota {used}/{limit} caractères (≈ {max(limit - used, 0) // 650} Shorts restants)"
            r.line(*_online("Connexion ElevenLabs", eleven))
    else:
        r.line(INFO, "ElevenLabs", "non activé (TTS_PROVIDER=none → vidéos sans voix)")

    # Replicate
    if s.image_provider == "replicate":
        has, desc = _key_state(s.replicate_api_token, ("r8_",))
        r.line(OK if has else KO, "REPLICATE_API_TOKEN", desc)
        if has and online:
            def repl():
                acc = _get_json("https://api.replicate.com/v1/account", {"Authorization": f"Bearer {s.replicate_api_token}"})
                return f"jeton valide (compte de type {acc.get('type', '?')})"
            r.line(*_online("Connexion Replicate", repl))
    else:
        r.line(INFO, "Images IA", "non activées (IMAGE_PROVIDER=local → fonds dégradés ou vos propres images)")

    # Musique
    if s.background_music_path:
        exists = Path(s.background_music_path).exists()
        r.line(OK if exists else WARN, "Musique de fond", "fichier trouvé" if exists else "fichier introuvable (ignoré)")


def check_youtube(r: Report, s: Settings, online: bool) -> None:
    r.section("4. YouTube (OAuth)")
    secrets = ROOT / s.youtube_client_secrets
    if not secrets.exists():
        r.line(KO if not s.dry_run else WARN, "client_secret.json", f"absent ({s.youtube_client_secrets})")
        r.next_steps.append("Créer les identifiants OAuth YouTube")
        return
    try:
        kind = next(iter(json.loads(secrets.read_text(encoding="utf-8"))))
        r.line(OK if kind == "installed" else WARN, "client_secret.json",
               "type « application de bureau » ✔" if kind == "installed" else f"type « {kind} » : créez plutôt un client « Application de bureau »")
    except (json.JSONDecodeError, StopIteration):
        r.line(KO, "client_secret.json", "illisible (JSON invalide)")
        return
    token = ROOT / s.youtube_token_file
    if not token.exists():
        r.line(WARN, "token.json", "absent → lancer `python3 main.py youtube-login` (ouvre le navigateur une fois)")
        r.next_steps.append("Autoriser la chaîne : python3 main.py youtube-login")
        return
    r.line(OK, "token.json", "présent (autorisation déjà donnée)")
    if online and importlib.util.find_spec("googleapiclient"):
        def yt():
            from pipeline.youtube_client import YouTubeClient
            yt_service, _ = YouTubeClient(s)._services()
            items = yt_service.channels().list(part="snippet,statistics", mine=True).execute().get("items", [])
            if not items:
                return "aucune chaîne sur ce compte Google"
            st = items[0]["statistics"]
            return f"chaîne « {items[0]['snippet']['title']} » : {st.get('subscriberCount', '?')} abonnés, {st.get('videoCount', '?')} vidéos"
        r.line(*_online("Connexion YouTube", yt))


def run(online: bool = False) -> int:
    s = load_settings()
    r = Report()
    print(f"Diagnostic de configuration{' (avec tests en ligne)' if online else ''} — aucune valeur secrète n'est affichée.")
    check_tools(r, s)
    check_packages(r, s)
    check_env(r, s, online)
    check_youtube(r, s, online)
    print("\nRésultat :", "prêt pour la configuration actuelle ✅" if not r.blocking else f"{r.blocking} point(s) bloquant(s) ❌")
    if r.next_steps:
        print("Prochaine étape suggérée :", r.next_steps[0])
    if not online:
        print("Astuce : `python3 main.py doctor --online` teste aussi chaque clé (appels gratuits).")
    return 1 if r.blocking else 0


if __name__ == "__main__":
    sys.exit(run(online="--online" in sys.argv))

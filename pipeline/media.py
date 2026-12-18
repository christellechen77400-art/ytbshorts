"""Médias d'une vidéo : une image par scène (IMAGE_PROVIDER) et voix off (TTS_PROVIDER).

Images
- local     : gratuit, hors ligne. Utilise vos propres images si elles existent
              (output/videos/<id_post>/images/scene_1.jpg …), sinon un fond dégradé généré par FFmpeg.
- replicate : génération IA (modèle REPLICATE_MODEL, par défaut FLUX schnell), format 9:16.

Voix
- none       : pas de voix ; durée et sous-titres estimés à 2,7 mots/s.
- elevenlabs : voix off + horodatage de chaque caractère → sous-titres calés mot à mot.

Chaque appel payant est estimé puis vérifié par le garde-fou budget AVANT d'être lancé.
Les clés ne sont jamais écrites dans les journaux.
"""
from __future__ import annotations

import base64
import json
import random
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from config import Settings
from pipeline import budget

IMG_W, IMG_H = 1440, 2560          # source plus grande que la vidéo pour l'effet Ken Burns
WORDS_PER_SECOND = 2.7
REPLICATE_API = "https://api.replicate.com/v1"
ELEVENLABS_API = "https://api.elevenlabs.io/v1"


class MediaError(RuntimeError):
    pass


def _http_json(url: str, *, headers: dict, body: dict | None = None, method: str = "GET",
               timeout: int = 120) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={**headers, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:  # le corps d'erreur ne contient jamais la clé
        detail = exc.read().decode(errors="replace")[:300]
        raise MediaError(f"{url.split('?')[0]} → HTTP {exc.code} : {detail}") from exc
    except urllib.error.URLError as exc:
        raise MediaError(f"{url.split('?')[0]} injoignable : {exc.reason}") from exc


def _download(url: str, dest: Path, timeout: int = 120) -> Path:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return dest


# ====================================================================== images

def scene_images_dir(s: Settings, post: dict) -> Path:
    d = s.output_dir / "videos" / post["id_post"] / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _existing_image(d: Path, i: int) -> Path | None:
    for ext in ("jpg", "jpeg", "png", "webp"):
        p = d / f"scene_{i + 1}.{ext}"
        if p.exists() and p.stat().st_size > 0:
            return p
    return None


def _procedural_image(post: dict, i: int, dest: Path) -> Path:
    """Dégradé animé figé (2 à 4 couleurs), unique par post et par scène."""
    rng = random.Random(f"{post['id_post']}-{i}")
    palette = ["0x0f172a", "0x1e3a8a", "0x6d28d9", "0xbe185d", "0x0e7490", "0x15803d",
               "0xc2410c", "0x1f2937", "0x7c3aed", "0x0369a1"]
    colors = rng.sample(palette, 3)
    src = (f"gradients=s={IMG_W}x{IMG_H}:c0={colors[0]}:c1={colors[1]}:c2={colors[2]}:nb_colors=3:"
           f"x0={rng.randint(0, IMG_W)}:y0=0:x1={rng.randint(0, IMG_W)}:y1={IMG_H}:seed={rng.randint(1, 10_000)}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src,
                    "-vf", "noise=alls=6:allf=u", "-frames:v", "1", str(dest)], check=True)
    return dest


def _replicate_image(s: Settings, prompt: str, dest: Path) -> Path:
    headers = {"Authorization": f"Bearer {s.replicate_api_token}", "Prefer": "wait=60"}
    pred = _http_json(f"{REPLICATE_API}/models/{s.replicate_model}/predictions", method="POST", headers=headers,
                      body={"input": {"prompt": prompt, "aspect_ratio": "9:16", "output_format": "jpg",
                                      "num_outputs": 1}}, timeout=90)
    deadline = time.time() + 180
    while pred.get("status") not in {"succeeded", "failed", "canceled"} and time.time() < deadline:
        time.sleep(2)
        pred = _http_json(pred["urls"]["get"], headers={"Authorization": f"Bearer {s.replicate_api_token}"})
    if pred.get("status") != "succeeded":
        raise MediaError(f"Replicate : génération échouée ({pred.get('status')}) {pred.get('error') or ''}")
    out = pred["output"]
    url = out[0] if isinstance(out, list) else out
    return _download(url, dest)


IMAGE_STYLE_SUFFIX = (", vertical 9:16 composition, cinematic lighting, high detail, vibrant colors, "
                      "no text, no letters, no watermark, no logo")


def scene_images(s: Settings, post: dict) -> list[Path]:
    """Une image par scène. Réutilise les images déjà présentes (pas de double facturation)."""
    d = scene_images_dir(s, post)
    prompts = post["scenes_visuelles"]
    missing = [i for i in range(len(prompts)) if not _existing_image(d, i)]
    use_api = s.image_provider == "replicate" and missing
    if use_api:
        if not s.replicate_api_token:
            raise MediaError("IMAGE_PROVIDER=replicate mais REPLICATE_API_TOKEN est vide dans .env.")
        cost = len(missing) * s.image_cost_eur
        budget.check(s, cost, f"images:{post['id_post']}")
    images = []
    for i, prompt in enumerate(prompts):
        existing = _existing_image(d, i)
        if existing:
            images.append(existing)
        elif use_api:
            images.append(_replicate_image(s, prompt + IMAGE_STYLE_SUFFIX, d / f"scene_{i + 1}.jpg"))
        else:
            images.append(_procedural_image(post, i, d / f"scene_{i + 1}.png"))
    if use_api:
        budget.record(s, len(missing) * s.image_cost_eur, f"images:{post['id_post']}",
                      provider="replicate", model=s.replicate_model, nb=len(missing))
    return images


# ====================================================================== voix

@dataclass
class Voice:
    audio_path: Path | None
    duration: float
    words: list[dict]           # [{"mot", "debut", "fin"}] en secondes
    source: str


def estimate_words(text: str, start: float = 0.15) -> list[dict]:
    words, t = [], start
    for w in text.split():
        d = max(0.18, len(w) / 13.0 + 0.12)  # mots longs = un peu plus longs à dire
        words.append({"mot": w, "debut": round(t, 3), "fin": round(t + d, 3)})
        t += d
    scale = (len(text.split()) / WORDS_PER_SECOND) / max(t - start, 0.01)
    for w in words:                           # recale sur 2,7 mots/s en moyenne
        w["debut"] = round(start + (w["debut"] - start) * scale, 3)
        w["fin"] = round(start + (w["fin"] - start) * scale, 3)
    return words


def words_from_alignment(alignment: dict) -> list[dict]:
    """Convertit l'alignement caractère par caractère d'ElevenLabs en horodatage par mot."""
    chars = alignment["characters"]
    starts = alignment["character_start_times_seconds"]
    ends = alignment["character_end_times_seconds"]
    words, cur, w_start, w_end = [], "", None, None
    for c, st, en in zip(chars, starts, ends):
        if c.isspace():
            if cur:
                words.append({"mot": cur, "debut": round(w_start, 3), "fin": round(w_end, 3)})
            cur, w_start = "", None
            continue
        if w_start is None:
            w_start = st
        cur += c
        w_end = en
    if cur:
        words.append({"mot": cur, "debut": round(w_start, 3), "fin": round(w_end, 3)})
    return words


def elevenlabs_cost_eur(s: Settings, text: str) -> float:
    return len(text) / 1000 * s.elevenlabs_cost_per_1k_chars_eur


def _elevenlabs(s: Settings, post: dict, dest_dir: Path) -> Voice:
    if not (s.elevenlabs_api_key and s.elevenlabs_voice_id):
        raise MediaError("TTS_PROVIDER=elevenlabs mais ELEVENLABS_API_KEY ou ELEVENLABS_VOICE_ID est vide dans .env.")
    audio = dest_dir / "voice.mp3"
    timing = dest_dir / "voice_timing.json"
    if audio.exists() and timing.exists():           # déjà synthétisée : pas de double facturation
        words = json.loads(timing.read_text(encoding="utf-8"))
        return Voice(audio, words[-1]["fin"] + 0.35, words, "elevenlabs (cache)")
    cost = elevenlabs_cost_eur(s, post["voix_off"])
    budget.check(s, cost, f"voix:{post['id_post']}")
    body = {"text": post["voix_off"], "model_id": s.elevenlabs_model_id,
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.25,
                               "speed": s.elevenlabs_speed}}
    if "multilingual_v2" not in s.elevenlabs_model_id:  # paramètre refusé par les modèles multilingual_v2
        body["language_code"] = s.default_language
    res = _http_json(
        f"{ELEVENLABS_API}/text-to-speech/{s.elevenlabs_voice_id}/with-timestamps?output_format=mp3_44100_128",
        method="POST", headers={"xi-api-key": s.elevenlabs_api_key}, timeout=180, body=body,
    )
    audio.write_bytes(base64.b64decode(res["audio_base64"]))
    words = words_from_alignment(res.get("alignment") or res["normalized_alignment"])
    timing.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    budget.record(s, cost, f"voix:{post['id_post']}", provider="elevenlabs", caracteres=len(post["voix_off"]))
    return Voice(audio, words[-1]["fin"] + 0.35, words, "elevenlabs")


def voice_over(s: Settings, post: dict, dest_dir: Path) -> Voice:
    if s.tts_provider == "elevenlabs":
        return _elevenlabs(s, post, dest_dir)
    words = estimate_words(post["voix_off"])
    return Voice(None, words[-1]["fin"] + 0.35, words, "aucune (TTS_PROVIDER=none)")

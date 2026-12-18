"""Module 2b — Connecteur vidéo modulaire : Short 1080x1920 prêt à publier.

Rendu (VIDEO_PROVIDER) :
- mock    : plan de montage + sous-titres seulement, aucune vidéo (tests, simulation). Défaut.
- ffmpeg  : rendu local complet :
            * une image par scène (IMAGE_PROVIDER : local gratuit, ou replicate = IA),
            * effet Ken Burns (zoom avant / arrière, panoramiques), coupes calées sur les mots,
            * hook écran 0-2 s, sous-titres dynamiques (mot prononcé surligné en jaune),
            * voix ElevenLabs (TTS_PROVIDER=elevenlabs) ou piste muette, musique optionnelle,
            * son normalisé à -14 LUFS (niveau de référence YouTube).
- kling | everygen | skydive : un clip IA par scène via VIDEO_API_URL, puis même assemblage FFmpeg.
            Le contrat exact de chaque API est à adapter dans `ApiVideoProvider._request_clip`.

Les appels payants (images, voix, clips) ne dépendent pas de DRY_RUN (qui ne bloque que YouTube) :
ils n'ont lieu que si la clé correspondante est présente ET si le plafond MAX_MONTHLY_COST_EUR le permet.
Les médias déjà produits sont réutilisés : relancer un rendu ne refacture rien.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from pathlib import Path

from config import Settings
from pipeline import budget, media
from pipeline.state import write_json

WIDTH, HEIGHT, FPS = 1080, 1920, 30
YELLOW = "&H0000E5FF"   # format ASS &HAABBGGRR
MOVES = ["zoom_avant", "panoramique_droite", "zoom_arriere", "panoramique_haut"]


# ====================================================================== timeline

def _cut_points(duration: float, seconds_per_cut: float, words: list[dict]) -> list[float]:
    """Frontières de plans toutes les ~N s, aimantées sur le début du mot le plus proche."""
    starts = [w["debut"] for w in words]
    points, t = [0.0], seconds_per_cut
    while t < duration - seconds_per_cut * 0.5:
        snapped = min(starts, key=lambda x: abs(x - t)) if starts else t
        if snapped - points[-1] >= seconds_per_cut * 0.5:
            points.append(round(snapped, 3))
        t = max(t + seconds_per_cut, points[-1] + seconds_per_cut * 0.5)
    return points + [round(duration, 3)]


def build_timeline(post: dict, seconds_per_cut: float, voice: media.Voice) -> dict:
    words = voice.words
    duration = round(voice.duration, 3)
    pts = _cut_points(duration, seconds_per_cut, words)
    n_scenes = len(post["scenes_visuelles"])
    cuts = [{
        "debut": pts[i], "fin": pts[i + 1],
        "scene": i % n_scenes,
        "prompt": post["scenes_visuelles"][i % n_scenes],
        "mouvement": "punch" if i == 0 else MOVES[i % len(MOVES)],
    } for i in range(len(pts) - 1)]
    groups = [words[i:i + 3] for i in range(0, len(words), 3)]
    subs = [{"debut": g[0]["debut"], "fin": g[-1]["fin"], "texte": " ".join(w["mot"] for w in g), "mots": g}
            for g in groups]
    return {"duree_s": duration, "secondes_par_plan": round(duration / max(len(cuts), 1), 2), "plans": cuts,
            "hook": {"debut": 0, "fin": 2.0, "texte": post["texte_ecran_hook"]}, "sous_titres": subs,
            "voix": voice.source}


def _srt_ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ass_ts(sec: float) -> str:
    cs = int(round(sec * 100))
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6_000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


def wrap(text: str, width: int = 16) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + ([cur] if cur else [])


def write_srt(timeline: dict, path: Path) -> None:
    lines = []
    for i, sub in enumerate(timeline["sous_titres"], 1):
        lines += [str(i), f"{_srt_ts(sub['debut'])} --> {_srt_ts(sub['fin'])}", sub["texte"].upper(), ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_ass(timeline: dict, path: Path, font: str) -> None:
    """Sous-titres « karaoké » : groupe de 3 mots, le mot prononcé est jaune et légèrement grossi."""
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font},88,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,7,3,2,70,70,560,1
Style: Hook,{font},108,{YELLOW},{YELLOW},&H00000000,&H90000000,-1,0,0,0,100,100,0,0,1,8,4,8,60,60,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    hook = "\\N".join(_ass_escape(x) for x in wrap(timeline["hook"]["texte"].upper()))
    ev.append(f"Dialogue: 1,{_ass_ts(0)},{_ass_ts(timeline['hook']['fin'])},Hook,,0,0,0,,"
              f"{{\\fscx70\\fscy70\\t(0,120,\\fscx100\\fscy100)\\fad(0,150)}}{hook}")
    subs = timeline["sous_titres"]
    for gi, g in enumerate(subs):
        words = g["mots"]
        group_end = subs[gi + 1]["debut"] if gi + 1 < len(subs) else timeline["duree_s"]
        if group_end - words[-1]["fin"] > 0.4:      # pas de sous-titre figé pendant un long silence
            group_end = words[-1]["fin"] + 0.4
        for j, w in enumerate(words):
            start = w["debut"]
            end = words[j + 1]["debut"] if j + 1 < len(words) else group_end
            if end <= start:
                continue
            parts = []
            for k, other in enumerate(words):
                txt = _ass_escape(other["mot"].upper())
                parts.append(f"{{\\c{YELLOW}&\\fscx112\\fscy112}}{txt}{{\\r}}" if k == j else txt)
            pop = "{\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)}" if j == 0 else ""
            ev.append(f"Dialogue: 0,{_ass_ts(start)},{_ass_ts(end)},Sub,,0,0,0,,{pop}{' '.join(parts)}")
    path.write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


# ====================================================================== fournisseurs

class VideoProvider:
    name = "base"

    def __init__(self, s: Settings):
        self.s = s

    def out_dir(self, post: dict) -> Path:
        d = self.s.output_dir / "videos" / post["id_post"]
        d.mkdir(parents=True, exist_ok=True)
        return d

    def produce(self, post: dict, state: dict) -> dict:
        raise NotImplementedError


class MockProvider(VideoProvider):
    name = "mock"

    def produce(self, post: dict, state: dict) -> dict:
        d = self.out_dir(post)
        voice = media.Voice(None, 0, media.estimate_words(post["voix_off"]), "estimation")
        voice.duration = voice.words[-1]["fin"] + 0.35
        tl = build_timeline(post, state["regles"]["secondes_par_plan"], voice)
        write_json(d / "render_plan.json", {"post": post["id_post"], "format": f"{WIDTH}x{HEIGHT}", **tl})
        write_srt(tl, d / "subtitles.srt")
        write_ass(tl, d / "subtitles.ass", self.s.subtitle_font)
        return {"video_path": None, "render_plan": str(d / "render_plan.json"), "duree_s": tl["duree_s"],
                "nb_plans": len(tl["plans"]), "provider": self.name}


class FFmpegProvider(VideoProvider):
    """Rendu local. Sert aussi d'assembleur final pour les fournisseurs API vidéo."""
    name = "ffmpeg"

    @staticmethod
    def _ken_burns(move: str, frames: int) -> str:
        n = max(frames - 1, 1)
        center_x, center_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
        z, x, y = {
            "punch": (f"1.18-0.18*on/{n}", center_x, center_y),          # recul rapide = choc à 0 s
            "zoom_avant": (f"1+0.12*on/{n}", center_x, center_y),
            "zoom_arriere": (f"1.12-0.12*on/{n}", center_x, center_y),
            "panoramique_droite": ("1.15", f"(iw-iw/zoom)*on/{n}", center_y),
            "panoramique_haut": ("1.15", center_x, f"(ih-ih/zoom)*(1-on/{n})"),
        }[move]
        return (f"scale={WIDTH * 2}:{HEIGHT * 2}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={WIDTH * 2}:{HEIGHT * 2},"
                f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},"
                "eq=contrast=1.05:saturation=1.12,format=yuv420p")

    def _segment(self, cut: dict, source: Path, is_clip: bool, dest: Path) -> Path:
        frames = max(1, round((cut["fin"] - cut["debut"]) * FPS))
        if is_clip:
            vf = (f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,crop={WIDTH}:{HEIGHT},"
                  f"fps={FPS},format=yuv420p")
            src = ["-stream_loop", "-1", "-i", str(source)]
        else:
            vf = self._ken_burns(cut["mouvement"], frames)
            src = ["-i", str(source)]
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *src, "-vf", vf, "-frames:v", str(frames),
                        "-r", str(FPS), "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                        str(dest)], check=True)
        return dest

    def assemble(self, post: dict, state: dict, clips: list[Path] | None = None) -> dict:
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg introuvable : installez-le ou utilisez VIDEO_PROVIDER=mock.")
        d = self.out_dir(post)
        voice = media.voice_over(self.s, post, d)
        images = None if clips else media.scene_images(self.s, post)
        tl = build_timeline(post, state["regles"]["secondes_par_plan"], voice)
        write_json(d / "render_plan.json", {"post": post["id_post"], "format": f"{WIDTH}x{HEIGHT}", **tl})
        write_srt(tl, d / "subtitles.srt")
        write_ass(tl, d / "subtitles.ass", self.s.subtitle_font)

        # 1) Un segment vidéo par plan.
        seg_paths = []
        for i, cut in enumerate(tl["plans"]):
            sources = clips or images
            seg_paths.append(self._segment(cut, sources[cut["scene"] % len(sources)], bool(clips),
                                           d / f"seg_{i:02d}.mp4"))
        (d / "segments.txt").write_text("".join(f"file '{p.name}'\n" for p in seg_paths), encoding="utf-8")

        # 2) Concaténation + sous-titres ASS (hook inclus) + audio normalisé.
        dur = f"{tl['duree_s']:.3f}"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "segments.txt"]
        if voice.audio_path:
            cmd += ["-i", voice.audio_path.name]
            voice_chain = "[1:a]apad,atrim=0:" + dur + "[vo]"
        else:
            cmd += ["-f", "lavfi", "-t", dur, "-i", "anullsrc=r=44100:cl=stereo"]
            voice_chain = "[1:a]anull[vo]"
        music = Path(self.s.background_music_path) if self.s.background_music_path else None
        if music and music.exists():
            cmd += ["-stream_loop", "-1", "-i", str(music.resolve())]
            audio = f"{voice_chain};[2:a]volume=0.12,atrim=0:{dur}[m];[vo][m]amix=inputs=2:duration=first:normalize=0[mix];" \
                    "[mix]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        else:
            audio = f"{voice_chain};[vo]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        cmd += ["-filter_complex", f"[0:v]ass=subtitles.ass[v];{audio}", "-map", "[v]", "-map", "[a]",
                "-t", dur, "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart",
                "final.mp4"]
        subprocess.run(cmd, check=True, cwd=d)
        for p in seg_paths:
            p.unlink(missing_ok=True)
        (d / "segments.txt").unlink(missing_ok=True)
        return {"video_path": str(d / "final.mp4"), "render_plan": str(d / "render_plan.json"),
                "duree_s": tl["duree_s"], "nb_plans": len(tl["plans"]), "provider": self.name,
                "voix": voice.source, "images": "clips API" if clips else self.s.image_provider}

    def produce(self, post: dict, state: dict) -> dict:
        return self.assemble(post, state)


class ApiVideoProvider(FFmpegProvider):
    """Squelette générique Kling / EveryGen / Skydive : 1 clip par scène, puis assemblage FFmpeg."""

    def __init__(self, s: Settings, name: str):
        super().__init__(s)
        self.name = name

    def _request_clip(self, prompt: str, dest: Path) -> Path:
        if not (self.s.video_api_url and self.s.video_api_key):
            raise RuntimeError(f"{self.name} : VIDEO_API_URL et VIDEO_API_KEY requis dans .env.")
        # À ADAPTER au contrat du fournisseur (création de tâche + attente + téléchargement).
        req = urllib.request.Request(
            self.s.video_api_url,
            data=json.dumps({"prompt": prompt, "aspect_ratio": "9:16", "duration": 5}).encode(),
            headers={"Authorization": f"Bearer {self.s.video_api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=600) as resp:
            payload = json.loads(resp.read())
        with urllib.request.urlopen(payload["video_url"], timeout=600) as resp:
            dest.write_bytes(resp.read())
        return dest

    def produce(self, post: dict, state: dict) -> dict:
        d = self.out_dir(post)
        clips = []
        for i, p in enumerate(post["scenes_visuelles"]):
            dest = d / f"clip_{i}.mp4"
            clips.append(dest if dest.exists() else self._request_clip(p, dest))
        return self.assemble(post, state, clips)


def get_provider(s: Settings) -> VideoProvider:
    if s.video_provider == "mock":
        return MockProvider(s)
    if s.video_provider == "ffmpeg":
        return FFmpegProvider(s)
    if s.video_provider in {"kling", "everygen", "skydive"}:
        return ApiVideoProvider(s, s.video_provider)
    raise SystemExit(f"VIDEO_PROVIDER inconnu : {s.video_provider}")


def produce_batch(s: Settings, state: dict, posts: list[dict]) -> list[dict]:
    provider = get_provider(s)
    api_video = isinstance(provider, ApiVideoProvider)
    for post in posts:
        if api_video:
            budget.check(s, s.cost_per_video_eur, f"video:{post['id_post']}")
        result = provider.produce(post, state)
        if api_video:
            budget.record(s, s.cost_per_video_eur, f"video:{post['id_post']}", provider=provider.name)
        post.update({"production": result, "statut": "produit"})
    return posts

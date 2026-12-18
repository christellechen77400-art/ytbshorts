"""Module 2b — Connecteur vidéo modulaire (1080x1920, voix off, musique, sous-titres dynamiques).

Fournisseurs (VIDEO_PROVIDER) :
- mock    : écrit le plan de montage (timeline des plans, sous-titres SRT) sans rendre de vidéo. Défaut.
- ffmpeg  : rendu local réel ; fonds animés par scène + hook + sous-titres incrustés + voix (ElevenLabs
            si TTS_PROVIDER=elevenlabs, sinon piste silencieuse) + musique optionnelle mixée à -20 dB.
- kling | everygen | skydive : génère les clips via une API vidéo (VIDEO_API_URL / VIDEO_API_KEY),
            puis assemble avec FFmpeg. Le format exact de la requête dépend du fournisseur : à adapter
            dans `ApiVideoProvider._request_clip` une fois le compte ouvert.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import urllib.request
from pathlib import Path

from config import Settings
from pipeline import budget
from pipeline.state import write_json

WIDTH, HEIGHT, FPS = 1080, 1920, 30
WORDS_PER_SECOND = 2.7  # débit voix off français dynamique
PALETTE = ["0x0f172a", "0x1e1b4b", "0x082f49", "0x14532d", "0x4a044e", "0x431407"]


def _fmt_ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_timeline(post: dict, seconds_per_cut: float, duration: float | None = None) -> dict:
    """Plan de montage : durée, découpage en plans (cuts) et sous-titres de 3 mots."""
    words = post["voix_off"].split()
    duration = duration or round(len(words) / WORDS_PER_SECOND, 2)
    n_cuts = max(len(post["scenes_visuelles"]), round(duration / seconds_per_cut))
    cut_len = duration / n_cuts
    cuts = [{
        "debut": round(i * cut_len, 2), "fin": round((i + 1) * cut_len, 2),
        "scene": i % len(post["scenes_visuelles"]),
        "prompt": post["scenes_visuelles"][i % len(post["scenes_visuelles"])],
        "mouvement": ["zoom_avant", "panoramique", "zoom_arriere"][i % 3],
    } for i in range(n_cuts)]
    chunks = [" ".join(words[i:i + 3]) for i in range(0, len(words), 3)]
    per_word = duration / max(len(words), 1)
    subs, t = [], 0.0
    for c in chunks:
        d = len(c.split()) * per_word
        subs.append({"debut": round(t, 2), "fin": round(t + d, 2), "texte": c})
        t += d
    return {"duree_s": duration, "secondes_par_plan": round(cut_len, 2), "plans": cuts,
            "hook": {"debut": 0, "fin": 2.0, "texte": post["texte_ecran_hook"]}, "sous_titres": subs}


def write_srt(timeline: dict, path: Path) -> None:
    lines = []
    for i, sub in enumerate(timeline["sous_titres"], 1):
        lines += [str(i), f"{_fmt_ts(sub['debut'])} --> {_fmt_ts(sub['fin'])}", sub["texte"].upper(), ""]
    path.write_text("\n".join(lines), encoding="utf-8")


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
        tl = build_timeline(post, state["regles"]["secondes_par_plan"])
        write_json(d / "render_plan.json", {"post": post["id_post"], "format": f"{WIDTH}x{HEIGHT}", **tl})
        write_srt(tl, d / "subtitles.srt")
        return {"video_path": None, "render_plan": str(d / "render_plan.json"), "duree_s": tl["duree_s"],
                "nb_plans": len(tl["plans"]), "provider": self.name}


class FFmpegProvider(VideoProvider):
    """Rendu local. Sert aussi d'assembleur final pour les fournisseurs API."""
    name = "ffmpeg"

    def _tts(self, post: dict, d: Path) -> Path | None:
        if self.s.tts_provider != "elevenlabs" or not self.s.elevenlabs_api_key:
            return None
        if self.s.dry_run:
            print(f"[tts] DRY_RUN : synthèse ElevenLabs ignorée pour {post['id_post']}.")
            return None
        req = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.s.elevenlabs_voice_id}",
            data=json.dumps({"text": post["voix_off"], "model_id": "eleven_multilingual_v2"}).encode(),
            headers={"xi-api-key": self.s.elevenlabs_api_key, "Content-Type": "application/json",
                     "Accept": "audio/mpeg"},
            method="POST",
        )
        path = d / "voice.mp3"
        with urllib.request.urlopen(req, timeout=120) as resp:
            path.write_bytes(resp.read())
        return path

    @staticmethod
    def _probe_duration(path: Path) -> float:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
        return float(out.stdout.strip())

    def _escape(self, text: str) -> str:
        return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "’").replace("%", "\\%").replace(",", "\\,")

    @staticmethod
    def _wrap(text: str, width: int = 16) -> list[str]:
        lines, cur = [], ""
        for w in text.split():
            if cur and len(cur) + 1 + len(w) > width:
                lines.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        return lines + ([cur] if cur else [])

    def assemble(self, post: dict, state: dict, clips: list[Path] | None = None) -> dict:
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg introuvable : installez-le ou utilisez VIDEO_PROVIDER=mock.")
        d = self.out_dir(post)
        voice = self._tts(post, d)
        duration = self._probe_duration(voice) if voice else None
        tl = build_timeline(post, state["regles"]["secondes_par_plan"], duration)
        write_json(d / "render_plan.json", {"post": post["id_post"], "format": f"{WIDTH}x{HEIGHT}", **tl})
        srt = d / "subtitles.srt"
        write_srt(tl, srt)

        # 1) Un segment par plan : clip fourni par l'API, sinon fond coloré animé (zoom lent).
        seg_list = d / "segments.txt"
        seg_paths = []
        for i, cut in enumerate(tl["plans"]):
            seg = d / f"seg_{i:02d}.mp4"
            length = cut["fin"] - cut["debut"]
            if clips:
                src = ["-stream_loop", "-1", "-i", str(clips[cut["scene"] % len(clips)])]
            else:
                color = PALETTE[cut["scene"] % len(PALETTE)]
                src = ["-f", "lavfi", "-i", f"color=c={color}:s={WIDTH}x{HEIGHT}:r={FPS}"]
            vf = (f"scale={WIDTH * 1.15:.0f}:{HEIGHT * 1.15:.0f},"
                  f"crop={WIDTH}:{HEIGHT}:(iw-{WIDTH})/2+{(i % 3 - 1) * 20}*t:(ih-{HEIGHT})/2,"
                  f"format=yuv420p")
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *src, "-t", f"{length:.2f}",
                            "-vf", vf, "-r", str(FPS), "-an", "-c:v", "libx264", "-preset", "ultrafast",
                            str(seg)], check=True)
            seg_paths.append(seg)
        seg_list.write_text("".join(f"file '{p.name}'\n" for p in seg_paths), encoding="utf-8")

        # 2) Concaténation + hook (0-2 s) + sous-titres dynamiques + audio.
        font = "DejaVu Sans"
        # Les tailles ASS sont exprimées dans une hauteur de référence de 288 px (mise à l'échelle par libass).
        style = (f"FontName={font},FontSize=13,Bold=1,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                 "BorderStyle=1,Outline=2,Shadow=1,Alignment=2,MarginV=55")
        hook_lines = self._wrap(post["texte_ecran_hook"].upper())
        draw = [f"drawtext=font='{font}':text='{self._escape(line)}':fontcolor=yellow:fontsize=96:borderw=7:"
                f"x=(w-text_w)/2:y=h*0.20+{i * 120}:enable='between(t,0,2)'" for i, line in enumerate(hook_lines)]
        vf = ",".join(draw + [f"subtitles={srt.name}:force_style='{style}'"])
        audio_in = ["-i", str(voice)] if voice else ["-f", "lavfi", "-t", f"{tl['duree_s']:.2f}",
                                                     "-i", "anullsrc=r=44100:cl=stereo"]
        music = Path(self.s.background_music_path) if self.s.background_music_path else None
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", seg_list.name,
               *audio_in]
        if music and music.exists():
            cmd += ["-stream_loop", "-1", "-i", str(music.resolve()), "-filter_complex",
                    f"[0:v]{vf}[v];[2:a]volume=0.1[m];[1:a][m]amix=inputs=2:duration=first[a]",
                    "-map", "[v]", "-map", "[a]"]
        else:
            cmd += ["-vf", vf, "-map", "0:v", "-map", "1:a"]
        cmd += ["-t", f"{tl['duree_s']:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "final.mp4"]
        subprocess.run(cmd, check=True, cwd=d)
        for p in seg_paths:
            p.unlink(missing_ok=True)
        return {"video_path": str(d / "final.mp4"), "render_plan": str(d / "render_plan.json"),
                "duree_s": tl["duree_s"], "nb_plans": len(tl["plans"]), "provider": self.name,
                "voix": "elevenlabs" if voice else "silencieuse (TTS non configuré)"}

    def produce(self, post: dict, state: dict) -> dict:
        return self.assemble(post, state)


class ApiVideoProvider(FFmpegProvider):
    """Squelette générique pour Kling / EveryGen / Skydive : 1 clip par scène, puis assemblage FFmpeg."""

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
        if self.s.dry_run:
            print(f"[{self.name}] DRY_RUN : aucun appel API vidéo, plan de montage seulement.")
            return MockProvider(self.s).produce(post, state)
        d = self.out_dir(post)
        clips = [self._request_clip(p, d / f"clip_{i}.mp4") for i, p in enumerate(post["scenes_visuelles"])]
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
    simulated = provider.name == "mock" or s.dry_run
    for post in posts:
        budget.check(s, s.cost_per_video_eur, f"video:{post['id_post']}")
        result = provider.produce(post, state)
        budget.record(s, 0.0 if simulated else s.cost_per_video_eur, f"video:{post['id_post']}",
                      simulated=simulated, provider=provider.name)
        post.update({"production": result, "statut": "produit"})
    return posts

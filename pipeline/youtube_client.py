"""Module 2c / 3a — Programmation, upload (YouTube Data API v3) et métriques (YouTube Analytics API).

DRY_RUN=true : aucune requête YouTube. Les posts sont « programmés » localement et les métriques
sont produites par un simulateur déterministe (graine SIM_SEED) pour tester toute la boucle.

Métriques : l'API Analytics fournit views, engagedViews, averageViewDuration, averageViewPercentage,
subscribersGained, shares, comments, likes. Le « % regardé vs swipé » de YouTube Studio n'est pas
exposé tel quel par l'API : on l'approche par engagedViews / views (vues engagées ÷ vues).
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from config import Settings

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
WEEKDAYS_BY_RHYTHM = {3: [0, 2, 4], 4: [0, 1, 3, 4], 5: [0, 1, 2, 3, 4], 6: [0, 1, 2, 3, 4, 5], 7: list(range(7))}


# ------------------------------------------------------------------ programmation

def schedule(s: Settings, posts: list[dict], after: datetime | None = None) -> list[dict]:
    """Attribue un créneau à chaque post : POSTS_PER_WEEK jours/semaine, alternance des PUBLISH_SLOTS."""
    tz = ZoneInfo(s.timezone)
    days = WEEKDAYS_BY_RHYTHM.get(s.posts_per_week, WEEKDAYS_BY_RHYTHM[5])
    cursor = (after or datetime.now(tz)).astimezone(tz)
    day = cursor.date() + timedelta(days=1)
    slot_i = 0
    for post in posts:
        while day.weekday() not in days:
            day += timedelta(days=1)
        hh, mm = map(int, s.publish_slots[slot_i % len(s.publish_slots)].split(":"))
        post["publication_prevue"] = datetime.combine(day, time(hh, mm), tz).isoformat()
        slot_i += 1
        day += timedelta(days=1)
    return posts


# ------------------------------------------------------------------ client réel

class YouTubeClient:
    def __init__(self, s: Settings):
        self.s = s
        self._yt = None
        self._yta = None

    def _credentials(self):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        token = Path(self.s.youtube_token_file)
        creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(self.s.youtube_client_secrets, SCOPES)
                creds = flow.run_local_server(port=0)
            token.parent.mkdir(parents=True, exist_ok=True)
            token.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def _services(self):
        if self._yt is None:
            from googleapiclient.discovery import build
            creds = self._credentials()
            self._yt = build("youtube", "v3", credentials=creds)
            self._yta = build("youtubeAnalytics", "v2", credentials=creds)
        return self._yt, self._yta

    def upload(self, post: dict) -> str:
        """Upload privé + publishAt (programmation native YouTube), puis commentaire épinglable."""
        from googleapiclient.http import MediaFileUpload

        yt, _ = self._services()
        video_path = post.get("production", {}).get("video_path")
        if not video_path:
            raise RuntimeError(f"{post['id_post']} : aucune vidéo rendue (VIDEO_PROVIDER=mock ?).")
        publish_at = datetime.fromisoformat(post["publication_prevue"]).astimezone(ZoneInfo("UTC"))
        body = {
            "snippet": {
                "title": post["titre_seo"][:100],
                "description": post["description_hashtags"],
                "categoryId": self.s.youtube_category_id,
                "defaultLanguage": self.s.default_language,
                "defaultAudioLanguage": self.s.default_language,
            },
            "status": {
                "privacyStatus": "private",
                "publishAt": publish_at.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "selfDeclaredMadeForKids": False,
                "containsSyntheticMedia": True,  # divulgation contenu généré/modifié par IA
            },
        }
        req = yt.videos().insert(part="snippet,status", body=body,
                                 media_body=MediaFileUpload(video_path, chunksize=-1, resumable=True))
        response = None
        while response is None:
            _, response = req.next_chunk()
        video_id = response["id"]
        # Le commentaire est publié par la chaîne ; l'épinglage reste manuel (non exposé par l'API).
        yt.commentThreads().insert(part="snippet", body={"snippet": {
            "videoId": video_id,
            "topLevelComment": {"snippet": {"textOriginal": post["cta_commentaire_epingle"]}},
        }}).execute()
        return video_id

    def fetch_metrics(self, video_ids: list[str], start: date, end: date) -> dict[str, dict]:
        _, yta = self._services()
        res = yta.reports().query(
            ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
            metrics="views,engagedViews,averageViewDuration,averageViewPercentage,subscribersGained,shares,comments,likes",
            dimensions="video", filters="video==" + ",".join(video_ids), maxResults=200,
        ).execute()
        cols = [h["name"] for h in res.get("columnHeaders", [])]
        out = {}
        for row in res.get("rows", []):
            r = dict(zip(cols, row))
            views = r.get("views", 0) or 0
            out[r["video"]] = normalize_metrics(
                views=views, engaged=r.get("engagedViews", views), avg_dur=r.get("averageViewDuration", 0),
                avg_pct=r.get("averageViewPercentage", 0), subs=r.get("subscribersGained", 0),
                shares=r.get("shares", 0), comments=r.get("comments", 0), likes=r.get("likes", 0),
            )
        return out


def normalize_metrics(*, views, engaged, avg_dur, avg_pct, subs, shares, comments, likes) -> dict:
    return {
        "vues": int(views),
        "taux_regarde_vs_swipe": round(100 * engaged / views, 1) if views else 0.0,
        "duree_moyenne_vue_s": round(float(avg_dur), 1),
        "pct_retention": round(float(avg_pct), 1),
        "abonnes_gagnes": int(subs),
        "partages": int(shares),
        "commentaires": int(comments),
        "likes": int(likes),
    }


# ------------------------------------------------------------------ simulateur (DRY_RUN)

# « Qualité cachée » par clé de sous-format : sert uniquement à rendre la simulation réaliste et
# différenciée (A fort, B moyen, C faible, nouvelles variantes D/E… tirées au hasard).
SIM_PROFILES = {"A": (1.25, 74, 72), "B": (0.95, 66, 66), "C": (0.70, 57, 61)}


def simulate_metrics(s: Settings, posts: list[dict], state: dict) -> dict[str, dict]:
    out = {}
    hook_boost = 4.0 * state.get("ajustements", {}).get("hooks_reecrits", 0)
    pace_boost = 3.0 * state.get("ajustements", {}).get("rythme_accelere", 0)
    for post in posts:
        rng = random.Random(f"{s.sim_seed}-{post['id_post']}")
        key = post["sous_format"]
        reach, swipe, ret = SIM_PROFILES.get(key) or (rng.uniform(0.9, 1.35), rng.uniform(62, 76), rng.uniform(66, 75))
        stayed = min(92.0, rng.gauss(swipe + hook_boost, 3.5))
        retention = min(120.0, rng.gauss(ret + pace_boost, 4.0))
        views = int(max(150, rng.lognormvariate(7.4, 0.6) * reach * (stayed / 65) ** 2))
        duration = post.get("production", {}).get("duree_s") or 38.0
        out[post["id_post"]] = normalize_metrics(
            views=views, engaged=views * stayed / 100, avg_dur=duration * retention / 100, avg_pct=retention,
            subs=int(views * rng.uniform(0.002, 0.006) * reach), shares=int(views * rng.uniform(0.002, 0.008)),
            comments=int(views * rng.uniform(0.001, 0.004) * (1.3 if "Commente" in post["cta_commentaire_epingle"] else 1)),
            likes=int(views * rng.uniform(0.02, 0.05)),
        )
    return out


# ------------------------------------------------------------------ façade

def publish_posts(s: Settings, posts: list[dict]) -> list[dict]:
    if s.dry_run:
        for p in posts:
            p.update({"statut": "programme_simule", "video_id": f"dryrun-{p['id_post']}"})
        return posts
    client = YouTubeClient(s)
    for p in posts:
        p.update({"video_id": client.upload(p), "statut": "programme"})
    return posts


def collect_metrics(s: Settings, posts: list[dict], state: dict) -> dict[str, dict]:
    if s.dry_run:
        return simulate_metrics(s, posts, state)
    by_video = YouTubeClient(s).fetch_metrics(
        [p["video_id"] for p in posts],
        start=min(datetime.fromisoformat(p["publication_prevue"]).date() for p in posts),
        end=date.today(),
    )
    return {p["id_post"]: by_video[p["video_id"]] for p in posts if p["video_id"] in by_video}

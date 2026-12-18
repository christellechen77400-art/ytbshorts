"""Configuration centrale : lit `.env` (sans dépendance externe) puis l'environnement."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _load_dotenv(path: Path) -> None:
    """Charge un fichier .env simple (CLE=valeur). L'environnement réel reste prioritaire."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "oui", "on"}


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    # --- Garde-fous ---
    dry_run: bool = True
    max_monthly_cost_eur: float = 20.0
    usd_to_eur: float = 0.92

    # --- LLM ---
    llm_provider: str = "anthropic"          # anthropic | mock
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "medium"
    llm_price_in_usd_per_mtok: float = 4.0    # Claude Opus 5.5
    llm_price_out_usd_per_mtok: float = 20.0
    anthropic_api_key: str = ""

    # --- Production ---
    batch_size: int = 8
    video_provider: str = "mock"              # mock | ffmpeg | kling | everygen | skydive
    image_provider: str = "local"             # local | replicate
    replicate_api_token: str = ""
    replicate_model: str = "black-forest-labs/flux-schnell"
    image_cost_eur: float = 0.003             # coût estimé par image générée
    tts_provider: str = "none"                # none | elevenlabs
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    elevenlabs_model_id: str = "eleven_multilingual_v2"
    elevenlabs_speed: float = 1.05
    elevenlabs_cost_per_1k_chars_eur: float = 0.20
    subtitle_font: str = "Arial"
    video_api_key: str = ""
    video_api_url: str = ""
    background_music_path: str = ""
    cost_per_video_eur: float = 0.0           # coût estimé par vidéo (API vidéo + voix)

    # --- Publication ---
    posts_per_week: int = 5
    publish_slots: list[str] = field(default_factory=lambda: ["12:30", "18:30"])
    timezone: str = "Europe/Paris"
    youtube_client_secrets: str = "secrets/client_secret.json"
    youtube_token_file: str = "secrets/token.json"
    youtube_category_id: str = "28"           # 28 = Science & Technologie
    default_language: str = "fr"

    # --- Boucle d'audit ---
    audit_every_n_posts: int = 8
    metrics_settle_hours: int = 48
    sim_seed: int = 42

    # --- Chemins ---
    root: Path = ROOT

    @property
    def state_path(self) -> Path:
        return self.root / "strategy_state.json"

    @property
    def history_dir(self) -> Path:
        return self.root / "state" / "history"

    @property
    def ledger_path(self) -> Path:
        return self.root / "state" / "cost_ledger.json"

    @property
    def posts_db_path(self) -> Path:
        return self.root / "state" / "posts.json"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def evolution_log(self) -> Path:
        return self.root / "evolution_log.md"

    @property
    def niches_catalog(self) -> Path:
        return self.root / "data" / "niches.json"

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider == "anthropic" and bool(self.anthropic_api_key)


def load_settings(env_file: Path | None = None) -> Settings:
    _load_dotenv(env_file or ROOT / ".env")
    slots = os.environ.get("PUBLISH_SLOTS", "12:30,18:30")
    return Settings(
        dry_run=_bool("DRY_RUN", True),
        max_monthly_cost_eur=_float("MAX_MONTHLY_COST_EUR", 20.0),
        usd_to_eur=_float("USD_TO_EUR", 0.92),
        llm_provider=os.environ.get("LLM_PROVIDER", "anthropic"),
        llm_model=os.environ.get("LLM_MODEL", "claude-opus-5-5"),
        llm_effort=os.environ.get("LLM_EFFORT", "medium"),
        llm_price_in_usd_per_mtok=_float("LLM_PRICE_IN_USD_PER_MTOK", 4.0),
        llm_price_out_usd_per_mtok=_float("LLM_PRICE_OUT_USD_PER_MTOK", 20.0),
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", ""),
        batch_size=_int("BATCH_SIZE", 8),
        video_provider=os.environ.get("VIDEO_PROVIDER", "mock"),
        image_provider=os.environ.get("IMAGE_PROVIDER", "local"),
        replicate_api_token=os.environ.get("REPLICATE_API_TOKEN", ""),
        replicate_model=os.environ.get("REPLICATE_MODEL", "black-forest-labs/flux-schnell"),
        image_cost_eur=_float("IMAGE_COST_EUR", 0.003),
        tts_provider=os.environ.get("TTS_PROVIDER", "none"),
        elevenlabs_api_key=os.environ.get("ELEVENLABS_API_KEY", ""),
        elevenlabs_voice_id=os.environ.get("ELEVENLABS_VOICE_ID", ""),
        elevenlabs_model_id=os.environ.get("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2"),
        elevenlabs_speed=_float("ELEVENLABS_SPEED", 1.05),
        elevenlabs_cost_per_1k_chars_eur=_float("ELEVENLABS_COST_PER_1K_CHARS_EUR", 0.20),
        subtitle_font=os.environ.get("SUBTITLE_FONT", "Arial"),
        video_api_key=os.environ.get("VIDEO_API_KEY", ""),
        video_api_url=os.environ.get("VIDEO_API_URL", ""),
        background_music_path=os.environ.get("BACKGROUND_MUSIC_PATH", ""),
        cost_per_video_eur=_float("COST_PER_VIDEO_EUR", 0.0),
        posts_per_week=_int("POSTS_PER_WEEK", 5),
        publish_slots=[s.strip() for s in slots.split(",") if s.strip()],
        timezone=os.environ.get("TIMEZONE", "Europe/Paris"),
        youtube_client_secrets=os.environ.get("YOUTUBE_CLIENT_SECRETS", "secrets/client_secret.json"),
        youtube_token_file=os.environ.get("YOUTUBE_TOKEN_FILE", "secrets/token.json"),
        youtube_category_id=os.environ.get("YOUTUBE_CATEGORY_ID", "28"),
        default_language=os.environ.get("DEFAULT_LANGUAGE", "fr"),
        audit_every_n_posts=_int("AUDIT_EVERY_N_POSTS", 8),
        metrics_settle_hours=_int("METRICS_SETTLE_HOURS", 48),
        sim_seed=_int("SIM_SEED", 42),
    )

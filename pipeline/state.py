"""Lecture/écriture versionnée de strategy_state.json, base des posts et journal d'évolution."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import Settings


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    """Écriture atomique (fichier temporaire puis remplacement)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- strategy_state

def load_state(s: Settings) -> dict:
    state = read_json(s.state_path)
    if not state:
        raise SystemExit("strategy_state.json introuvable ou vide : lancez d'abord `python main.py init`.")
    return state


def save_state(s: Settings, state: dict, reason: str) -> dict:
    """Archive la version courante dans state/history/ puis écrit la nouvelle (version + 1)."""
    previous = read_json(s.state_path)
    if previous and previous.get("version"):
        s.history_dir.mkdir(parents=True, exist_ok=True)
        dst = s.history_dir / f"strategy_state_v{previous['version']:03d}.json"
        if not dst.exists():
            shutil.copyfile(s.state_path, dst)
        state["version"] = previous["version"] + 1
    else:
        state["version"] = state.get("version") or 1
    state["updated_at"] = now_iso()
    state.setdefault("version_history", []).append(
        {"version": state["version"], "date": state["updated_at"], "raison": reason}
    )
    write_json(s.state_path, state)
    return state


# ---------------------------------------------------------------- base des posts

def load_posts(s: Settings) -> list[dict]:
    return read_json(s.posts_db_path, default=[]) or []


def save_posts(s: Settings, posts: list[dict]) -> None:
    write_json(s.posts_db_path, posts)


def upsert_posts(s: Settings, new_posts: list[dict]) -> list[dict]:
    posts = {p["id_post"]: p for p in load_posts(s)}
    for p in new_posts:
        posts[p["id_post"]] = {**posts.get(p["id_post"], {}), **p}
    ordered = sorted(posts.values(), key=lambda p: p["id_post"])
    save_posts(s, ordered)
    return ordered


# ---------------------------------------------------------------- journal

def log_evolution(s: Settings, title: str, lines: list[str]) -> None:
    path = s.evolution_log
    if not path.exists():
        path.write_text("# Journal d'évolution de la stratégie\n\n"
                        "Chaque pivot décidé par la boucle d'audit est consigné ici avec sa raison exacte.\n\n",
                        encoding="utf-8")
    block = [f"## {now_iso()} — {title}", ""] + [f"- {line}" for line in lines] + ["", ""]
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(block))

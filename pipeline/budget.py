"""Garde-fou de dépenses : registre mensuel des coûts et refus au-delà de MAX_MONTHLY_COST_EUR."""
from __future__ import annotations

from datetime import datetime, timezone

from config import Settings
from pipeline.state import now_iso, read_json, write_json


class BudgetExceeded(RuntimeError):
    """Levée quand une dépense ferait dépasser le plafond mensuel."""


def _month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _ledger(s: Settings) -> dict:
    return read_json(s.ledger_path, default={}) or {}


def spent_this_month(s: Settings) -> float:
    month = _ledger(s).get(_month_key(), {})
    return round(sum(e["cost_eur"] for e in month.get("entries", [])), 4)


def remaining(s: Settings) -> float:
    return round(s.max_monthly_cost_eur - spent_this_month(s), 4)


def check(s: Settings, estimated_eur: float, label: str) -> None:
    """À appeler AVANT toute dépense. Refuse si le plafond serait dépassé."""
    if spent_this_month(s) + estimated_eur > s.max_monthly_cost_eur:
        raise BudgetExceeded(
            f"Plafond mensuel atteint pour « {label} » : dépensé {spent_this_month(s):.2f} € "
            f"+ estimé {estimated_eur:.2f} € > MAX_MONTHLY_COST_EUR={s.max_monthly_cost_eur:.2f} €"
        )


def record(s: Settings, cost_eur: float, label: str, simulated: bool = False, **details) -> None:
    ledger = _ledger(s)
    month = ledger.setdefault(_month_key(), {"entries": []})
    month["entries"].append({
        "date": now_iso(), "label": label, "cost_eur": round(cost_eur, 5),
        "simule": simulated, **details,
    })
    write_json(s.ledger_path, ledger)


def llm_cost_eur(s: Settings, input_tokens: int, output_tokens: int) -> float:
    usd = (input_tokens * s.llm_price_in_usd_per_mtok + output_tokens * s.llm_price_out_usd_per_mtok) / 1_000_000
    return usd * s.usd_to_eur

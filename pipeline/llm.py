"""Appel LLM (API Claude) avec sortie JSON structurée, plafond de coût et repli de sécurité.

Sans clé ANTHROPIC_API_KEY (ou LLM_PROVIDER=mock), `available()` renvoie False et chaque module
utilise son générateur local déterministe : la boucle complète reste testable sans dépense.
"""
from __future__ import annotations

import json

from config import Settings
from pipeline import budget


class LLMError(RuntimeError):
    pass


def available(s: Settings) -> bool:
    if not s.llm_enabled:
        return False
    try:
        import anthropic  # noqa: F401
    except ImportError:
        print("[llm] paquet `anthropic` absent (pip install -r requirements.txt) → mode simulé.")
        return False
    return True


def call_json(s: Settings, *, system: str, prompt: str, schema: dict, label: str,
              max_tokens: int = 16000) -> dict:
    """Envoie une requête à Claude et renvoie le JSON validé par le schéma (structured outputs)."""
    import anthropic

    # Garde-fou : estimation pessimiste (entrée ≈ 1 jeton / 3,5 caractères, sortie = max_tokens).
    est_in = int((len(system) + len(prompt) + len(json.dumps(schema))) / 3.5)
    budget.check(s, budget.llm_cost_eur(s, est_in, max_tokens), label)

    client = anthropic.Anthropic(api_key=s.anthropic_api_key)
    try:
        with client.beta.messages.stream(
            model=s.llm_model,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # si le modèle décline une requête, l'API la rejoue sur un modèle de repli
            system=system,
            output_config={
                "effort": s.llm_effort,
                "format": {"type": "json_schema", "schema": schema},
            },
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            response = stream.get_final_message()
    except anthropic.RateLimitError as exc:
        raise LLMError(f"Limite de débit API atteinte : {exc}") from exc
    except anthropic.APIStatusError as exc:
        raise LLMError(f"Erreur API {exc.status_code} : {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise LLMError(f"Connexion à l'API impossible : {exc}") from exc

    usage = response.usage
    cost = budget.llm_cost_eur(s, usage.input_tokens, usage.output_tokens)
    budget.record(s, cost, label, model=s.llm_model,
                  input_tokens=usage.input_tokens, output_tokens=usage.output_tokens)

    if response.stop_reason == "refusal":
        raise LLMError(f"Requête refusée par le modèle ({label}).")
    if response.stop_reason == "max_tokens":
        raise LLMError(f"Réponse tronquée (max_tokens) pour {label} : augmenter max_tokens ou réduire le batch.")

    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMError(f"JSON invalide renvoyé pour {label} : {exc}") from exc

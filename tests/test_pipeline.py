"""Tests de bout en bout en DRY_RUN (bibliothèque standard uniquement) : python -m unittest -v"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import Settings  # noqa: E402
from pipeline import generator, niche_analyzer, optimizer, video_provider, youtube_client  # noqa: E402
from pipeline.budget import BudgetExceeded, check  # noqa: E402
from pipeline.state import load_posts, load_state, upsert_posts  # noqa: E402


class PipelineDryRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "data", self.tmp / "data")
        self.s = Settings(root=self.tmp, dry_run=True, llm_provider="mock", video_provider="mock")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _batch(self):
        state = load_state(self.s)
        batch = generator.generate_batch(self.s, state)
        posts = youtube_client.schedule(self.s, batch["posts"])
        posts = video_provider.produce_batch(self.s, state, posts)
        upsert_posts(self.s, youtube_client.publish_posts(self.s, posts))
        state["batch_courant"] = batch["batch"]
        from pipeline.state import save_state
        save_state(self.s, state, "test")
        return posts

    def test_niche_ranking_and_initial_state(self):
        state = niche_analyzer.run(self.s)
        self.assertEqual(state["niche"]["id"], "ia_outils")
        self.assertEqual(len(state["top3"]), 3)
        self.assertEqual(sum(state["allocation_batch_suivant"].values()), 8)
        self.assertEqual(set(state["sous_formats"]), {"A", "B", "C"})

    def test_batch_scripts_respect_constraints(self):
        niche_analyzer.run(self.s)
        posts = self._batch()
        self.assertEqual(len(posts), 8)
        for p in posts:
            self.assertTrue(90 <= p["nb_mots_voix_off"] <= 115, p["nb_mots_voix_off"])
            self.assertTrue(4 <= len(p["scenes_visuelles"]) <= 6)
            self.assertEqual(p["controle_qualite"], ["OK"])
            self.assertIn("publication_prevue", p)
        self.assertEqual([p["sous_format"] for p in posts[:3]], ["A", "B", "C"])  # entrelacement

    def test_schedule_five_weekdays_alternating_slots(self):
        niche_analyzer.run(self.s)
        posts = self._batch()
        from datetime import datetime
        days = [datetime.fromisoformat(p["publication_prevue"]) for p in posts]
        self.assertTrue(all(d.weekday() < 5 for d in days))
        self.assertEqual({d.strftime("%H:%M") for d in days}, {"12:30", "18:30"})

    def test_audit_reallocates_70_30_and_versions_state(self):
        niche_analyzer.run(self.s)
        self._batch()
        v_before = load_state(self.s)["version"]
        record = optimizer.run_audit(self.s, load_state(self.s))
        state = load_state(self.s)
        self.assertGreater(state["version"], v_before)
        self.assertEqual(state["sous_formats"][record["elimine"]]["statut"], "elimine")
        alloc = state["allocation_batch_suivant"]
        self.assertEqual(alloc[record["gagnant"]], 6)
        self.assertEqual(alloc[record["nouvelle_variante"]], 2)
        self.assertTrue((self.tmp / "evolution_log.md").exists())
        self.assertTrue(any(self.s.history_dir.glob("strategy_state_v*.json")))
        self.assertTrue(all(p.get("audite") for p in load_posts(self.s)))

    def test_low_retention_triggers_faster_pacing(self):
        niche_analyzer.run(self.s)
        self._batch()
        state = load_state(self.s)
        state["seuils"]["retention_min"] = 999  # force la règle
        state["seuils"]["regarde_vs_swipe_min"] = 999
        record = optimizer.run_audit(self.s, state)
        new = load_state(self.s)
        self.assertTrue(record["rythme_accelere"] and record["hooks_reecrits"])
        self.assertLessEqual(new["regles"]["secondes_par_plan"], 2.5)
        self.assertLess(new["regles"]["mots_par_phrase_max"], 12)

    def test_budget_guard(self):
        self.s.max_monthly_cost_eur = 1.0
        with self.assertRaises(BudgetExceeded):
            check(self.s, 2.0, "test")


if __name__ == "__main__":
    unittest.main()

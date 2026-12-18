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


class ProbationRuleTest(unittest.TestCase):
    setUp = PipelineDryRunTest.setUp
    tearDown = PipelineDryRunTest.tearDown
    _batch = PipelineDryRunTest._batch

    def test_close_scores_keep_weakest_on_probation(self):
        niche_analyzer.run(self.s)
        self._batch()
        saved = dict(youtube_client.SIM_PROFILES)
        try:  # B et C proches : l'écart du dernier avec la médiane sera < 10 points
            youtube_client.SIM_PROFILES.update({"A": (1.3, 76, 74), "B": (1.0, 66, 67), "C": (0.97, 65, 66)})
            record = optimizer.run_audit(self.s, load_state(self.s))
        finally:
            youtube_client.SIM_PROFILES.clear()
            youtube_client.SIM_PROFILES.update(saved)
        self.assertLess(record["ecart_dernier_mediane"], optimizer.MIN_GAP_TO_ELIMINATE)
        self.assertIsNone(record["elimine"])
        state = load_state(self.s)
        sursis = record["sursis"]
        self.assertEqual(state["sous_formats"][sursis]["statut"], "actif")
        alloc = state["allocation_batch_suivant"]
        self.assertEqual(alloc[record["gagnant"]], 6)
        self.assertEqual(alloc[sursis], 1)
        self.assertEqual(alloc[record["nouvelle_variante"]], 1)
        self.assertEqual(sum(alloc.values()), 8)


class MediaTest(unittest.TestCase):
    def test_words_from_elevenlabs_alignment(self):
        from pipeline.media import words_from_alignment
        text = "Salut à tous"
        starts = [i * 0.1 for i in range(len(text))]
        words = words_from_alignment({"characters": list(text), "character_start_times_seconds": starts,
                                      "character_end_times_seconds": [x + 0.1 for x in starts]})
        self.assertEqual([w["mot"] for w in words], ["Salut", "à", "tous"])
        self.assertAlmostEqual(words[1]["debut"], 0.6)
        self.assertAlmostEqual(words[2]["fin"], 1.2)

    def test_ass_subtitles_highlight_each_word(self):
        from pipeline.media import Voice, estimate_words
        tmp = Path(tempfile.mkdtemp())
        post = {"voix_off": "un deux trois quatre cinq six sept", "texte_ecran_hook": "Regarde ça",
                "scenes_visuelles": ["a", "b", "c", "d"]}
        words = estimate_words(post["voix_off"])
        tl = video_provider.build_timeline(post, 2.5, Voice(None, words[-1]["fin"] + 0.35, words, "test"))
        video_provider.write_ass(tl, tmp / "s.ass", "Arial")
        ass = (tmp / "s.ass").read_text(encoding="utf-8")
        self.assertEqual(ass.count("Style: Sub"), 1)
        self.assertEqual(ass.count(",Sub,"), 7)          # un événement par mot prononcé
        self.assertIn("REGARDE ÇA", ass)
        self.assertEqual(tl["plans"][0]["debut"], 0.0)
        self.assertAlmostEqual(tl["plans"][-1]["fin"], tl["duree_s"])
        shutil.rmtree(tmp)


class DoctorTest(unittest.TestCase):
    def test_doctor_never_prints_secret_values(self):
        import io
        import os
        from contextlib import redirect_stdout
        import check_setup
        secrets = {"ANTHROPIC_API_KEY": "sk-ant-SECRET-123456", "ELEVENLABS_API_KEY": "sk_SECRET_ELEVEN",
                   "ELEVENLABS_VOICE_ID": "VOICESECRET", "REPLICATE_API_TOKEN": "r8_SECRET_REPL",
                   "TTS_PROVIDER": "elevenlabs", "IMAGE_PROVIDER": "replicate"}
        old = {k: os.environ.get(k) for k in secrets}
        os.environ.update(secrets)
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                check_setup.run(online=False)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        out = buf.getvalue()
        for value in secrets.values():
            if "SECRET" in value:
                self.assertNotIn(value, out)
        self.assertIn("ANTHROPIC_API_KEY", out)


if __name__ == "__main__":
    unittest.main()

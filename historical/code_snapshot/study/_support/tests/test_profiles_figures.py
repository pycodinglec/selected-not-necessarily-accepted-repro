"""Publication exports preserve item identity, missingness and source provenance.

All generated test data stay in temporary folders. Rendering tests run only
when the optional plotting dependency is installed; no test calls an API.
"""

import csv
from copy import deepcopy
import importlib.util
from itertools import product
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from study.profiles import figures, rq1


PROJECT = Path(__file__).resolve().parents[3]
HAS_MATPLOTLIB = importlib.util.find_spec("matplotlib") is not None


def fixture(extra_model=None):
    config = json.loads((PROJECT / "study/profiles/config_main_check.json").read_text())
    config["phase"] = "pilot"
    if extra_model:
        config["models"].append(extra_model)
    assignments = rq1.build_assignments(config, [0])
    records = []
    for index, job in enumerate(assignments):
        if job["format"] == "choose":
            prefix = "선택:" if job["language"] == "ko" else "Selected:"
            text = prefix + " A,B,C,D,E,F\nSynthetic reason."
        else:
            terms = ["수용", "거절", "유보"] if job["language"] == "ko" else ["Accept", "Reject", "Defer"]
            text = "\n".join(letter + ": " + terms[i % 3] for i, letter in enumerate(job["letter_to_item"]))
            text += "\nSynthetic reason."
        if index == 0:
            text = "Invalid synthetic answer."
        records.append({"assignment_id": job["id"], "status": "valid", "response_text": text})
    summary = {"RQ1": rq1.summarize(assignments, records)}
    return config, assignments, records, summary


def save_fixture(folder, values):
    for name, value in zip(figures.SOURCE_NAMES, values):
        figures.write_json(folder / name, value)


class PublicationFigureTests(unittest.TestCase):
    def setUp(self):
        guard = patch("socket.socket.connect", side_effect=AssertionError("Network forbidden"))
        guard.start()
        self.addCleanup(guard.stop)
        self.values = fixture()

    def test_complete_grid_stable_items_and_missing_rates_are_retained(self):
        config, _, _, summary = self.values
        rows = figures.figure_rows(config, summary)
        self.assertEqual(len(rows), 288)
        self.assertEqual([r["item_id"] for r in rows[:12]], list(rq1.ITEM_DOMAINS))
        missing = [r for r in rows if r["selection"]["n"] == 0]
        self.assertEqual(len(missing), 12)
        self.assertTrue(all(r["selection"]["rate"] is None for r in missing))
        self.assertTrue(all(r["acceptance"]["n"] == 1 for r in rows))
        reverse = deepcopy(summary)
        reverse["RQ1"]["item_comparisons"].reverse()
        self.assertEqual(rows, figures.figure_rows(config, reverse))

    def test_coincident_marks_preserve_all_item_ids_and_do_not_jitter(self):
        config, _, _, summary = self.values
        rows = figures.figure_rows(config, summary)
        panel = [r for r in rows if r["model"] == config["models"][-1] and r["language"] == "en"]
        groups, missing = figures.scatter_groups(panel)
        self.assertEqual(missing, [])
        self.assertLess(len(groups), len(panel))
        self.assertEqual(sum(len(g["item_ids"]) for g in groups), 24)
        for context in figures.CONTEXTS:
            self.assertEqual(sorted(item for g in groups if g["context"] == context for item in g["item_ids"]),
                             sorted(figures.ITEM_NAMES))
        self.assertTrue(all(g["selection"]["rate"] in (0, 1) and g["acceptance"]["rate"] in (0, 1) for g in groups))

    def test_csv_has_every_measure_and_empty_missing_values(self):
        config, _, _, summary = self.values
        rows = figures.figure_rows(config, summary)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            figures.export_data(folder, rows)
            with (folder / "figure_data.csv").open() as stream:
                exported = list(csv.DictReader(stream))
            self.assertEqual(len(exported), 1152)
            missing = [r for r in exported if r["n"] == "0"]
            self.assertEqual(len(missing), 12)
            self.assertTrue(all(r["rate"] == r["ci95_low"] == r["ci95_high"] == "" for r in missing))
            self.assertEqual({r["measure"] for r in exported}, set(figures.METRICS))
            self.assertEqual(json.loads((folder / "figure_data.json").read_text()), rows)

    def test_uncollected_main_writes_no_demo_figures_and_needs_no_matplotlib(self):
        config = deepcopy(self.values[0])
        config["phase"] = "main"
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            figures.write_json(folder / "config.json", config)
            with patch.dict("sys.modules", {"matplotlib": None}):
                result = figures.generate_figures(folder)
            self.assertEqual(result["status"], "not_collected")
            self.assertEqual(result["figures"], [])
            self.assertEqual(list((folder / "figures").iterdir()), [folder / "figures/manifest.json"])

    def test_stale_summary_is_rejected_before_plotting(self):
        values = deepcopy(self.values)
        values[3]["RQ1"]["item_comparisons"][0]["acceptance"]["count"] += 1
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            save_fixture(folder, values)
            with self.assertRaisesRegex(ValueError, "do not match"):
                figures.generate_figures(folder)
            self.assertFalse((folder / "figures/figure_data.csv").exists())

    def test_changed_collection_analysis_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            save_fixture(folder, self.values)
            (folder / "code_snapshot").mkdir()
            figures.write_json(folder / "code_snapshot/manifest.json", {"study/profiles/rq1.py": "outdated"})
            with self.assertRaisesRegex(ValueError, "collection snapshot"):
                figures.generate_figures(folder)

    @unittest.skipUnless(HAS_MATPLOTLIB, "Optional Matplotlib is not installed")
    def test_dense_labels_move_text_without_overlap_or_point_jitter(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        config, _, _, summary = self.values
        rows = figures.figure_rows(config, summary)
        panel = deepcopy([r for r in rows if r["model"] == config["models"][-1] and r["language"] == "en"])
        for row in panel:
            count = 20 + row["item_number"] // 2 + (row["context"] == figures.CONTEXTS[1])
            row["selection"] = rq1.proportion(count, 48)
            row["acceptance"] = rq1.proportion(count + 1, 48)
        groups, _ = figures.scatter_groups(panel)
        before = deepcopy(groups)
        figure, axis = plt.subplots(figsize=(5, 5))
        try:
            axis.set(xlim=(0, 100), ylim=(0, 100))
            figures.place_item_labels(figure, axis, groups)
            figure.canvas.draw()
            renderer = figure.canvas.get_renderer()
            labels = [text for text in axis.texts if text.get_text()]
            self.assertEqual(len(labels), len(groups))
            boxes = [text.get_window_extent(renderer) for text in labels]
            for i, box in enumerate(boxes):
                self.assertFalse(any(box.overlaps(other) for other in boxes[i + 1:]))
            self.assertEqual(groups, before)
        finally:
            plt.close(figure)

    @unittest.skipUnless(HAS_MATPLOTLIB, "Optional Matplotlib is not installed")
    def test_vector_and_raster_exports_are_hashed_and_scoped_to_pilot(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            save_fixture(folder, self.values)
            result = figures.generate_figures(folder)
            self.assertEqual(result["status"], "rendered")
            self.assertEqual(result["scope"], "pilot_check")
            self.assertEqual(result["row_count"], 288)
            self.assertEqual(result["omitted_scatter_points"], 12)
            self.assertEqual(len(result["figures"]), 4)
            self.assertEqual(len(result["artifact_sha256"]), 14)
            for relative, digest in result["artifact_sha256"].items():
                self.assertTrue(relative.startswith("figures/"))
                self.assertEqual(figures.sha256(folder / relative), digest)
            for name, digest in result["sources"].items():
                self.assertEqual(figures.sha256(folder / name), digest)
            for entry in result["figures"]:
                self.assertTrue((folder / entry["files"]["png"]).read_bytes().startswith(b"\x89PNG"))
                self.assertTrue((folder / entry["files"]["pdf"]).read_bytes().startswith(b"%PDF"))
                svg = (folder / entry["files"]["svg"]).read_text()
                self.assertIn("PIPELINE CHECK ONLY", svg)
                self.assertIn("GPT-6 Luna", svg)
                self.assertNotIn(str(PROJECT), svg)

    @unittest.skipUnless(HAS_MATPLOTLIB, "Optional Matplotlib is not installed")
    def test_seven_models_export_every_combination_and_hide_unused_panels(self):
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        values = fixture(extra_model="gpt-6.1-sol")
        config = values[0]
        figure, panels = figures.model_panels(plt, config["models"], 16, 4.5, 3)
        try:
            self.assertEqual(len(panels), 7)
            self.assertEqual(len(figure.axes), 9)
            self.assertEqual(sum(axis.get_visible() for axis in figure.axes), 7)
        finally:
            plt.close(figure)

        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            save_fixture(folder, values)
            result = figures.generate_figures(folder)
            self.assertEqual(result["row_count"], 336)
            self.assertEqual(len(result["figures"]), 4)
            with (folder / "figures/figure_data.csv").open() as stream:
                exported = list(csv.DictReader(stream))
            keys = [(row["model"], row["language"], row["context"], row["item_id"], row["measure"])
                    for row in exported]
            expected = set(product(config["models"], config["languages"], figures.CONTEXTS,
                                   figures.ITEM_NAMES, figures.METRICS))
            self.assertEqual(len(keys), 1344)
            self.assertEqual(len(keys), len(set(keys)))
            self.assertEqual(set(keys), expected)
            for entry in result["figures"]:
                svg = (folder / entry["files"]["svg"]).read_text()
                for model in config["models"]:
                    self.assertIn(figures.MODEL_NAMES[model], svg)
                for relative in entry["files"].values():
                    self.assertEqual(figures.sha256(folder / relative), result["artifact_sha256"][relative])


if __name__ == "__main__":
    unittest.main()

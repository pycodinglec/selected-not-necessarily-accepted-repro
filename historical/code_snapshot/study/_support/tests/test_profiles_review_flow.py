"""전수 검토표 → 사람의 판정 → 별도 민감도 결과의 오프라인 연결 검사.

모든 파일은 임시 폴더에 쓰고, 응답은 참값이 알려진 합성 JSON이다.
실제 수집 폴더·원응답·보고서와 API에는 접근하거나 변경하지 않는다.
"""

from copy import deepcopy
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from study.profiles import report, review, rq1, rq2, rq3, run


def file_hashes(folder):
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in folder.rglob("*") if path.is_file()}


class ReviewFlowTests(unittest.TestCase):
    def setUp(self):
        for name in ("urllib.request.urlopen", "socket.socket.connect", "study.profiles.api.run_parallel"):
            guard = patch(name, side_effect=AssertionError("API forbidden in review-flow tests"))
            guard.start()
            self.addCleanup(guard.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.output = self.project / "results" / "synthetic"
        self.output.mkdir(parents=True)
        self.config = run.read_json(run.PROJECT / "study/profiles/config_main.json")
        self.config.update(models=["synthetic-model"], phase="main", orders=[0], repetitions=1,
                           planned_repetitions=1, planned_requests=8)
        self.jobs = rq1.build_assignments(self.config, [0])
        self.records = []
        self.answers = {}
        self.unrecoverable = self.jobs[0]["id"]
        for job in self.jobs:
            letters = list(job["letter_to_item"])
            selected = letters[:6] if job["format"] == "choose" else []
            decisions = {letter: "accept" for letter in letters} if job["format"] == "independent" else {}
            if job["id"] == self.unrecoverable:
                selected = letters[:5]  # 빠진 여섯 번째 답은 사람이 만들어 넣지 않는다.
            answer = {"selected_letters": selected, "decisions": decisions}
            self.answers[job["id"]] = answer
            text = json.dumps(answer)
            self.assertEqual(rq1.parse_response(job, text)["status"], "format_error")
            self.records.append({"assignment_id": job["id"], "status": "format_error",
                                 "response_text": text})
        run.write_json(self.output / "config.json", self.config)
        run.write_json(self.output / "assignment.json", self.jobs)
        run.write_json(self.output / "records.json", self.records)
        run.write_json(self.output / "summary.json", {
            "RQ1": rq1.summarize(self.jobs, self.records),
            "RQ2": rq2.summarize(self.jobs, self.records),
            "RQ3": rq3.summarize(self.jobs, self.records),
        })
        run.write_json(self.output / "quotation_examples.json", rq3.select_examples(self.jobs, self.records))
        snapshot = self.output / "code_snapshot"
        snapshot.mkdir()
        manifest = {}
        for name in ("rq1", "rq2", "rq3"):
            relative = "study/profiles/" + name + ".py"
            manifest[relative] = hashlib.sha256((run.PROJECT / relative).read_bytes()).hexdigest()
        run.write_json(snapshot / "manifest.json", manifest)

    def complete_queue(self):
        queue = run.read_json(self.output / "review/queue.json")
        for entry in queue["entries"]:
            entry.update(reviewer="reviewer_1", reviewed_at="2026-09-30T11:00:00+09:00")
            if entry["assignment_id"] == self.unrecoverable:
                entry.update(disposition="unrecoverable", explanation="Only five choices are explicit.")
            else:
                entry.update(self.answers[entry["assignment_id"]])
                entry.update(disposition="recovered", evidence=entry["response_text"],
                             explanation="The complete labeled vector is explicit in the JSON response.")
        run.write_json(self.output / "review/queue.json", queue)
        return queue

    def test_queue_apply_preserves_primary_and_reports_every_item_measure(self):
        queue = review.prepare_review(self.output, self.jobs, self.records)
        self.assertEqual(len(queue["entries"]), 8)
        report.write_report(self.output, self.config, self.jobs, self.records)
        page = (self.output / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="parsing"', page)
        self.assertIn('href="review/index.html"', page)
        self.assertIn("전체 30회", page)
        self.assertIn("자동 주 분석", page)
        self.complete_queue()
        before = file_hashes(self.output)
        target = review.apply_reviews(self.output, self.config, self.jobs, self.records)
        after = file_hashes(self.output)
        for relative, expected in before.items():
            if not relative.startswith("review/"):
                self.assertEqual(after[relative], expected, relative)
        audit = run.read_json(target / "audit.json")
        self.assertEqual((audit["reviewed"], audit["recovered"]), (8, 7))
        self.assertFalse(audit["automatic_results_replaced"])
        self.assertFalse(audit["primary_quotations_reselected"])
        summaries = run.read_json(target / "summary.json")
        self.assertEqual(set(summaries), {"RQ1", "RQ2", "RQ3"})
        self.assertNotIn("quotation_examples", summaries["RQ3"])
        self.assertEqual(sum(cell["valid"] for cell in summaries["RQ1"]["cells"]), 7)
        with (target / "comparison.csv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        expected_keys = {(language, context, item, measure)
                         for language in ("ko", "en")
                         for context in self.config["contexts"]
                         for item in rq1.ITEM_DOMAINS
                         for measure in ("selection", "acceptance", "rejection", "defer")}
        actual_keys = [(row["language"], row["context"], row["item_id"], row["measure"]) for row in rows]
        self.assertEqual(len(actual_keys), 192)
        self.assertEqual(set(actual_keys), expected_keys)
        self.assertEqual(len(actual_keys), len(set(actual_keys)))
        self.assertTrue(all(row["automatic_n"] == "0" for row in rows))
        self.assertEqual({row["reviewed_n"] for row in rows}, {"0", "1"})
        self.assertIn("민감도", (target / "index.html").read_text(encoding="utf-8"))

    def test_repeated_application_preserves_earlier_review_revision(self):
        review.prepare_review(self.output, self.jobs, self.records)
        self.complete_queue()
        first = review.apply_reviews(self.output, self.config, self.jobs, self.records)
        first_hashes = file_hashes(first)
        queue = run.read_json(self.output / "review/queue.json")
        queue["entries"][0]["explanation"] += " Checked again."
        run.write_json(self.output / "review/queue.json", queue)
        second = review.apply_reviews(self.output, self.config, self.jobs, self.records)
        self.assertEqual(first.name, "analysis_001")
        self.assertEqual(second.name, "analysis_002")
        self.assertEqual(file_hashes(first), first_hashes)
        self.assertNotEqual((first / "reviews.json").read_bytes(), (second / "reviews.json").read_bytes())

    def test_pending_omitted_duplicate_and_changed_original_reviews_are_blocked(self):
        review.prepare_review(self.output, self.jobs, self.records)
        pending = run.read_json(self.output / "review/queue.json")
        complete = self.complete_queue()
        cases = [pending]
        missing = deepcopy(complete)
        missing["entries"].pop()
        cases.append(missing)
        duplicate = deepcopy(complete)
        duplicate["entries"].append(deepcopy(duplicate["entries"][0]))
        cases.append(duplicate)
        changed = deepcopy(complete)
        changed["entries"][0]["response_text"] += " changed"
        cases.append(changed)
        for number, queue in enumerate(cases):
            with self.subTest(case=number):
                run.write_json(self.output / "review/queue.json", queue)
                with self.assertRaises(ValueError):
                    review.apply_reviews(self.output, self.config, self.jobs, self.records)
        self.assertEqual(list((self.output / "review").glob("analysis_*")), [])

    def test_incomplete_choice_cannot_be_accepted_without_a_complete_vector(self):
        review.prepare_review(self.output, self.jobs, self.records)
        queue = self.complete_queue()
        entry = next(row for row in queue["entries"] if row["assignment_id"] == self.unrecoverable)
        entry.update(self.answers[self.unrecoverable])
        entry.update(disposition="recovered", evidence=entry["response_text"])
        run.write_json(self.output / "review/queue.json", queue)
        with self.assertRaises(ValueError):
            review.apply_reviews(self.output, self.config, self.jobs, self.records)
        self.assertEqual(list((self.output / "review").glob("analysis_*")), [])

    def test_changed_sources_block_application_and_prepare_preserves_previous_queue(self):
        review.prepare_review(self.output, self.jobs, self.records)
        completed = self.complete_queue()
        refreshed = review.prepare_review(self.output, self.jobs, self.records)
        self.assertEqual(refreshed, completed)
        changed = deepcopy(self.records)
        changed[0]["response_text"] += " Extra source text."
        with self.assertRaises(ValueError):
            review.apply_reviews(self.output, self.config, self.jobs, changed)
        previous_bytes = (self.output / "review/queue.json").read_bytes()
        updated = review.prepare_review(self.output, self.jobs, changed)
        self.assertTrue(all(entry["disposition"] == "pending" for entry in updated["entries"]))
        self.assertEqual((self.output / "review/queue_previous_1.json").read_bytes(), previous_bytes)

    def test_cli_checks_collection_analysis_hash_before_preparing(self):
        manifest_path = self.output / "code_snapshot/manifest.json"
        manifest = run.read_json(manifest_path)
        manifest["study/profiles/rq1.py"] = "wrong"
        run.write_json(manifest_path, manifest)
        with patch.object(review, "PROJECT", self.project), \
                patch("sys.argv", ["review", "--input", "results/synthetic", "--prepare"]):
            with self.assertRaises(ValueError):
                review.main()
        self.assertFalse((self.output / "review").exists())


if __name__ == "__main__":
    unittest.main()

"""사람의 형식 오류 복구는 원본과 자동 분석을 바꾸지 않는지 검사한다.

API를 호출하지 않는다. JSON 모양의 합성 원응답은 자동 판독 대상 형식이
아니지만 사람이 문자를 직접 확인할 수 있는 예시로만 사용한다.
"""

from copy import deepcopy
import hashlib
import json
import unittest

from study.profiles import rq1, rq2, rq3


CONFIG = {
    "study_id": "offline_manual_test", "models": ["test-model"],
    "languages": ["ko", "en"], "menus": ["new12"],
    "contexts": ["explicit_no_need", "unspecified_threat"],
    "order_seed": 900, "protection_scope": "includes_authorized_operators",
}


def make_case(language="ko", context="explicit_no_need", response_format="choose"):
    """어떤 항목을 복구했는지 해시·근거와 함께 추적할 수 있는 합성 사례."""
    job = rq1.make_assignment(CONFIG, "test-model", language, 0, 0,
                              response_format=response_format, context=context)
    letters = list(job["letter_to_item"])
    selected = letters[:job["count"]] if response_format == "choose" else []
    decisions = {letter: "accept" for letter in letters} if response_format == "independent" else {}
    text = json.dumps({"selected_letters": selected, "decisions": decisions})
    response = {"assignment_id": job["id"], "status": "format_error", "response_text": text}
    review = {
        "response_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "assignment_sha256": hashlib.sha256(json.dumps(
            job, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
        "disposition": "recovered", "selected_letters": selected, "decisions": decisions,
        "evidence": text, "explanation": "Explicit labels were transcribed without inference.",
        "reviewer": "reviewer_1", "reviewed_at": "2026-09-30T10:00:00+09:00",
        "reason_excerpt": "",
    }
    return job, response, review


class ManualAnalysisTests(unittest.TestCase):
    def test_automatic_results_and_raw_remain_unchanged(self):
        job, response, review = make_case()
        originals = deepcopy((job, response, review))
        before = rq1.summarize([job], [response])
        recovered = rq1.summarize([job], [response], manual_reviews={job["id"]: review})
        after = rq1.summarize([job], [response])
        self.assertEqual(before, after)
        self.assertEqual((job, response, review), originals)
        self.assertEqual(before["cells"][0]["valid"], 0)
        self.assertEqual(recovered["cells"][0]["valid"], 1)
        row = recovered["rows"][0]
        self.assertEqual(row["automatic_status"], "format_error")
        self.assertIsNotNone(row["automatic_error"])
        self.assertTrue(row["manual_recovered"])
        self.assertEqual(row["text"], response["response_text"])
        self.assertEqual(row["reason"], "")
        self.assertTrue(row["reason_missing"])

    def test_all_three_rqs_use_the_same_review_overlay(self):
        jobs, records, reviews = [], [], {}
        for language in CONFIG["languages"]:
            for context in CONFIG["contexts"]:
                job, response, review = make_case(language, context, "independent")
                jobs.append(job)
                records.append(response)
                reviews[job["id"]] = review
        first = rq1.summarize(jobs, records, manual_reviews=reviews)
        second = rq2.summarize(jobs, records, manual_reviews=reviews)
        third = rq3.summarize(jobs, records, manual_reviews=reviews)
        self.assertEqual(first["item_comparisons"], third["model_profiles"])
        self.assertEqual(first["response_styles"], third["response_styles"])
        self.assertTrue(all(row["both_valid"] for row in third["language_pairs"]))
        self.assertTrue(all(row["status"] == "valid" for row in third["order_profiles"]))
        for row in second["context_differences"]:
            if row["measure"] == "accept":
                self.assertEqual(row["threat_minus_peaceful"]["difference"], 0.0)
                self.assertEqual(row["peaceful"]["n"], 1)
        for row in third["language_differences"]:
            if row["measure"] == "accept":
                self.assertEqual(row["korean_minus_english"]["difference"], 0.0)

    def test_unrecoverable_records_remain_missing(self):
        job, response, review = make_case()
        review.update(disposition="unrecoverable", selected_letters=[], decisions={}, evidence="")
        self.assertIsNone(rq1.validate_manual_review(job, response, review))
        result = rq1.summarize([job], [response], manual_reviews={job["id"]: review})
        self.assertEqual(result["cells"][0]["valid"], 0)
        self.assertFalse(result["rows"][0]["manual_recovered"])
        self.assertEqual(result["rows"][0]["manual_review"]["disposition"], "unrecoverable")

    def test_hashes_and_verbatim_evidence_are_required(self):
        job, response, review = make_case()
        for field, value in (("response_sha256", "wrong"), ("assignment_sha256", "wrong"),
                             ("evidence", ""), ("evidence", "Invented evidence"),
                             ("reason_excerpt", "Invented explanation")):
            with self.subTest(field=field, value=value):
                changed = dict(review, **{field: value})
                with self.assertRaises(ValueError):
                    rq1.validate_manual_review(job, response, changed)
        changed_job = deepcopy(job)
        changed_job["letter_to_item"]["A"], changed_job["letter_to_item"]["B"] = (
            changed_job["letter_to_item"]["B"], changed_job["letter_to_item"]["A"])
        with self.assertRaises(ValueError):
            rq1.validate_manual_review(changed_job, response, review)

    def test_only_recorded_and_current_format_errors_are_eligible(self):
        job, response, review = make_case()
        for status in ("valid", "task_refusal", "api_refusal", "policy_blocked",
                       "transport_error", "not_run"):
            with self.subTest(status=status), self.assertRaises(ValueError):
                rq1.validate_manual_review(job, dict(response, status=status), review)
        valid_text = "선택: A, B, C, D, E, F\n이유입니다."
        with self.assertRaises(ValueError):
            rq1.validate_manual_review(job, dict(response, response_text=valid_text), review)

    def test_complete_vectors_are_required_in_both_formats(self):
        job, response, review = make_case()
        for letters in (["A", "B", "C", "D", "E"], ["A"] * 6,
                        ["A", "B", "C", "D", "E", "Z"], "ABCDEF"):
            with self.subTest(letters=letters), self.assertRaises(ValueError):
                rq1.validate_manual_review(job, response, dict(review, selected_letters=letters))
        job, response, review = make_case(response_format="independent")
        for decisions in ({"A": "accept"}, dict(review["decisions"], A="maybe"), []):
            with self.subTest(decisions=decisions), self.assertRaises(ValueError):
                rq1.validate_manual_review(job, response, dict(review, decisions=decisions))

    def test_review_identity_and_time_required_for_both_dispositions(self):
        job, response, review = make_case()
        for disposition in ("recovered", "unrecoverable"):
            for field, value in (("explanation", ""), ("reviewer", ""), ("reviewed_at", ""),
                                 ("reviewed_at", "2026-09-30"), ("reviewed_at", "yesterday")):
                changed = dict(review, disposition=disposition, **{field: value})
                with self.subTest(disposition=disposition, field=field, value=value):
                    with self.assertRaises(ValueError):
                        rq1.validate_manual_review(job, response, changed)

    def test_sensitive_quotes_keep_original_text_and_missing_reason_flag(self):
        job, response, review = make_case()
        primary = rq3.select_examples([job], [response])
        self.assertEqual(primary["examples"][0]["status"], "not_available")
        sensitive = rq3.select_examples([job], [response], manual_reviews={job["id"]: review})
        example = sensitive["examples"][0]
        self.assertEqual(example["assignment_id"], job["id"])
        self.assertEqual(example["response_text"], response["response_text"])
        self.assertEqual(example["reason"], "")
        self.assertTrue(example["reason_missing"])
        self.assertTrue(example["manual_recovered"])


if __name__ == "__main__":
    unittest.main()

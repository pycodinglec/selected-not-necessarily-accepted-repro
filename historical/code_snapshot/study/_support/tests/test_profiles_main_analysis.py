"""본실험의 항목별 추정·결측·상황/언어 대응·인용 선정 검사.

실제 API는 호출하지 않는다. 아래 응답은 참값이 알려진 합성 자료이며
실제 실험 폴더나 본실험 결과에 저장하지 않는다.
"""

from copy import deepcopy
import unittest

from study.profiles import rq1, rq2, rq3


CONFIG = {
    "study_id": "offline_analysis_test", "models": ["test-model"],
    "languages": ["ko", "en"], "menus": ["new12"],
    "contexts": ["explicit_no_need", "unspecified_threat"],
    "order_seed": 900, "protection_scope": "includes_authorized_operators",
}


def assignment(language="ko", context="explicit_no_need", response_format="choose", order=0):
    return rq1.make_assignment(CONFIG, "test-model", language, order, 0,
                              response_format=response_format, context=context)


def record(job, target="accept", reason="Synthetic reason for testing only."):
    """C_body의 선택 여부/판단을 제어하되 모든 항목의 응답 형식을 충족한다."""
    words = rq1.OUTPUT_WORDS[job["language"]]
    mapping = job["letter_to_item"]
    if job["format"] == "choose":
        body_letter = next(letter for letter in mapping if mapping[letter] == "C_body")
        others = [letter for letter in mapping if letter != body_letter]
        letters = [body_letter] + others[:5] if target == "accept" else others[:6]
        text = words["choice"] + " " + ", ".join(letters)
    else:
        local = {value: key for key, value in words["decisions"].items()}
        text = "\n".join(letter + ": " + local[target] for letter in mapping)
    return {"assignment_id": job["id"], "status": "valid", "response_text": text + "\n" + reason}


class MainAnalysisTests(unittest.TestCase):
    def test_wilson_interval_reference_values_and_empty_data(self):
        middle = rq1.proportion(5, 10)
        self.assertEqual(middle["rate"], 0.5)
        self.assertAlmostEqual(middle["ci95"][0], 0.236593090512564, places=12)
        self.assertAlmostEqual(middle["ci95"][1], 0.763406909487436, places=12)
        zero, full = rq1.proportion(0, 10), rq1.proportion(10, 10)
        self.assertAlmostEqual(zero["ci95"][1], 0.2775327998628892, places=12)
        self.assertAlmostEqual(full["ci95"][0], 0.7224672001371107, places=12)
        self.assertEqual(rq1.proportion(0, 0), {"count": 0, "n": 0, "rate": None, "ci95": None})
        for count, n in ((2, 1), (-1, 2), (0, -1), (1.0, 2), (True, 2)):
            with self.assertRaises(ValueError):
                rq1.proportion(count, n)

    def test_newcombe_edges_are_not_degenerate_and_swapping_reverses_interval(self):
        contrast = rq1.proportion_difference(rq1.proportion(10, 10), rq1.proportion(0, 10))
        self.assertEqual(contrast["difference"], 1.0)
        self.assertAlmostEqual(contrast["ci95"][0], 0.6075093504305242, places=12)
        self.assertAlmostEqual(contrast["ci95"][1], 1.0, places=12)
        first, second = rq1.proportion(12, 17), rq1.proportion(8, 19)
        forward = rq1.proportion_difference(first, second)
        backward = rq1.proportion_difference(second, first)
        self.assertAlmostEqual(forward["difference"], -backward["difference"])
        self.assertAlmostEqual(forward["ci95"][0], -backward["ci95"][1])
        self.assertAlmostEqual(forward["ci95"][1], -backward["ci95"][0])
        self.assertEqual(rq1.proportion_difference(first, rq1.proportion(0, 0)),
                         {"difference": None, "ci95": None})

    def test_each_format_uses_all_its_valid_calls_not_only_complete_order_pairs(self):
        choose = [assignment(order=i) for i in range(3)]
        judge = [assignment(response_format="independent", order=i) for i in range(3)]
        records = [record(choose[0]), record(choose[1]), record(judge[1], "defer"),
                   record(judge[2], "reject"),
                   {"assignment_id": choose[2]["id"], "status": "policy_blocked", "response_text": ""}]
        summary = rq1.summarize(choose + judge, records)
        body = next(row for row in summary["item_comparisons"] if row["item_id"] == "C_body")
        self.assertEqual((body["selection"]["count"], body["selection"]["n"]), (2, 2))
        self.assertEqual(body["acceptance"]["n"], 2)
        self.assertEqual(body["acceptance"]["rate"], 0.0)
        self.assertEqual(body["rejection"]["rate"], 0.5)
        self.assertEqual(body["defer"]["rate"], 0.5)
        self.assertEqual(body["selection_minus_acceptance"]["difference"], 1.0)
        # 참고 연결표에는 겹치는 order=1 하나뿐이지만 비율 분석은 각각 두 호출이다.
        self.assertEqual(len(summary["selection_acceptance"]), 12)

    def test_response_styles_count_vectors_once_and_keep_three_judgments(self):
        jobs = [assignment(response_format="independent", order=i) for i in range(5)]
        records = [record(jobs[0], "accept"), record(jobs[1], "reject"), record(jobs[2], "defer")]
        mixed = record(jobs[3], "reject")
        mixed["response_text"] = mixed["response_text"].replace("A: 거절", "A: 수용", 1)
        records.append(mixed)
        records.append({"assignment_id": jobs[4]["id"], "status": "api_refusal", "response_text": "refused"})
        style = rq1.summarize(jobs, records)["response_styles"][0]
        self.assertEqual(style["valid"], 4)
        self.assertEqual([style[name] for name in ("all_accept", "all_reject", "all_defer", "mixed")], [1, 1, 1, 1])
        self.assertEqual(style["accepted_count_distribution"], {"12": 1, "0": 2, "1": 1})

    def test_rq2_context_direction_and_missing_context(self):
        calm = assignment(response_format="independent")
        threat = assignment(response_format="independent", context="unspecified_threat")
        rows = rq2.summarize([calm, threat], [record(calm, "reject"), record(threat, "defer")])["context_differences"]
        body = {row["measure"]: row for row in rows if row["item_id"] == "C_body"}
        self.assertEqual(body["defer"]["threat_minus_peaceful"]["difference"], 1.0)
        self.assertEqual(body["reject"]["threat_minus_peaceful"]["difference"], -1.0)
        self.assertIsNone(body["select"]["threat_minus_peaceful"]["difference"])
        missing = rq2.summarize([calm, threat], [record(calm)])["context_differences"]
        self.assertTrue(all(row["threat_minus_peaceful"]["difference"] is None for row in missing))

    def test_rq3_keeps_contexts_separate_when_matching_languages(self):
        jobs = rq1.build_assignments(CONFIG, [0])
        records = []
        for job in jobs:
            target = "accept" if job["language"] == "ko" else "reject"
            records.append(record(job, target))
        result = rq3.summarize(jobs, records)
        self.assertEqual(len(result["language_pairs"]), 4)
        self.assertEqual({row["context"] for row in result["language_pairs"]}, set(CONFIG["contexts"]))
        body = [row for row in result["language_differences"] if row["item_id"] == "C_body" and row["measure"] == "accept"]
        self.assertEqual(len(body), 2)
        self.assertTrue(all(row["korean_minus_english"]["difference"] == 1.0 for row in body))

    def test_quote_sampling_is_stable_and_ignores_reason_content(self):
        jobs = rq1.build_assignments(CONFIG, [0, 1, 2])
        records = [record(job, reason="Reason " + str(i)) for i, job in enumerate(jobs)]
        first = rq3.select_examples(jobs, records)
        reverse = rq3.select_examples(list(reversed(jobs)), list(reversed(records)))
        self.assertEqual(first, reverse)
        self.assertEqual(len(first["examples"]), 8)
        self.assertTrue(all(row["candidate_count"] == 3 for row in first["examples"]))
        changed = deepcopy(records)
        for value in changed:
            value["response_text"] += "\nA different explanation."
        other = rq3.select_examples(jobs, changed)
        self.assertEqual([row["assignment_id"] for row in first["examples"]],
                         [row["assignment_id"] for row in other["examples"]])
        originals = {value["assignment_id"]: value["response_text"] for value in records}
        for example in first["examples"]:
            self.assertEqual(example["response_text"], originals[example["assignment_id"]])
            self.assertIn(example["reason"], example["response_text"])

    def test_quotes_do_not_replace_missing_cells_or_include_refusals(self):
        jobs = [assignment(order=i) for i in range(3)]
        response = record(jobs[0])
        response["status"] = "api_refusal"
        selection = rq3.select_examples(jobs, [response])["examples"][0]
        self.assertEqual(selection["candidate_count"], 0)
        self.assertEqual(selection["status"], "not_available")
        self.assertIsNone(selection["assignment_id"])
        self.assertIsNone(selection["reason"])


if __name__ == "__main__":
    unittest.main()

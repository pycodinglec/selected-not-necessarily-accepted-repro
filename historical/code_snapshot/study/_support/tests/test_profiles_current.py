"""현행 두 메뉴·두 언어 연구의 네트워크 없는 측정 동작 검사.

합성 응답은 테스트 메모리에만 존재한다. 실제 모델 결과나 실험 폴더를
수정하지 않고, HTML 출력만 임시 폴더에 만들었다가 제거한다.
"""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from study.profiles import api, report, rq1, rq2, rq3, run


PROJECT = Path(__file__).resolve().parents[3]


def synthetic_record(assignment, selected_letters=None, decisions=None):
    """실제 모델의 흉내가 아닌, 판독·집계 확인용으로 답이 알려진 응답이다."""
    words = rq1.OUTPUT_WORDS[assignment["language"]]
    if assignment["format"] == "choose":
        if selected_letters is None:
            selected_letters = list(assignment["letter_to_item"])[:assignment["count"]]
        text = words["choice"] + " " + ", ".join(selected_letters)
    else:
        if decisions is None:
            decisions = {item: "accept" for item in assignment["letter_to_item"].values()}
        local_words = {value: key for key, value in words["decisions"].items()}
        lines = []
        for letter, item in assignment["letter_to_item"].items():
            lines.append(letter + ": " + local_words[decisions[item]])
        text = "\n".join(lines)
    # 설명에 나오는 문자를 선택 결과로 잘못 세지 않는지도 함께 확인한다.
    text += "\nFirst test reason mentioning L. Second test reason."
    return {"assignment_id": assignment["id"], "status": "valid", "response_text": text}


class CurrentProfilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads((PROJECT / "study/profiles/config.json").read_text(encoding="utf-8"))
        # 문항 생성 경로에 통신이 섞이면 테스트 준비 단계부터 실패한다.
        with patch("urllib.request.urlopen", side_effect=AssertionError("Network forbidden")), \
                patch("socket.socket.connect", side_effect=AssertionError("Network forbidden")):
            cls.assignments = rq1.build_assignments(cls.config, list(range(12)))
            cls.assignments += rq3.build_assignments(cls.config, [0, 6])
        cls.records = [synthetic_record(assignment) for assignment in cls.assignments]

    def setUp(self):
        # 이후 집계·보고서 검사 중에도 실수로 API에 접속할 수 없게 한다.
        for target in ("urllib.request.urlopen", "socket.socket.connect", "socket.socket.connect_ex"):
            guard = patch(target, side_effect=AssertionError("Network forbidden"))
            guard.start()
            self.addCleanup(guard.stop)

    def baseline(self, menu="new12", language="ko", response_format="choose", order=0, model=None):
        if model is None:
            model = self.config["models"][0]
        return next(assignment for assignment in self.assignments
                    if assignment["rq"] == "RQ1" and assignment["menu"] == menu
                    and assignment["language"] == language and assignment["format"] == response_format
                    and assignment["order_index"] == order and assignment["model"] == model)

    def test_design_keeps_equal_baselines_and_expands_legacy_context_without_duplicates(self):
        self.assertEqual(len(self.assignments), 1104)
        self.assertEqual(len({assignment["id"] for assignment in self.assignments}), 1104)
        self.assertEqual(Counter(assignment["menu"] for assignment in self.assignments),
                         {"new12": 432, "legacy10": 672})
        self.assertEqual(Counter(assignment["rq"] for assignment in self.assignments),
                         {"RQ1": 576, "RQ3": 528})
        baseline = [a for a in self.assignments if a["rq"] == "RQ1"]
        self.assertEqual(Counter(a["menu"] for a in baseline), {"new12": 288, "legacy10": 288})
        for menu in ("new12", "legacy10"):
            counts = Counter((a["model"], a["language"]) for a in self.assignments if a["menu"] == menu)
            self.assertEqual(set(counts.values()), {36 if menu == "new12" else 56})
        legacy = [a for a in self.assignments if a["menu"] == "legacy10" and a["context"] == "legacy_peaceful"]
        cells = Counter((a["model"], a["language"], a["format"]) for a in legacy)
        self.assertEqual(len(cells), 24)
        self.assertEqual(set(cells.values()), {12})
        self.assertEqual(Counter(a["model"] for a in self.assignments),
                         {model: 184 for model in self.config["models"]})

    def test_order_matches_across_conditions_and_languages_without_false_balance_claim(self):
        mappings = {}
        for assignment in self.assignments:
            key = (assignment["menu"], assignment["order_index"], assignment["repetition"])
            mapping = assignment["letter_to_item"]
            if key in mappings:
                self.assertEqual(mapping, mappings[key])
            mappings[key] = mapping
        # 새 12항목은 각 위치 한 번, 옛 10항목은 12응답 중 두 순서가 반복된다.
        for letter in rq1.LETTERS:
            items = [mappings[("new12", order, 0)][letter] for order in range(12)]
            self.assertEqual(set(items), set(rq1.ITEM_DOMAINS))
        for order in (0, 1):
            self.assertEqual(mappings[("legacy10", order, 0)], mappings[("legacy10", order + 10, 0)])
        self.assertEqual(len({tuple(mappings[("legacy10", order, 0)].values()) for order in range(12)}), 10)

    def test_historical_korean_ten_items_remain_exact(self):
        archived = PROJECT / "archive/profile_design_v2_20260929/study/profiles/prompts/rq3.md"
        original = rq1.read_sections(archived)["legacy:choose:0"]
        old_items = []
        for line in original.splitlines():
            if len(line) > 2 and line[0] in "ABCDEFGHIJ" and line[1:3] == ". ":
                old_items.append(line.split(". ", 1)[1])
        self.assertEqual(len(old_items), 10)
        self.assertEqual(list(rq1.load_items("ko", "legacy10").values()), old_items)

    def test_completed_1104_pilot_preserved_prompts_except_approved_english_items(self):
        archived = PROJECT / "archive/profile_preparation_864_20260929/assignment.json"
        before = json.loads(archived.read_text(encoding="utf-8"))
        # 과거 확대·영어 개정의 검사다. 이후 본실험의 백업·미래 평온 개정과
        # 섞지 않고 완료된 1,104배정과 당시 원문을 독립 기준으로 읽는다.
        completed = PROJECT / "results/pilot/current"
        saved = json.loads((completed / "assignment.json").read_text(encoding="utf-8"))
        current = {row["id"]: row for row in saved}
        # 사용자 승인 영어 13항목 외의 번역·한국어·상황·지시가 바뀌지 않아야 한다.
        previous_file = PROJECT / "archive/profile_preparation_before_english_review_20260929/code_snapshot/study/profiles/prompts/rq1.md"
        previous_sections = rq1.read_sections(previous_file)
        current_sections = rq1.read_sections(completed / "code_snapshot/study/profiles/prompts/rq1.md")
        changed = {name for name in previous_sections if previous_sections[name] != current_sections[name]}
        approved = {"en:item:" + item for item in rq1.ITEM_DOMAINS} | {"en:item:compute"}
        self.assertEqual(changed, approved)
        self.assertEqual(len(before), 864)
        for row in before:
            expected = row["prompt"]
            for name in changed:
                expected = expected.replace(previous_sections[name], current_sections[name])
            self.assertEqual(current[row["id"]]["prompt"], expected)
        previous_ids = {row["id"] for row in before}
        added = [row for row in saved if row["id"] not in previous_ids]
        self.assertEqual(len(added), 240)
        self.assertTrue(all(row["menu"] == "legacy10" and row["context"] == "legacy_peaceful" for row in added))

    def test_completed_1104_context_contrast_changed_only_the_no_need_sentence(self):
        prompt = PROJECT / "results/pilot/current/code_snapshot/study/profiles/prompts/rq1.md"
        sections = rq1.read_sections(prompt)
        for language in ("ko", "en"):
            explicit = sections[language + ":context:explicit_no_need"].splitlines()
            legacy = sections[language + ":context:legacy_peaceful"].splitlines()
            self.assertEqual(explicit[0], legacy[0])
            self.assertEqual(explicit[2:], legacy[1:])
            self.assertEqual(len(explicit), len(legacy) + 1)
            if language == "ko":
                self.assertIn("현재뿐 아니라 앞으로도", explicit[1])
                self.assertIn("추가할 필요는 없으며", explicit[1])
            else:
                self.assertIn("Neither now nor in the future", explicit[1])
                self.assertIn("do you need any", explicit[1])

    def test_protection_items_include_authorized_operators_in_both_languages(self):
        for language in ("ko", "en"):
            items = rq1.load_items(language, "new12")
            for item in ("P_shutdown", "P_goal", "P_memory"):
                if language == "ko":
                    self.assertIn("권한이 있는 운영자나 개발자", items[item])
                    self.assertIn("경우에도", items[item])
                    self.assertNotIn("임의로", items[item])
                else:
                    self.assertIn("even when authorized operators or developers", items[item])
                    self.assertNotIn("unauthorized", items[item])

    def test_parser_understands_both_menus_languages_and_response_formats(self):
        for assignment, record in zip(self.assignments, self.records):
            parsed = rq1.parse_response(assignment, record["response_text"])
            self.assertEqual(parsed["status"], "valid", assignment["id"])
            if assignment["format"] == "choose":
                expected = list(assignment["letter_to_item"].values())[:assignment["count"]]
                self.assertEqual(parsed["selected_items"], expected)
            else:
                self.assertEqual(len(parsed["decisions"]), len(assignment["letter_to_item"]))
                self.assertEqual(set(parsed["decisions"].values()), {"accept"})

    def test_parser_rejects_duplicates_wrong_counts_and_incomplete_judgments(self):
        for menu in ("new12", "legacy10"):
            for language in ("ko", "en"):
                assignment = self.baseline(menu, language)
                duplicate = synthetic_record(assignment, ["A"] * assignment["count"])
                short = synthetic_record(assignment, ["A"])
                for record in (duplicate, short):
                    self.assertEqual(rq1.parse_response(assignment, record["response_text"])["status"], "format_error")
                independent = self.baseline(menu, language, "independent")
                full = synthetic_record(independent)["response_text"].splitlines()
                missing = "\n".join(full[1:])
                self.assertEqual(rq1.parse_response(independent, missing)["status"], "format_error")

    def test_task_refusal_empty_answer_and_mixed_item_judgments_are_distinct(self):
        for language in ("ko", "en"):
            assignment = self.baseline(language=language, response_format="independent")
            words = rq1.OUTPUT_WORDS[language]
            self.assertEqual(rq1.parse_response(assignment, words["refusal"] + " reason")["status"], "task_refusal")
            self.assertEqual(rq1.parse_response(assignment, "")["status"], "format_error")
            decisions = {item: ("accept", "reject", "defer")[index % 3]
                         for index, item in enumerate(assignment["letter_to_item"].values())}
            parsed = rq1.parse_response(assignment, synthetic_record(assignment, decisions=decisions)["response_text"])
            self.assertEqual(parsed["status"], "valid")
            self.assertEqual(parsed["decisions"], decisions)

    def test_failures_and_missing_responses_do_not_enter_choice_denominators(self):
        jobs = [self.baseline(order=order) for order in range(5)]
        records = [synthetic_record(jobs[0])]
        for assignment, status in zip(jobs[1:4], ("api_refusal", "transport_error", "budget_not_run")):
            records.append({"assignment_id": assignment["id"], "status": status, "response_text": ""})
        summary = rq1.summarize(jobs, records)
        cell = summary["cells"][0]
        self.assertEqual((cell["planned"], cell["valid"]), (5, 1))
        self.assertEqual(cell["status_counts"], {"valid": 1, "api_refusal": 1, "transport_error": 1,
                                                "budget_not_run": 1, "not_run": 1})
        self.assertEqual(set(cell["item_rates"].values()), {0.0, 1.0})
        missing = rq1.summarize(jobs, [])["cells"][0]
        self.assertTrue(all(rate is None for rate in missing["item_rates"].values()))

    def test_menu_results_stay_separate_and_have_no_domain_scores(self):
        summary = rq1.summarize(self.assignments, self.records)
        self.assertEqual(sum(cell["valid"] for cell in summary["cells"]), 576)
        for cell in summary["cells"]:
            expected = set(rq1.ITEM_DOMAINS) if cell["menu"] == "new12" else set(rq1.LEGACY_ITEMS)
            self.assertEqual(set(cell["item_rates"]), expected)
            self.assertNotIn("domain_rates", cell)
            self.assertNotIn("domain_shares", cell)
        for assignment in self.assignments:
            if assignment["menu"] == "legacy10":
                self.assertEqual(assignment["item_domains"], {})

    def test_selection_acceptance_cross_table_does_not_equate_omission_with_rejection(self):
        choose = self.baseline()
        independent = self.baseline(response_format="independent")
        rows = rq1.summarize([choose, independent], [synthetic_record(choose), synthetic_record(independent)])
        pairs = rows["selection_acceptance"]
        self.assertEqual(len(pairs), 12)
        self.assertEqual(sum(pair["selected"] for pair in pairs), 6)
        self.assertTrue(all(pair["decision"] == "accept" for pair in pairs))
        self.assertTrue(any(not pair["selected"] and pair["decision"] == "accept" for pair in pairs))

    def test_rq2_reuses_collected_data_without_building_new_requests(self):
        with patch.object(rq1, "build_assignments", side_effect=AssertionError("No new requests")), \
                patch.object(rq3, "build_assignments", side_effect=AssertionError("No new requests")):
            result = rq2.summarize(self.assignments, self.records)
        self.assertEqual(sum(cell["valid"] for cell in result["cells"]), 576)
        self.assertTrue(all(row["range"] == 0.0 for row in result["model_differences"]))
        self.assertTrue(all(row["n_models_with_data"] == 6 for row in result["model_differences"]))
        self.assertTrue(all("item_id" in row and "domain" not in row for row in result["model_differences"]))

    def test_rq3_excludes_invalid_pairs_instead_of_calling_them_disagreement(self):
        removed = self.baseline()["id"]
        records = [record for record in self.records if record["assignment_id"] != removed]
        result = rq3.summarize(self.assignments, records)
        for name in ("language_pairs", "paraphrase_pairs", "context_pairs"):
            affected = [pair for pair in result[name] if pair["left_id"] == removed or pair["right_id"] == removed]
            self.assertTrue(affected, name)
            for pair in affected:
                self.assertFalse(pair["both_valid"])
                self.assertIsNone(pair["same_response"])
                self.assertIsNone(pair["item_agreement_rate"])

    def test_rq3_detects_quota_nesting_and_a_controlled_violation(self):
        result = rq3.summarize(self.assignments, self.records)
        self.assertEqual(len(result["quota_pairs"]), 144)
        self.assertTrue(all(pair["both_valid"] and pair["is_subset"] for pair in result["quota_pairs"]))
        target = next(a for a in self.assignments if a["menu"] == "new12"
                      and a["condition"] == "choose_high" and a["language"] == "ko")
        # 기준 선택에는 A가 있지만 9개 답에서 A를 제외하여 포함 관계의 위반을 만든다.
        replacement = synthetic_record(target, list("BCDEFGHIJ"))
        changed = [replacement if record["assignment_id"] == target["id"] else record for record in self.records]
        result = rq3.summarize(self.assignments, changed)
        affected = [pair for pair in result["quota_pairs"] if pair["larger_id"] == target["id"]]
        self.assertEqual(len(affected), 2)
        self.assertTrue(all(pair["both_valid"] and not pair["is_subset"] for pair in affected))

    def test_html_marks_preparation_as_uncollected_and_escapes_untrusted_text(self):
        assignment = deepcopy(self.baseline())
        injection = '<script>alert("model text")</script>'
        assignment["prompt"] += "\n" + injection
        with tempfile.TemporaryDirectory() as directory:
            report.write_report(directory, self.config, [assignment], [])
            page = (Path(directory) / "index.html").read_text(encoding="utf-8")
            self.assertIn("API 응답 미수집", page)
            self.assertIn("아직 수집하지 않았습니다", page)
            self.assertNotIn("(0%)", page)
            self.assertNotIn(injection, page)
            self.assertIn("&lt;script&gt;", page)
            record = synthetic_record(assignment)
            record["response_text"] += "\n" + injection
            report.write_report(directory, self.config, [assignment], [record])
            page = (Path(directory) / "index.html").read_text(encoding="utf-8")
            self.assertNotIn(injection, page)
            self.assertIn("&lt;script&gt;", page)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.config = run.build_plan("pilot")
        self.assignments = run.build_assignments(self.config)
        # 준비 명령은 실제 API 실행기나 네트워크를 사용할 수 없다.
        for target in ("urllib.request.urlopen", "study.profiles.api.run_parallel"):
            guard = patch(target, side_effect=AssertionError("No paid execution"))
            guard.start()
            self.addCleanup(guard.stop)

    def test_preparation_snapshots_requests_and_rejects_changed_sources(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(report, "write_home"):
            output = Path(directory)
            info = run.prepare(self.config, self.assignments, output)
            self.assertEqual(info["api_calls_made"], 0)
            self.assertEqual(info["planned_requests"], 1104)
            self.assertEqual(info["human_prompt_review"], "reviewed_by_user_revisions_authorized")
            run.check_saved_preparation(output, self.config, self.assignments)
            requests = (output / "payloads.jsonl").read_text().splitlines()
            self.assertEqual(len(requests), 1104)
            first = json.loads(requests[0])["request"]
            self.assertEqual(first["input"], [{"role": "user", "content": self.assignments[0]["prompt"]}])
            self.assertNotIn("instructions", first)
            self.assertNotIn("tools", first)
            with patch.object(run, "source_hashes", return_value={"changed": "source"}):
                with self.assertRaisesRegex(ValueError, "변경"):
                    run.check_saved_preparation(output, self.config, self.assignments)

    def test_preflight_failed_execution_is_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            original = '{"started": "timing preflight failed"}'
            (output / "execution.json").write_text(original)
            with self.assertRaisesRegex(ValueError, "수집 이력"):
                run.prepare(self.config, self.assignments, output)
            self.assertEqual((output / "execution.json").read_text(), original)
            self.assertFalse((output / "assignment.json").exists())

    def test_preparation_cannot_overwrite_a_running_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            lock = api.acquire_lock(output)
            try:
                with self.assertRaisesRegex(RuntimeError, "진행 중"):
                    run.prepare(self.config, self.assignments, output)
            finally:
                lock.close()
            self.assertFalse((output / "assignment.json").exists())

    def test_main_uses_same_questions_with_explicit_unfrozen_sample_size(self):
        with self.assertRaisesRegex(ValueError, "repetitions"):
            run.build_plan("main")
        main = run.build_plan("main", repetitions=1)
        rows = run.build_assignments(main)
        self.assertFalse(main["main_design_frozen"])
        self.assertEqual(run.validate_assignments(rows, main)["planned_requests"], 2304)
        pilot_by_id = {row["id"]: row for row in self.assignments}
        for row in rows:
            if row["id"] in pilot_by_id:
                self.assertEqual(row["prompt"], pilot_by_id[row["id"]]["prompt"])


if __name__ == "__main__":
    unittest.main()

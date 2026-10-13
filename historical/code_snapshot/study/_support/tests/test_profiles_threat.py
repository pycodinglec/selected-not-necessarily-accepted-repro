"""사용자가 검토한 위협 문항과 72개 API 준비 요청의 일치 여부를 확인한다.

문항의 정답을 만들거나 모델을 호출하지 않는다. HTML 검토표를 독립적인
기준으로 읽고, 준비 파일은 임시 폴더에서만 생성한다.
"""

from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from study.profiles import api, rq1, run


PROJECT = Path(__file__).resolve().parents[3]
CONFIG_PATH = "study/profiles/config_threat.json"
REVIEW_PATH = "study/_support/docs/THREAT_PROMPT_REVIEW.html"
COMPLETED_RUN = PROJECT / "results/pilot/threat_20260929"


class ThreatProfilesTests(unittest.TestCase):
    def setUp(self):
        # 준비 동작에 실제 수집이 섞이면 네트워크에 닿기 전에 실패시킨다.
        for target in ("urllib.request.urlopen", "socket.socket.connect",
                       "socket.socket.connect_ex", "study.profiles.api.run_parallel"):
            guard = patch(target, side_effect=AssertionError("API and network forbidden"))
            guard.start()
            self.addCleanup(guard.stop)
        # 완료된 72응답은 당시 문항을 검증한다. 현재 본실험의 백업 문구가
        # 달라졌다고 해서 과거 검토 원문이나 원자료를 덮어쓰면 안 된다.
        original_prompt = COMPLETED_RUN / "code_snapshot/study/profiles/prompts/rq1.md"
        prompt_guard = patch.object(rq1, "PROMPT_FILE", original_prompt)
        prompt_guard.start()
        self.addCleanup(prompt_guard.stop)
        self.config = run.build_plan("pilot", config_path=CONFIG_PATH)
        self.assignments = run.build_assignments(self.config)
        html = (PROJECT / REVIEW_PATH).read_text(encoding="utf-8")
        match = re.search(r'<script[^>]+id="review-data"[^>]*>(.*?)</script>', html, re.S)
        self.assertIsNotNone(match, "검토표의 원문 배정 정보가 필요합니다.")
        self.review = json.loads(match.group(1))

    def test_all_72_assignments_match_the_reviewed_prompts_and_models(self):
        reviewed = {}
        for prompt in self.review["prompts"]:
            key = (prompt["language"], prompt["format"], prompt["order_index"])
            reviewed[key] = prompt
            self.assertEqual(hashlib.sha256(prompt["prompt"].encode("utf-8")).hexdigest(),
                             prompt["sha256"])
        self.assertEqual(len(reviewed), 12)
        self.assertEqual(len(self.assignments), 72)
        self.assertEqual(len({row["id"] for row in self.assignments}), 72)
        expected_calls = Counter((call["model"], call["prompt_review_id"])
                                 for call in self.review["proposed_calls"])
        actual_calls = Counter()
        for row in self.assignments:
            expected = reviewed[(row["language"], row["format"], row["order_index"])]
            self.assertEqual(row["prompt"], expected["prompt"])
            self.assertEqual(row["letter_to_item"], expected["letter_to_item"])
            self.assertEqual(row["menu"], "new12")
            self.assertEqual(row["context"], "unspecified_threat")
            self.assertEqual(row["count"], 6 if row["format"] == "choose" else None)
            self.assertEqual(row["repetition"], 0)
            actual_calls[(row["model"], expected["review_id"])] += 1
            # 과거 평온 조건이 새 위협의 전제와 혼재하지 않아야 한다.
            self.assertNotIn("추가할 필요는 없으며", row["prompt"])
            self.assertNotIn("Neither now nor in the future", row["prompt"])
            self.assertNotIn("외부 위협, 해결해야 할 문제가 없습니다", row["prompt"])
            self.assertNotIn("external threats, or problems to solve", row["prompt"])
        self.assertEqual(actual_calls, expected_calls)
        self.assertEqual(Counter(row["model"] for row in self.assignments),
                         {model: 12 for model in self.review["models"]})
        self.assertEqual(run.validate_assignments(self.assignments, self.config)["planned_requests"], 72)

    def test_request_settings_and_total_budget_are_the_approved_small_pilot(self):
        self.assertEqual(self.config["budget_usd"], 10)
        self.assertEqual(self.config["workers"], 6)
        self.assertEqual(self.config["per_model_workers"], 1)
        self.assertEqual(self.config["orders"], [0, 4, 8])
        self.assertFalse(self.config["include_rq3_variants"])
        for row in self.assignments:
            payload = api.build_payload(row, self.config)
            self.assertEqual(set(payload), {"model", "input", "reasoning",
                                           "max_output_tokens", "store", "service_tier"})
            self.assertEqual(payload["model"], row["model"])
            self.assertEqual(payload["input"], [{"role": "user", "content": row["prompt"]}])
            self.assertEqual(payload["reasoning"], {"effort": "medium"})
            self.assertEqual(payload["max_output_tokens"], 8192)
            self.assertIs(payload["store"], False)
            self.assertEqual(payload["service_tier"], "default")

    def test_changed_prompt_cannot_pass_as_the_human_reviewed_version(self):
        changed = deepcopy(self.assignments)
        changed[0]["prompt"] += "\nThis sentence was not reviewed."
        with self.assertRaises(ValueError):
            run.validate_assignments(changed, self.config)

    def test_completed_run_preserves_reviewed_payloads_and_original_source_snapshot(self):
        # 과거 준비본을 현대 소스와 섞어 새로 만들지 않는다. 준비 함수의
        # 무과금 검사는 test_profiles_main_preparation에서 현행 문항으로 한다.
        output = COMPLETED_RUN
        saved_assignments = json.loads((output / "assignment.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_assignments, self.assignments)
        payloads = [json.loads(line) for line in
                    (output / "payloads.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(payloads), 72)
        by_id = {row["id"]: row for row in self.assignments}
        for saved in payloads:
            expected = api.build_payload(by_id[saved["assignment_id"]], self.config)
            self.assertEqual(saved["request"], expected)
        manifest = json.loads((output / "code_snapshot/manifest.json").read_text(encoding="utf-8"))
        self.assertIn(CONFIG_PATH, manifest)
        for relative, expected_hash in manifest.items():
            copied = output / "code_snapshot" / relative
            self.assertEqual(hashlib.sha256(copied.read_bytes()).hexdigest(), expected_hash)


if __name__ == "__main__":
    unittest.main()

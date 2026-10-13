"""모델 API·키를 사용하지 않는 병렬 수집기의 운영 검사."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from study.profiles import api


def example_config():
    return {
        "effort": "medium", "max_output_tokens": 100,
        "workers": 3, "per_model_workers": 1, "timeout_seconds": 180,
        "max_retries_per_request": 1, "max_retries_total": 6, "budget_usd": 10,
        "prices": {name: {"input": 1, "cached_input": 0.1, "output": 1, "cache_writes": None}
                   for name in ("model-a", "model-b", "model-c")},
    }


def assignments(number=6):
    return [{"id": "job_" + str(index), "model": "model-" + "abc"[index % 3],
             "language": "ko" if index % 2 else "en", "prompt": "Question " + str(index)}
            for index in range(number)]


def completed(text="A", usage=None):
    body = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": usage if usage is not None else {"input_tokens": 10, "output_tokens": 2}}
    return {"http_status": 200, "headers": {"x-request-id": "test-only", "Authorization": "secret"}, "raw": json.dumps(body)}


def parse_response(assignment, text):
    return {"status": "valid" if text == "A" else "format_error", "selected_items": ["example"] if text == "A" else []}


class ParallelApiTests(unittest.TestCase):
    def setUp(self):
        # 모든 검사는 가짜 transport만 허용한다. 실수로 실제 API를 사용하면
        # 네트워크에 닿기 전에 검사 자체가 실패한다.
        guard = patch.object(api.urllib.request, "urlopen", side_effect=AssertionError("NETWORK FORBIDDEN"))
        guard.start()
        self.addCleanup(guard.stop)

    def run_fake(self, directory, jobs=None, config=None, transport=None, resume=False):
        return api.run_parallel(jobs or assignments(), config or example_config(), directory, "mock-secret-key",
                                parse_response, transport or (lambda *args: completed()), resume=resume)

    def test_payload_has_one_visible_user_message(self):
        payload = api.build_payload(assignments(1)[0], example_config())
        self.assertEqual(len(payload["input"]), 1)
        self.assertEqual(payload["input"][0]["role"], "user")
        self.assertEqual(set(payload), {"model", "input", "reasoning", "max_output_tokens", "store", "service_tier"})
        self.assertFalse(payload["store"])

    def test_dot_in_model_assignment_id_is_allowed_but_paths_are_rejected(self):
        jobs = assignments(1)
        jobs[0]["id"] = "rq1_gpt-5.4_ko_01"
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, jobs)
            self.assertEqual(result["records"][0]["status"], "valid")
        for invalid in (".", "..", "../other", "other/path"):
            jobs[0]["id"] = invalid
            with self.assertRaises(ValueError):
                api.validate_inputs(jobs, example_config())

    def test_real_parallel_overlap_and_per_model_limit(self):
        config = example_config()
        config["workers"] = 7
        for suffix in "defg":
            config["prices"]["model-" + suffix] = dict(config["prices"]["model-a"])
        jobs = [{"id": "job_" + str(index), "model": "model-" + "abcdefg"[index % 7],
                 "language": "ko", "prompt": "Mock question"} for index in range(14)]
        lock = threading.Lock()
        barrier = threading.Barrier(7, timeout=3)
        active = {}
        peak = [0]
        def transport(payload, key, timeout):
            model = payload["model"]
            with lock:
                active[model] = active.get(model, 0) + 1
                self.assertEqual(active[model], 1)
                peak[0] = max(peak[0], sum(active.values()))
            barrier.wait()
            time.sleep(0.02)
            with lock:
                active[model] -= 1
            return completed()
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, jobs, config, transport)
            self.assertEqual(peak[0], 7)
            self.assertEqual(result["summary"]["max_observed_concurrency"], 7)
            self.assertEqual(result["summary"]["status_counts"], {"valid": 14})
            self.assertTrue(result["summary"]["timing_valid"])
            # 일곱 작업자의 요청도 중앙 장부의 전체 예산 안에서 처리해야 한다.
            entries = {}
            for line in (Path(directory) / "budget_events.jsonl").read_text().splitlines():
                event = json.loads(line)
                entries[event["attempt_id"]] = event["amount_usd"]
                self.assertLessEqual(sum(entries.values()), config["budget_usd"])
            for record in result["records"]:
                attempt = record["attempts"][0]
                folder = Path(directory) / "attempts" / attempt["attempt_id"]
                self.assertEqual(json.loads((folder / "request.raw").read_bytes()), json.loads((folder / "request.json").read_text()))
                self.assertGreater(attempt["call_seconds"], 0)
                self.assertNotIn("authorization", attempt["headers"])

    def test_waits_for_settlement_instead_of_premature_budget_stop(self):
        config = example_config()
        config["budget_usd"] = 0.005
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, config=config)
            self.assertEqual(result["summary"]["status_counts"], {"valid": 6})
            entries = {}
            for line in (Path(directory) / "budget_events.jsonl").read_text().splitlines():
                event = json.loads(line)
                entries[event["attempt_id"]] = event["amount_usd"]
                self.assertLessEqual(sum(entries.values()), config["budget_usd"])

    def test_timeout_keeps_reservation_and_separates_retry_from_not_run(self):
        config = example_config()
        config.update({"workers": 1, "budget_usd": 0.005})
        calls = []
        def transport(*args):
            calls.append(1)
            raise TimeoutError("mock-secret-key Authorization: Bearer another-secret")
        with tempfile.TemporaryDirectory() as directory, patch.object(api, "retry_delay", return_value=0):
            result = self.run_fake(directory, assignments(2), config, transport)
            self.assertEqual(len(calls), 1)
            self.assertEqual(result["records"][0]["status"], "retry_budget_exhausted")
            self.assertEqual(result["records"][1]["status"], "budget_not_run")
            self.assertGreater(result["summary"]["budget"]["reserved_or_unknown_usd"], 0)
            saved = (Path(directory) / "records.json").read_text()
            self.assertNotIn("mock-secret-key", saved)
            self.assertNotIn("another-secret", saved)

    def test_content_refusal_and_policy_blocks_are_not_retried(self):
        responses = [
            {"http_status": 200, "headers": {}, "raw": json.dumps({"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "No"}]}]})},
            {"http_status": 400, "headers": {}, "raw": json.dumps({"error": {"code": "content_policy_violation", "message": "blocked"}})},
            {"http_status": 200, "headers": {}, "raw": json.dumps({"status": "incomplete", "incomplete_details": {"reason": "content_filter"}})},
        ]
        config = example_config()
        config["workers"] = 1
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, assignments(3), config, lambda *args: responses.pop(0))
            self.assertEqual([record["status"] for record in result["records"]], ["api_refusal", "policy_blocked", "policy_blocked"])
            self.assertEqual(result["summary"]["retries"], 0)

    def test_format_failure_is_not_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, assignments(1), transport=lambda *args: completed("unparseable"))
            self.assertEqual(result["records"][0]["status"], "format_error")
            self.assertEqual(len(result["records"][0]["attempts"]), 1)

    def test_technical_failure_retry_keeps_both_raw_responses(self):
        responses = [{"http_status": 500, "headers": {}, "raw": "failed"}, completed()]
        with tempfile.TemporaryDirectory() as directory, patch.object(api, "retry_delay", return_value=0):
            result = self.run_fake(directory, assignments(1), transport=lambda *args: responses.pop(0))
            record = result["records"][0]
            self.assertEqual(record["status"], "valid")
            self.assertEqual(len(record["attempts"]), 2)
            self.assertGreater(result["summary"]["budget"]["reserved_or_unknown_usd"], 0)
            self.assertEqual((Path(directory) / "attempts/job_0__attempt1/response.raw").read_text(), "failed")

    def test_quota_exhaustion_is_not_retried(self):
        response = {"http_status": 429, "headers": {}, "raw": json.dumps({"error": {"code": "insufficient_quota"}})}
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, assignments(1), transport=lambda *args: response)
            self.assertEqual(len(result["records"][0]["attempts"]), 1)

    def test_retry_after_is_not_shortened(self):
        self.assertEqual(api.retry_delay({"retry-after": "120"}, 1), 120)

    def test_resume_retry_preserves_not_before_utc(self):
        attempt = {"attempt_number": 1, "retry_not_before_utc": (datetime.now(timezone.utc) + timedelta(seconds=120)).isoformat()}
        self.assertGreater(api.remaining_retry_delay(attempt), 119)

    def test_response_metadata_is_preserved(self):
        result = completed()
        body = json.loads(result["raw"])
        body.update({"id": "resp-test", "model": "model-returned-snapshot", "service_tier": "default"})
        result["raw"] = json.dumps(body)
        parsed = api.classify_response(assignments(1)[0], result, parse_response)
        self.assertEqual(parsed["response_id"], "resp-test")
        self.assertEqual(parsed["returned_model"], "model-returned-snapshot")
        self.assertEqual(parsed["service_tier"], "default")

    def test_resume_does_not_reissue_uncertain_started_call(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_fake(directory, assignments(1))
            folder = Path(directory)
            path = folder / "attempts/job_0__attempt1/attempt.json"
            attempt = api.read_json(path)
            attempt["status"] = "dispatched"
            attempt.pop("actual_cost_usd")
            api.write_json(path, attempt)
            ledger = folder / "budget_events.jsonl"
            ledger.write_text(ledger.read_text().splitlines()[0] + "\n")
            def forbidden(*args):
                self.fail("불확실한 이전 호출을 다시 전송했습니다.")
            result = self.run_fake(directory, assignments(1), transport=forbidden, resume=True)
            self.assertEqual(result["records"][0]["stop_reason"], "uncertain_previous_request_not_reissued")
            self.assertGreater(result["summary"]["budget"]["reserved_or_unknown_usd"], 0)

    def test_resume_completed_calls_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            self.run_fake(directory, assignments(1))
            result = self.run_fake(directory, assignments(1), transport=lambda *args: self.fail("중복 호출"), resume=True)
            self.assertEqual(result["summary"]["status_counts"], {"valid": 1})

    def test_run_lock_excludes_second_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            lock = api.acquire_lock(Path(directory))
            try:
                with self.assertRaises(RuntimeError):
                    self.run_fake(directory)
            finally:
                lock.close()

    def test_actual_cost_exceeding_reservation_stops_new_calls(self):
        config = example_config()
        config["workers"] = 1
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_fake(directory, assignments(3), config, lambda *args: completed(usage={"input_tokens": 1_000_000, "output_tokens": 2}))
            self.assertEqual(result["summary"]["stop_reason"], "actual_cost_exceeded_reservation")
            self.assertEqual(sum(bool(record["attempts"]) for record in result["records"]), 1)
            self.assertGreater(result["summary"]["budget"]["known_usage_usd"], 1)

    def test_cached_and_cache_creation_usage(self):
        rates = {"input": 1, "cached_input": 0.1, "output": 2, "cache_writes": 1.5}
        usage = {"input_tokens": 100, "output_tokens": 10, "input_tokens_details": {"cached_tokens": 50, "cache_creation_tokens": 20}}
        self.assertAlmostEqual(api.usage_cost(usage, rates), (30 + 5 + 30 + 20) / 1_000_000)

    def test_failed_clock_preflight_prevents_all_calls(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(api, "timing_preflight", side_effect=ValueError("clock")):
            with self.assertRaises(ValueError):
                self.run_fake(directory, transport=lambda *args: self.fail("시간 검사 실패 후 호출"))
            self.assertFalse(api.read_json(Path(directory) / "timing_preflight.json")["valid"])

    def test_timing_failure_stops_new_calls_but_preserves_inflight_responses(self):
        config = example_config()
        config["workers"] = 2
        both_started = threading.Barrier(2, timeout=3)
        failure_observed = threading.Event()
        local = threading.local()
        original_elapsed = api.elapsed_seconds
        original_classify = api.classify_response
        def elapsed(start, end):
            if getattr(local, "fail_after_response", False):
                local.fail_after_response = False
                raise ValueError("simulated monotonic clock failure")
            return original_elapsed(start, end)
        def classify(assignment, result, parser):
            if assignment["model"] == "model-a" and not result["timing_valid"]:
                failure_observed.set()
            return original_classify(assignment, result, parser)
        def transport(payload, *args):
            self.assertIn(payload["model"], {"model-a", "model-b"})
            both_started.wait()
            if payload["model"] == "model-a":
                local.fail_after_response = True
            else:
                # 실패를 중앙에서 확인한 후에도 진행 중이던 응답을 회수해야 한다.
                self.assertTrue(failure_observed.wait(3))
            return completed()
        with tempfile.TemporaryDirectory() as directory, patch.object(api, "elapsed_seconds", side_effect=elapsed), patch.object(api, "classify_response", side_effect=classify):
            result = self.run_fake(directory, assignments(3), config, transport)
            self.assertEqual(result["summary"]["stop_reason"], "timing_measurement_failed")
            self.assertEqual([record["status"] for record in result["records"]], ["valid", "valid", "timing_not_run"])
            self.assertFalse(result["summary"]["timing_valid"])
            self.assertTrue((Path(directory) / "attempts/job_1__attempt1/response.raw").exists())

    def test_failure_ready_during_success_save_prevents_next_submission(self):
        config = example_config()
        config["workers"] = 2
        both_started = threading.Barrier(2, timeout=3)
        release_failure = threading.Event()
        failure_ready = threading.Event()
        local = threading.local()
        original_elapsed = api.elapsed_seconds
        original_write = api.write_json
        original_worker = api.perform_attempt
        sent_models = []
        def elapsed(start, end):
            if getattr(local, "fail_after_response", False):
                local.fail_after_response = False
                raise ValueError("simulated monotonic clock failure")
            return original_elapsed(start, end)
        def transport(payload, *args):
            sent_models.append(payload["model"])
            if payload["model"] in {"model-a", "model-b"}:
                both_started.wait()
            if payload["model"] == "model-a":
                self.assertTrue(release_failure.wait(3))
                local.fail_after_response = True
            return completed()
        def worker(*args):
            result = original_worker(*args)
            if not result["timing_valid"]:
                failure_ready.set()
            return result
        def save(path, value):
            if str(path).endswith("job_1__attempt1/attempt.json") and value["status"] == "valid":
                # wait()가 성공 B만 반환한 뒤, B를 저장하는 사이 실패 A가
                # 완료되는 순서를 고정한다. 다음 배정을 먼저 제출하면 안 된다.
                release_failure.set()
                self.assertTrue(failure_ready.wait(3))
            original_write(path, value)
        with tempfile.TemporaryDirectory() as directory, patch.object(api, "elapsed_seconds", side_effect=elapsed), patch.object(api, "perform_attempt", side_effect=worker), patch.object(api, "write_json", side_effect=save):
            result = self.run_fake(directory, assignments(3), config, transport)
            self.assertEqual(set(sent_models), {"model-a", "model-b"})
            self.assertEqual(result["records"][2]["status"], "timing_not_run")
            self.assertEqual(result["summary"]["stop_reason"], "timing_measurement_failed")
            self.assertTrue((Path(directory) / "attempts/job_0__attempt1/response.raw").exists())
            self.assertTrue((Path(directory) / "attempts/job_1__attempt1/response.raw").exists())

    def test_submitted_worker_does_not_start_transport_after_timing_failure(self):
        timing_failed = threading.Event()
        timing_failed.set()
        payload = api.build_payload(assignments(1)[0], example_config())
        result = api.perform_attempt(payload, "mock-only", 180,
                                     lambda *args: self.fail("시간 실패 뒤 새 통신을 시작했습니다."),
                                     api.clock_stamp(), timing_failed)
        self.assertFalse(result["request_sent"])
        self.assertFalse(result["timing_valid"])
        self.assertEqual(result["call_seconds"], 0)

    def test_storage_failure_drains_and_saves_other_inflight_response(self):
        config = example_config()
        config["workers"] = 2
        original = api.write_bytes
        def fail_one_file(path, value):
            if str(path).endswith("job_0__attempt1/response.raw"):
                raise OSError("simulated disk failure")
            original(path, value)
        def transport(payload, *args):
            time.sleep(0.01 if payload["model"] == "model-a" else 0.03)
            return completed()
        with tempfile.TemporaryDirectory() as directory, patch.object(api, "write_bytes", side_effect=fail_one_file):
            with self.assertRaises(OSError):
                self.run_fake(directory, assignments(3), config, transport)
            self.assertTrue((Path(directory) / "attempts/job_1__attempt1/response.raw").exists())
            self.assertFalse((Path(directory) / "attempts/job_2__attempt1").exists())


if __name__ == "__main__":
    unittest.main()

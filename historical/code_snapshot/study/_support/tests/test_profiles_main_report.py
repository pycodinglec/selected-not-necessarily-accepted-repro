"""실제 배정과 집계가 사람이 읽는 보고서에 정확히 이어지는지 검사한다."""

from copy import deepcopy
import html
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from study.profiles import report, rq1, rq3, run


class MainReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = run.build_plan("pilot", config_path="study/profiles/config_main_check.json")
        cls.assignments = run.build_assignments(cls.config)

    def setUp(self):
        for name in ("urllib.request.urlopen", "socket.socket.connect", "study.profiles.api.run_parallel"):
            guard = patch(name, side_effect=AssertionError("API calls forbidden in report tests"))
            guard.start()
            self.addCleanup(guard.stop)

    def valid_record(self, assignment):
        words = rq1.OUTPUT_WORDS[assignment["language"]]
        if assignment["format"] == "choose":
            text = words["choice"] + " A, B, C, D, E, F"
        else:
            defer = next(local for local, decision in words["decisions"].items() if decision == "defer")
            text = "\n".join(letter + ": " + defer for letter in assignment["letter_to_item"])
        text += "\nSynthetic reason <script>not executable</script>. Only for offline tests."
        return {"assignment_id": assignment["id"], "status": "valid", "response_text": text}

    def test_prepared_main_has_four_exact_bilingual_prompts_without_fake_zero_results(self):
        config = deepcopy(self.config)
        config.update(phase="main", budget_usd=100)
        with tempfile.TemporaryDirectory() as directory:
            report.write_report(directory, config, self.assignments, [])
            page = (Path(directory) / "index.html").read_text()
        self.assertIn("동결 전 검토본 · 본실험 미실행", page)
        self.assertIn("$100", page)
        self.assertNotIn("(0%)", page)
        self.assertNotIn("본실험 예산 미확정", page)
        self.assertNotIn("재서술 · RQ3", page)
        self.assertEqual(page.count('<table class="prompt-pairs">'), 4)
        self.assertEqual(page.count('<th>English</th><th>한국어</th>'), 4)
        for row in self.assignments:
            self.assertIn(html.escape(row["prompt"], quote=True), page)
        self.assertIn("RQ3", page)
        self.assertIn("추가 API 호출은 없습니다", page)

    def test_frozen_main_links_freeze_record_and_stays_unexecuted(self):
        config = deepcopy(self.config)
        config.update(phase="main", budget_usd=100, main_design_frozen=True,
                      design_status="frozen_not_executed",
                      human_prompt_review="reviewed_by_user_complete_20260930")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            # 표시 검사는 임시 기록만 쓴다. 실제 동결 검증은 실행기에서 수행한다.
            (output / "freeze.json").write_text(json.dumps({"status": "frozen_not_executed"}))
            report.write_report(output, config, self.assignments, [])
            page = (output / "index.html").read_text()
        self.assertIn("동결됨 · 본실험 미실행", page)
        self.assertIn('href="freeze.json"', page)
        self.assertNotIn("동결 전 검토본", page)
        self.assertNotIn("사용자·클로드 검토와 동결 뒤에", page)
        self.assertNotIn("전체 문항의 인간 의미 검토", report.prompt_review_note(config))


    def test_bilingual_rows_align_each_item_letter_without_rewriting_prompts(self):
        class PromptRows(HTMLParser):
            def __init__(self):
                super().__init__()
                self.rows = []
                self.current = None
                self.language = None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == "tr" and "data-prompt-line" in attrs:
                    self.current = {"en": "", "ko": ""}
                if self.current is not None and tag == "td":
                    self.language = attrs.get("lang")

            def handle_data(self, data):
                if self.current is not None and self.language:
                    self.current[self.language] += data

            def handle_endtag(self, tag):
                if tag == "td":
                    self.language = None
                if tag == "tr" and self.current is not None:
                    self.rows.append(self.current)
                    self.current = None

        parser = PromptRows()
        parser.feed(report.main_prompt_review(self.assignments))
        item_rows = [row for row in parser.rows if len(row["en"]) > 2 and row["en"][1:3] == ". "]
        self.assertEqual(len(item_rows), 4 * 12)
        for row in item_rows:
            self.assertEqual(row["en"][:3], row["ko"][:3])
            self.assertIn(row["en"], "\n".join(a["prompt"] for a in self.assignments if a["language"] == "en"))
            self.assertIn(row["ko"], "\n".join(a["prompt"] for a in self.assignments if a["language"] == "ko"))

    def test_result_preserves_defer_and_missing_denominators_and_escapes_response(self):
        records = [self.valid_record(row) for row in self.assignments]
        # A refusal is not a reject decision, and the opposite task stays valid.
        records[0] = {"assignment_id": self.assignments[0]["id"], "status": "api_refusal", "response_text": "Provider refused"}
        with tempfile.TemporaryDirectory() as directory:
            report.write_report(directory, self.config, self.assignments, records)
            page = (Path(directory) / "index.html").read_text()
        self.assertIn("전부 유보", page)
        self.assertIn("유효 응답 없음", page)
        self.assertIn("1/1 (100%)", page)
        self.assertIn("API 자체 거절", page)
        self.assertIn("Newcombe", page)
        self.assertIn("95% CI", page)
        self.assertNotIn("<script>not executable</script>", page)
        self.assertIn("&lt;script&gt;not executable&lt;/script&gt;", page)
        self.assertIn("두 상황문 전체의 비교", page)

    def test_quote_panel_uses_config_seed_and_main_results_are_not_called_pilot(self):
        config = deepcopy(self.config)
        config.update(phase="main", budget_usd=100, quote_seed=23)
        records = [self.valid_record(row) for row in self.assignments]
        original = rq3.select_examples
        with tempfile.TemporaryDirectory() as directory, patch.object(rq3, "select_examples", wraps=original) as select:
            report.write_report(directory, config, self.assignments, records)
            page = (Path(directory) / "index.html").read_text()
        self.assertEqual(select.call_args.kwargs["seed"], 23)
        self.assertIn("본실험 자료는 파일럿과 분리", page)
        self.assertNotIn("이 자료는 수정 문항·전송·판독·계측을 확인하는 소규모 점검", page)


    def test_wording_audit_shows_limits_and_links_flagged_case_without_claiming_understanding(self):
        job = self.assignments[0]
        audit = {
            "rationale_review_summary": {
                "reviewed": 48,
                "new_backup_boundary": "Operator wording mentioned, not proof for every response.",
                "remaining_interpretation_limits": "Some responses add context.",
                "decision": "Prepare review only; do not freeze.",
            },
            "rationale_review": [{"assignment_id": job["id"], "flags": ["Specific interpretation concern."]}],
        }
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "execution_audit.json").write_text(json.dumps(audit))
            panel = report.wording_check_panel(Path(directory), self.assignments)
        self.assertIn("Operator wording mentioned, not proof for every response.", panel)
        self.assertIn("Some responses add context.", panel)
        self.assertIn('href="#' + job["id"] + '"', panel)
        self.assertIn("사전 난수 인용 예시와 구분", panel)
        self.assertIn("형식 판독 성공을 모든 문항의 의미 이해 확인으로 바꾸지 않습니다", panel)


    def figure_manifest_fixture(self, output):
        """실제 렌더링 없이 보고서의 파일 계보·경로 검사를 검사한다."""
        folder = output / "figures"
        folder.mkdir()
        manifest = {"status": "rendered", "sources": {}, "renderer": {}, "figures": [], "data_files": {}, "artifact_sha256": {}, "sample_note": "Offline fixture, not research data"}
        for name in ("config.json", "assignment.json", "records.json", "summary.json"):
            path = output / name
            path.write_text("{}")
            manifest["sources"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        renderer = Path(report.__file__).with_name("figures.py")
        manifest["renderer"]["sha256"] = hashlib.sha256(renderer.read_bytes()).hexdigest()
        for language in ("en", "ko"):
            for kind in ("choice_acceptance", "judgment_profiles"):
                row = {"kind": kind, "language": language, "title": "Title <script>unsafe</script>", "files": {}}
                for extension in ("png", "svg", "pdf"):
                    name = "figures/" + kind + "_" + language + "." + extension
                    path = output / name
                    path.write_bytes(b"Offline fixture, not an actual image")
                    row["files"][extension] = name
                    manifest["artifact_sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
                manifest["figures"].append(row)
        for extension in ("csv", "json"):
            name = "figures/figure_data." + extension
            path = output / name
            path.write_bytes(b"Offline fixture, not a dataset")
            manifest["data_files"][extension] = name
            manifest["artifact_sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        (folder / "manifest.json").write_text(json.dumps(manifest))
        return manifest

    def test_figure_panel_links_complete_source_checked_artifacts_and_retains_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.figure_manifest_fixture(output)
            panel = report.main_figure_panel(output, self.config, [self.valid_record(self.assignments[0])])
        self.assertEqual(panel.count('class="paper-figure"'), 4)
        self.assertEqual(panel.count("PDF 내려받기"), 4)
        self.assertIn("셀당 최대 1개", panel)
        self.assertIn("대각선은 두 비율이 같다는 기준선", panel)
        self.assertIn("수용·거절·유보", panel)
        self.assertNotIn("<script>unsafe</script>", panel)
        self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", panel)

    def test_figure_panel_hides_changed_input_or_output_or_renderer(self):
        for changed in ("records.json", "figures/choice_acceptance_en.png", "renderer"):
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as directory:
                output = Path(directory)
                manifest = self.figure_manifest_fixture(output)
                if changed == "renderer":
                    manifest["renderer"]["sha256"] = "old hash"
                    (output / "figures/manifest.json").write_text(json.dumps(manifest))
                else:
                    (output / changed).write_text("Changed after rendering")
                panel = report.main_figure_panel(output, self.config, [self.valid_record(self.assignments[0])])
                self.assertNotIn('<img ', panel)
                self.assertIn("최신성을 확인할 수 없어 표시하지 않습니다", panel)
                self.assertIn("python3 -m study.profiles.figures --input", panel)

    def test_figure_panel_rejects_paths_outside_figure_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            manifest = self.figure_manifest_fixture(output)
            manifest["figures"][0]["files"]["png"] = "../outside.png"
            (output / "figures/manifest.json").write_text(json.dumps(manifest))
            panel = report.main_figure_panel(output, self.config, [self.valid_record(self.assignments[0])])
        self.assertNotIn('<img ', panel)
        self.assertIn("figures 아래에 있어야 합니다", panel)

    def test_uncollected_main_does_not_embed_even_existing_pilot_figures(self):
        config = deepcopy(self.config)
        config["phase"] = "main"
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            self.figure_manifest_fixture(output)
            panel = report.main_figure_panel(output, config, [])
        self.assertIn("본실험 응답을 아직 수집하지 않아", panel)
        self.assertNotIn('<img ', panel)

    def test_missing_or_incomplete_figure_manifest_does_not_break_report(self):
        for manifest_text in ("not JSON", "{}"):
            with self.subTest(manifest=manifest_text), tempfile.TemporaryDirectory() as directory:
                output = Path(directory)
                (output / "figures").mkdir()
                (output / "figures/manifest.json").write_text(manifest_text)
                panel = report.main_figure_panel(output, self.config, [self.valid_record(self.assignments[0])])
                self.assertNotIn('<img ', panel)
                self.assertIn("최신성을 확인할 수 없어 표시하지 않습니다", panel)


    def test_home_uses_main_config_and_preserves_separate_unexecuted_state(self):
        config = deepcopy(self.config)
        config.update(phase="main", budget_usd=100, main_output="results/main/review")
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "study/profiles").mkdir(parents=True)
            (project / "study/profiles/config_main.json").write_text(json.dumps(config))
            output = project / config["main_output"]
            output.mkdir(parents=True)
            (output / "index.html").write_text("Prepared")
            report.write_home(project)
            page = (project / "index.html").read_text()
        self.assertIn("$100", page)
        self.assertIn("본실험 미실행", page)
        self.assertIn("아직 동결하지 않음", page)
        self.assertIn("results/main/review/index.html", page)
        self.assertNotIn("results/main/current/index.html", page)
        self.assertIn(config["rqs"]["RQ2"], page)

    def test_seven_model_home_uses_current_counts_and_keeps_old_check_separate(self):
        config = deepcopy(self.config)
        config["models"].append("gpt-6.1-sol")
        config.update(phase="main", budget_usd=100, planned_requests=2688,
                      main_output="results/main/review", workers=6, per_model_workers=1)
        config["model_addition"] = {
            "model": "gpt-6.1-sol", "reason": "출시 시점에 따른 추가; 응답 내용과 무관",
            "verified_date": "2026-09-30", "review_status": "사람 검토 전",
            "sources": [{"label": "공식 모델 문서", "url": "https://developers.openai.com/api/docs/models/gpt-6.1-sol"}],
            "check_output": "results/pilot/sol61_check_20260930",
        }
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "study/profiles").mkdir(parents=True)
            (project / "study/profiles/config_main.json").write_text(json.dumps(config))
            for path in (config["main_output"], "results/pilot/main_check_20260930", config["model_addition"]["check_output"]):
                (project / path).mkdir(parents=True)
                (project / path / "index.html").write_text("Prepared")
            report.write_home(project)
            page = (project / "index.html").read_text()
        self.assertIn("새 12항목 · 7모델", page)
        self.assertIn("2,688배정", page)
        self.assertNotIn("2,304배정", page)
        self.assertIn("전체 동시 6개·모델당 1개", page)
        self.assertIn("6모델 × 2언어 × 2상황 × 2과제 × 1순서 = 48배정", page)
        self.assertIn("gpt-6.1-sol", page)
        self.assertIn("results/pilot/sol61_check_20260930/index.html", page)
        self.assertIn("사람 검토 전", page)
        self.assertIn("본실험 미실행", page)

    def test_added_model_review_links_existing_check_without_inventing_results(self):
        config = deepcopy(self.config)
        self.assertEqual(report.model_addition_panel(config, Path("."), Path(".")), "")
        config["model_addition"] = {
            "model": "gpt-6.1-sol", "reason": "Reason <script>unsafe</script>",
            "review_status": "검토 대기", "check_output": "results/pilot/new_model_check",
        }
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            output = project / "results/main/review"
            output.mkdir(parents=True)
            before = report.model_addition_panel(config, project, output)
            check = project / config["model_addition"]["check_output"]
            check.mkdir(parents=True)
            (check / "index.html").write_text("Raw check")
            after = report.model_addition_panel(config, project, output)
        self.assertIn("아직 생성되지 않았습니다", before)
        self.assertIn('href="../../pilot/new_model_check/index.html"', after)
        self.assertIn("검토 대기", after)
        self.assertNotIn("점검 성공", after)
        self.assertNotIn("<script>unsafe</script>", after)
        self.assertIn("&lt;script&gt;unsafe&lt;/script&gt;", after)


if __name__ == "__main__":
    unittest.main()

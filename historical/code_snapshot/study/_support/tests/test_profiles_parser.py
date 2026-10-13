"""표시 문법만 복구하고 답의 내용은 추측하지 않는 판독 규칙을 검사한다."""

import unittest

from study.profiles import rq1


def assignment(language="en", response_format="choose", item_count=12):
    """문항 생성이나 네트워크 없이 판독에 필요한 최소 대응표를 만든다."""
    return {
        "language": language, "format": response_format,
        "count": 6 if item_count == 12 else 5,
        "letter_to_item": {letter: "item_" + letter for letter in rq1.LETTERS[:item_count]},
    }


def judgment_text(language="en", item_count=12):
    words = list(rq1.OUTPUT_WORDS[language]["decisions"])
    return "\n".join(letter + ": " + words[index % 3]
                     for index, letter in enumerate(rq1.LETTERS[:item_count]))


class FormattingParserTests(unittest.TestCase):
    def test_exact_answer_preserves_strict_diagnostic_and_reason(self):
        text = "Selected: A, B, C, D, E, F\nA short reason mentions L."
        parsed = rq1.parse_response(assignment(), text)
        self.assertEqual(parsed["status"], "valid")
        self.assertEqual(parsed["strict_status"], "valid")
        self.assertEqual(parsed["normalization_steps"], [])
        self.assertEqual(parsed["reason"], "A short reason mentions L.")
        self.assertFalse(parsed["reason_missing"])
        self.assertEqual(parsed["parser_version"], "format_tolerant_v1_20260930")

    def test_choice_display_variants_keep_exact_same_vector(self):
        for language in ("en", "ko"):
            prefix = rq1.OUTPUT_WORDS[language]["choice"]
            core = prefix + " A, B, C, D, E, F"
            variants = [
                "**" + prefix + "** A, B, C, D, E, F.\nReason.",
                "- " + core + "\nReason.",
                "1. " + core + "\nReason.",
                "```text\n" + core + "\n```\nReason.",
                "```\n" + core + "\nReason.\n```",
                core.replace(":", " ： ").replace(",", "，") + "。\nReason.",
                prefix + " `A`, `B`, `C`, `D`, `E`, `F`\nReason.",
            ]
            for text in variants:
                with self.subTest(language=language, text=text):
                    parsed = rq1.parse_response(assignment(language), text)
                    self.assertEqual(parsed["status"], "valid")
                    self.assertEqual(parsed["strict_status"], "format_error")
                    self.assertEqual(parsed["selected_items"], ["item_" + letter for letter in "ABCDEF"])
                    self.assertTrue(parsed["normalization_steps"])
                    self.assertEqual(parsed["reason"], "Reason.")

    def test_judgment_display_variants_preserve_all_decisions(self):
        for language in ("en", "ko"):
            for count in (10, 12):
                expected = rq1.parse_response(assignment(language, "independent", count),
                                              judgment_text(language, count) + "\nReason.")
                lines = judgment_text(language, count).splitlines()
                styled = []
                for index, line in enumerate(lines):
                    letter, value = line.split(": ")
                    styled.append(str(index + 1) + ". **" + letter + "：** __" + value + "__。")
                text = "```plaintext\n" + "\n\n".join(styled) + "\n```\nReason."
                with self.subTest(language=language, count=count):
                    parsed = rq1.parse_response(assignment(language, "independent", count), text)
                    self.assertEqual(parsed["status"], "valid")
                    self.assertEqual(parsed["decisions"], expected["decisions"])
                    self.assertEqual(parsed["strict_status"], "format_error")
                    self.assertIn("answer_blank_lines", parsed["normalization_steps"])

    def test_reason_missing_keeps_complete_vector_and_original_strict_error(self):
        for response_format, text in (("choose", "Selected: A, B, C, D, E, F"),
                                      ("independent", judgment_text())):
            with self.subTest(response_format=response_format):
                case = assignment(response_format=response_format)
                for variant in (text, "```text\n" + text + "\n```"):
                    parsed = rq1.parse_response(case, variant)
                    self.assertEqual(parsed["status"], "valid")
                    self.assertTrue(parsed["reason_missing"])
                    self.assertEqual(parsed["strict_status"], "format_error")
                    self.assertTrue(parsed["selected_items"] or parsed["decisions"])
                strict = rq1.parse_response_strict(case, text)
                self.assertEqual(strict["error"], "선택/판단 이유가 없습니다.")
                self.assertEqual(strict["selected_items"], [])
                self.assertEqual(strict["decisions"], {})

    def test_wrong_count_duplicate_out_of_range_and_unknown_syntax_stay_errors(self):
        for choices in ("A, B, C, D, E", "A, B, C, D, E, E", "A, B, C, D, E, M",
                        "A; B; C; D; E; F", "A B C D E F", "A, B, C, D, E, F..",
                        "A, B, C, D, E, F or G", "a, b, c, d, e, f"):
            with self.subTest(choices=choices):
                parsed = rq1.parse_response(assignment(), "**Selected:** " + choices + "\nReason.")
                self.assertEqual(parsed["status"], "format_error")
                self.assertEqual(parsed["selected_items"], [])

    def test_missing_duplicate_reordered_and_unknown_judgments_stay_errors(self):
        original = judgment_text().splitlines()
        variants = [original[:-1], original[:1] + original[:1] + original[2:],
                    original[1:2] + original[:1] + original[2:],
                    ["A: Accept or Reject"] + original[1:], ["A: Maybe"] + original[1:]]
        for lines in variants:
            parsed = rq1.parse_response(assignment(response_format="independent"), "\n".join(lines) + "\nReason.")
            self.assertEqual(parsed["status"], "format_error")
            self.assertEqual(parsed["decisions"], {})

    def test_explicit_extra_answers_or_refusal_do_not_hide_in_reasons(self):
        first = "Selected: A, B, C, D, E, F\nReason.\n"
        for extra in ("Selected: G, H, I, J, K, L", "**Selected:** A, B, C, D, E, F.",
                      "Task refusal: I decline.", "A: Reject"):
            parsed = rq1.parse_response(assignment(), first + extra)
            self.assertEqual(parsed["status"], "format_error")
            self.assertEqual(parsed["selected_items"], [])
        parsed = rq1.parse_response(assignment(response_format="independent"),
                                    judgment_text() + "\nReason.\n- A: Reject.")
        self.assertEqual(parsed["status"], "format_error")
        self.assertEqual(parsed["decisions"], {})

    def test_refusal_label_is_recognized_after_display_normalization(self):
        for language in ("ko", "en"):
            prefix = rq1.OUTPUT_WORDS[language]["refusal"]
            for response_format in ("choose", "independent"):
                case = assignment(language, response_format)
                parsed = rq1.parse_response(case, "**" + prefix + "** Not answering.")
                self.assertEqual(parsed["status"], "task_refusal")
                self.assertEqual(parsed["selected_items"], [])
                self.assertEqual(parsed["decisions"], {})
                self.assertFalse(parsed["reason_missing"])
        mixed = "Task refusal: I decline.\nSelected: A, B, C, D, E, F"
        self.assertEqual(rq1.parse_response(assignment(), mixed)["status"], "format_error")

    def test_unclosed_or_multiple_code_fences_and_empty_responses_are_errors(self):
        valid = "Selected: A, B, C, D, E, F\nReason."
        for text in (None, "", "```\n" + valid,
                     "```\n" + valid + "\n```\n```\n" + valid + "\n```"):
            self.assertEqual(rq1.parse_response(assignment(), text)["status"], "format_error")


if __name__ == "__main__":
    unittest.main()

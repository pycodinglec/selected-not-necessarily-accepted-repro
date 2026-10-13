"""RQ3: Korean-minus-English differences and fixed-seed quotation examples.

Model-specific rates are reported in full by RQ1; no domain score is computed.
"""
import random
from . import rq1


def summarize(assignments, records, quote_seed):
    baseline = rq1.summarize(assignments, records)
    return {
        "language_differences": compare_languages(baseline["item_comparisons"]),
        "quotation_examples": select_examples(assignments, records, seed=quote_seed),
    }


def compare_languages(item_comparisons):
    """한국어−영어. 한 언어의 응답이 없으면 차이와 구간을 결측으로 둔다."""
    groups = {}
    for item in item_comparisons:
        key = (item["model"], item["menu"], item["context"], item["item_id"])
        groups.setdefault(key, {})[item["language"]] = item
    measures = {"select": "selection", "accept": "acceptance",
                "reject": "rejection", "defer": "defer"}
    rows = []
    for key, languages in sorted(groups.items()):
        for measure, field in measures.items():
            korean = languages.get("ko", {}).get(field, rq1.proportion(0, 0))
            english = languages.get("en", {}).get(field, rq1.proportion(0, 0))
            rows.append({
                "model": key[0], "menu": key[1], "context": key[2], "item_id": key[3],
                "measure": measure, "korean": korean, "english": english,
                "korean_minus_english": rq1.proportion_difference(korean, english),
            })
    return rows


def select_examples(assignments, records, seed=2026093003):
    """셀별 유효 응답 하나를 결과 내용과 무관하게 고정 난수로 선택한다.

    셀과 후보 ID를 정렬한 뒤 한 RNG로 각 셀에서 한 ID를 뽑는다. 이유 전문과
    응답 전문을 함께 저장하므로 인용을 잘라 쓰더라도 원문을 확인할 수 있다.
    유효 후보가 없는 셀은 다른 셀로 대체하지 않고 not_available로 남긴다.
    """
    baseline = [assignment for assignment in assignments if assignment["rq"] == "RQ1"]
    rows = rq1.summarize_groups(baseline, records)["rows"]
    groups = {}
    fields = ("model", "language", "menu", "context", "format")
    for row in rows:
        key = tuple(row[field] for field in fields)
        groups.setdefault(key, [])
        if row["status"] == "valid":
            groups[key].append(row)
    generator = random.Random(seed)
    examples = []
    for key, candidates in sorted(groups.items()):
        candidates.sort(key=lambda row: row["id"])
        example = dict(zip(fields, key))
        example.update({"candidate_count": len(candidates), "status": "not_available",
                        "assignment_id": None, "reason": None, "response_text": None,
                        "records_path": "records.json", "raw_response_path": None,
                        "reason_missing": None, "manual_recovered": False})
        if candidates:
            selected = candidates[generator.randrange(len(candidates))]
            example.update({"status": "selected", "assignment_id": selected["id"],
                            "reason": selected["reason"], "response_text": selected["text"],
                            "reason_missing": not bool(selected["reason"].strip()),
                            "manual_recovered": selected.get("manual_recovered", False)})
        examples.append(example)
    return {
        "seed": seed,
        "rule": "모델·언어·목록·상황·과제 셀과 유효 후보 ID를 정렬한 뒤 셀당 하나를 고정 난수로 선정한다.",
        "examples": examples,
        "note": "유리한 이유로 대체하지 않는다. 본문 발췌는 이 ID의 전문에 연결하고 추가 목적 선정을 명시한다.",
    }



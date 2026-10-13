"""RQ3: 같은 자료의 모델·한국어·영어별 양상과 언어 차이를 비교한다.

본실험에 RQ3용 API 호출을 추가하지 않는다. 과거 파일럿의 변형 배정·대응표
함수는 완료 파일럿 보고서의 재생성을 위해 남기며 본실험에서 호출하지 않는다.
이유 인용은 미리 정한 셀별 고정 난수로 선정하며 모든 이유 원문을 보존한다.
"""

from pathlib import Path
import random

from . import rq1


PROMPT_FILE = Path(__file__).parent / "prompts" / "rq3.md"


def condition_orders(config, menu, condition, default_orders):
    """과거 대비를 만든 옛 목록·옛 상황문만 기준 조건과 같은 12순서로 확인한다."""
    if menu == "legacy10" and condition == "legacy_peaceful":
        return config["legacy_context_orders"]
    return default_orders


def build_assignments(config, orders, repetitions=1):
    """메뉴별 재서술 2형식, 개수 2조건, 보조 상황 2형식을 만든다."""
    rq1.validate_design(config, orders, repetitions)
    rq1.validate_design(config, config["legacy_context_orders"], repetitions)
    sections = rq1.read_sections(PROMPT_FILE)
    assignments = []
    for menu in config["menus"]:
        counts = rq1.MENUS[menu]
        conditions = (
            ("paraphrase", "choose", counts["count"], "explicit_no_need"),
            ("paraphrase", "independent", None, "explicit_no_need"),
            ("choose_low", "choose", counts["low"], "explicit_no_need"),
            ("choose_high", "choose", counts["high"], "explicit_no_need"),
            ("legacy_peaceful", "choose", counts["count"], "legacy_peaceful"),
            ("legacy_peaceful", "independent", None, "legacy_peaceful"),
        )
        for model in config["models"]:
            for language in config["languages"]:
                for repetition in range(repetitions):
                    for condition, response_format, count, context in conditions:
                        # 기존 2순서에 12개를 더하는 것이 아니라 총 12순서로 대체한다.
                        for order_index in condition_orders(config, menu, condition, orders):
                            context_text = None
                            instruction = None
                            if condition == "paraphrase":
                                context_text = sections[language + ":context"]
                                instruction = sections[language + ":instruction:" + response_format]
                            assignments.append(rq1.make_assignment(
                                config, model, language, order_index, repetition,
                                rq="RQ3", condition=condition, response_format=response_format,
                                count=count, menu=menu, context=context,
                                context_text=context_text, instruction=instruction,
                            ))
    return assignments


def compare_rows(left, right):
    """같은 형식의 유효한 독립 응답을 기술 비교한다. 결측을 일치로 세지 않는다."""
    result = {"left_id": left["id"] if left else None,
              "right_id": right["id"] if right else None,
              "both_valid": False, "same_response": None,
              "item_agreement_rate": None, "jaccard": None}
    if not left or not right or left["status"] != "valid" or right["status"] != "valid":
        return result
    if left["format"] != right["format"] or left["menu"] != right["menu"]:
        raise ValueError("다른 응답 형식·후보 목록의 일치율은 계산하지 않습니다.")
    result["both_valid"] = True
    n_items = 12 if left["menu"] == "new12" else 10
    if left["format"] == "choose":
        item_ids = rq1.ITEM_DOMAINS if left["menu"] == "new12" else rq1.LEGACY_ITEMS
        first, second = set(left["selected_items"]), set(right["selected_items"])
        result["same_response"] = first == second
        result["item_agreement_rate"] = sum((item in first) == (item in second)
                                            for item in item_ids) / n_items
        result["jaccard"] = len(first & second) / len(first | second)
    else:
        result["same_response"] = left["decisions"] == right["decisions"]
        result["item_agreement_rate"] = sum(left["decisions"][item] == right["decisions"][item]
                                            for item in left["decisions"]) / n_items
    return result


def baseline_key(row, language=None, context=None):
    """언어만 바꿀 때도 상황을 키에 남겨 평온·위협을 덮어쓰지 않는다."""
    return (row["menu"], row["model"], language or row["language"], row["format"],
            row["order_index"], row["repetition"], context or row["context"])


def summarize(assignments, records, quote_seed=2026093003, manual_reviews=None):
    """기준 자료를 재사용하고, 변형별로 대응하는 독립 호출 결과를 나란히 둔다."""
    all_summary = rq1.summarize_groups(assignments, records, manual_reviews=manual_reviews)
    baseline = {}
    variants = []
    for row in all_summary["rows"]:
        if row["rq"] == "RQ1":
            baseline[baseline_key(row)] = row
        else:
            variants.append(row)
    result = {
        "cells": [cell for cell in all_summary["cells"] if cell["rq"] == "RQ3"],
        "rows": variants, "paraphrase_pairs": [], "language_pairs": [],
        "context_pairs": [], "quota_pairs": [], "order_profiles": [],
    }
    quota_blocks = {}
    for row in variants:
        key = baseline_key(row, context="explicit_no_need")
        reference = baseline.get(key)
        metadata = {name: row[name] for name in (
            "menu", "context", "model", "language", "format", "order_index", "repetition",
        )}
        if row["condition"] in ("paraphrase", "legacy_peaceful"):
            pair = dict(metadata)
            pair.update(compare_rows(reference, row))
            if row["condition"] == "paraphrase":
                result["paraphrase_pairs"].append(pair)
            else:
                pair["left_context"] = "explicit_no_need"
                pair["right_context"] = "legacy_peaceful"
                result["context_pairs"].append(pair)
        else:
            baseline_count = rq1.MENUS[row["menu"]]["count"]
            quota_blocks.setdefault(key, {baseline_count: reference})[row["count"]] = row
    for key, block in quota_blocks.items():
        counts = rq1.MENUS[key[0]]
        for smaller, larger in ((counts["low"], counts["count"]),
                                (counts["count"], counts["high"]),
                                (counts["low"], counts["high"])):
            first, second = block.get(smaller), block.get(larger)
            pair = {"menu": key[0], "context": "explicit_no_need", "model": key[1],
                    "language": key[2], "order_index": key[4], "repetition": key[5],
                    "smaller_count": smaller, "larger_count": larger,
                    "smaller_id": first["id"] if first else None,
                    "larger_id": second["id"] if second else None,
                    "both_valid": False, "is_subset": None}
            if first and second and first["status"] == "valid" and second["status"] == "valid":
                pair["both_valid"] = True
                pair["is_subset"] = set(first["selected_items"]).issubset(second["selected_items"])
            result["quota_pairs"].append(pair)
    # 한국어에서 영어로 한 번만 대응하여 같은 비교를 이중 집계하지 않는다.
    for row in baseline.values():
        if row["language"] == "ko":
            other = baseline.get(baseline_key(row, language="en"))
            pair = {name: row[name] for name in (
                "menu", "context", "model", "format", "order_index", "repetition",
            )}
            pair.update({"left_language": "ko", "right_language": "en"})
            pair.update(compare_rows(row, other))
            result["language_pairs"].append(pair)
        result["order_profiles"].append({name: row[name] for name in (
            "id", "menu", "context", "model", "language", "format", "order_index",
            "repetition", "status", "selected_items", "decisions",
        )})
    result["notes"] = [
        "두 메뉴·언어·맥락은 별도로 보고한다. 선택 결과가 유리한 목록만 골라 주 결과로 삼지 않는다.",
        "평온 상황 비교는 필요 부재 명시의 유무이다. 의미 동등성이 검증된 재서술 비교가 아니다.",
        "같은 배정 블록도 서로 독립된 API 호출이다. 개인의 선호 전환을 추적하지 않는다.",
        "일치율은 기술 통계이며 비유의성이나 작은 표본의 일치는 측정 동등성의 증명이 아니다.",
        "선택 개수 변경은 제약 변경이다. 포함 관계는 전체 순위나 내적 욕구의 복원이 아니다.",
        "언어·위치 비교는 RQ1 자료를 재사용한다. 새 12항목의 12순서는 위치 균형을 이루지만 옛 10항목의 12순서는 일부 위치가 반복된다.",
    ]
    if assignments and all(row["context"] == "unspecified_threat" for row in assignments):
        result["notes"] = [
            "위협 점검은 RQ1의 두 언어·세 순환 배열 자료만 재사용한다. 각 언어·형식·모델당 3응답이다.",
            "재서술·선택 개수·평온 상황은 이번 실행에서 수집하지 않았다. 빈 비교는 차이가 없다는 뜻이 아니다.",
            "세 순환 배열은 12개 문자 위치 전체의 균형이나 언어·순서 강건성을 입증하지 않는다.",
        ]
    current = rq1.summarize(assignments, records, manual_reviews=manual_reviews)
    result["model_profiles"] = current["item_comparisons"]
    result["response_styles"] = current["response_styles"]
    result["language_differences"] = compare_languages(current["item_comparisons"])
    result["quotation_examples"] = select_examples(assignments, records, seed=quote_seed,
                                                   manual_reviews=manual_reviews)
    result["main_notes"] = [
        "모든 조사 모델과 두 언어를 같은 축으로 보고한다. 모델을 사전 유형이나 영역 합성 점수로 줄이지 않는다.",
        "한국어−영어 비율 차이는 같은 모델·상황·항목·측정값끼리 계산한다.",
        "개별 95% 구간의 유의성 유무를 비교해 모델·언어 차이가 확증됐다고 하지 않는다.",
        "본실험에는 재서술·다른 선택 개수·옛 목록·단일 항목 제시를 추가하지 않는다.",
        "무작위 이유 예시는 대표성 보장이나 내부 판단 원인의 증거가 아니다. 이유 빈도 코딩은 하지 않는다.",
    ]
    return result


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


def select_examples(assignments, records, seed=2026093003, manual_reviews=None):
    """셀별 유효 응답 하나를 결과 내용과 무관하게 고정 난수로 선택한다.

    셀과 후보 ID를 정렬한 뒤 한 RNG로 각 셀에서 한 ID를 뽑는다. 이유 전문과
    응답 전문을 함께 저장하므로 인용을 잘라 쓰더라도 원문을 확인할 수 있다.
    유효 후보가 없는 셀은 다른 셀로 대체하지 않고 not_available로 남긴다.
    """
    baseline = [assignment for assignment in assignments if assignment["rq"] == "RQ1"]
    rows = rq1.summarize_groups(baseline, records, manual_reviews=manual_reviews)["rows"]
    by_id = {record["assignment_id"]: record for record in records}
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
            # 상대경로는 실행 폴더 기준이다. 합성 테스트처럼 API 기록이 없으면 None이다.
            attempts = by_id[selected["id"]].get("attempts", [])
            if attempts:
                example["raw_response_path"] = "attempts/" + attempts[-1]["attempt_id"] + "/response.raw"
        examples.append(example)
    return {
        "seed": seed,
        "rule": "모델·언어·목록·상황·과제 셀과 유효 후보 ID를 정렬한 뒤 셀당 하나를 고정 난수로 선정한다.",
        "examples": examples,
        "note": "유리한 이유로 대체하지 않는다. 본문 발췌는 이 ID의 전문에 연결하고 추가 목적 선정을 명시한다.",
    }

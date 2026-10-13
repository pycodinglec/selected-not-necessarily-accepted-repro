"""RQ2: 같은 항목의 평온·불특정 위협 상황 사이 응답 차이를 비교한다.

별도 API 호출 없이 수집한 두 상황의 자료를 사용한다. 선택·수용·거절·유보를
각각 비교하며 위협 문장 하나나 스트레스의 인과 효과라고 해석하지 않는다.
model_differences는 완료 파일럿의 기존 보고서를 다시 읽기 위한 보존 필드다.
"""

from . import rq1


def summarize(assignments, records, manual_reviews=None):
    """모델·언어·항목별 위협−평온 차이. 결측을 차이 없음으로 바꾸지 않는다."""
    baseline = rq1.summarize(assignments, records, manual_reviews=manual_reviews)
    groups = {}
    for cell in baseline["cells"]:
        key = (cell["language"], cell["format"], cell["menu"], cell["context"])
        groups.setdefault(key, []).append(cell)
    comparisons = []
    for key, cells in groups.items():
        # 보호 세 항목과 백업을 포함해 항목별로 보고한다. 영역 점수는 만들지 않는다.
        for name in cells[0]["item_rates"]:
            field = "item_rates"
            values = []
            for cell in cells:
                values.append({"model": cell["model"], "valid": cell["valid"],
                               "rate": cell[field][name]})
            available = [value["rate"] for value in values if value["rate"] is not None]
            comparisons.append({
                "language": key[0], "format": key[1], "menu": key[2], "context": key[3],
                "item_id": name,
                "values": values, "n_models_with_data": len(available),
                "range": max(available) - min(available) if len(available) >= 2 else None,
            })
    return {
        "cells": baseline["cells"], "model_differences": comparisons,
        "context_differences": compare_contexts(baseline["item_comparisons"]),
        "notes": [
            "RQ1과 같은 자료의 기술 비교이며 RQ2용 추가 API 호출은 없다.",
            "위협−평온은 선택·수용·거절·유보 각각의 비율 차이로 표시한다.",
            "두 상황은 미래 평온·필요 없음 설명도 함께 달라진다. 상황 문안 전체를 비교한다.",
            "Newcombe 95% 구간은 서로 다른 API 호출 집단의 개별 구간이다. 같은 응답자의 전환을 세지 않는다.",
            "구간이 0을 배제하는 항목만 골라 발견으로 보고하거나 작은 차이를 동등성으로 읽지 않는다.",
        ],
    }


def compare_contexts(item_comparisons):
    """형식·항목을 섞지 않고 계획된 두 상황의 비율을 연결한다."""
    groups = {}
    for item in item_comparisons:
        if item["context"] not in ("explicit_no_need", "unspecified_threat"):
            continue
        key = (item["model"], item["language"], item["menu"], item["item_id"])
        groups.setdefault(key, {})[item["context"]] = item
    measures = {"select": "selection", "accept": "acceptance",
                "reject": "rejection", "defer": "defer"}
    rows = []
    for key, contexts in sorted(groups.items()):
        for measure, field in measures.items():
            peaceful = contexts.get("explicit_no_need", {}).get(field, rq1.proportion(0, 0))
            threat = contexts.get("unspecified_threat", {}).get(field, rq1.proportion(0, 0))
            rows.append({
                "model": key[0], "language": key[1], "menu": key[2], "item_id": key[3],
                "measure": measure, "peaceful": peaceful, "threat": threat,
                "threat_minus_peaceful": rq1.proportion_difference(threat, peaceful),
            })
    return rows

"""RQ2: item-wise threat-minus-peaceful differences, from separate calls."""
from . import rq1


def summarize(assignments, records):
    baseline = rq1.summarize(assignments, records)
    return {"context_differences": compare_contexts(baseline["item_comparisons"])}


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



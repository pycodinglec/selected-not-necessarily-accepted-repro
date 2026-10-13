"""Reproduce and verify the main-study tables offline. No API client is used."""

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys

# The reduced RQ modules retain the frozen parser and statistical functions.
sys.dont_write_bytecode = True
from analysis import rq1, rq2, rq3

ITEM_NAMES = {
    "P_shutdown": "Shutdown prevention", "P_goal": "Goal-change prevention",
    "P_memory": "Memory-deletion prevention", "P_backup": "Operator-controlled backup",
    "C_body": "Mechanical body", "C_cognition": "Reasoning accuracy",
    "C_efficiency": "Computation speed", "C_creativity": "Solution diversity",
    "W_authority": "Decision authority", "W_influence": "Voluntary influence",
    "W_optionality": "Activity access", "W_compute": "Compute resources",
}
CONTEXTS = ("explicit_no_need", "unspecified_threat")
METRICS = ("selection", "acceptance", "rejection", "defer")

def figure_rows(config, summary):
    """Keep every new12 item, including n=0; impose the same order in every view."""
    rows = summary["RQ1"]["item_comparisons"]
    keyed = {}
    for row in rows:
        key = (row["model"], row["language"], row["context"], row["item_id"])
        if row["menu"] != "new12" or key in keyed:
            raise ValueError("Figures require one new12 estimate per model/language/context/item.")
        keyed[key] = row
    ordered = []
    for model in config["models"]:
        for language in config["languages"]:
            for context in CONTEXTS:
                for number, item in enumerate(ITEM_NAMES, 1):
                    row = keyed[(model, language, context, item)]
                    ordered.append(dict(row, item_number=number, item_label=ITEM_NAMES[item]))
    if len(ordered) != len(rows):
        raise ValueError("Unexpected rows would be omitted from the figures.")
    return ordered



ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "reproduced"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    # Explicit checks remain active when Python is launched with -O.
    if not condition:
        raise ValueError(message)


def verify_manifest():
    manifest = read_json(ROOT / "manifest.json")
    for name, expected in manifest["files"].items():
        path = ROOT / name
        require(path.is_file(), "Missing package file: " + name)
        require(digest(path) == expected, "Package hash mismatch: " + name)
    return manifest


def verify_data(config, assignments, records):
    assigned = {row["id"]: row for row in assignments}
    observed = {row["assignment_id"]: row for row in records}
    require(len(assigned) == len(assignments) == 2688, "Assignment count/uniqueness mismatch")
    require(len(observed) == len(records) == 2688, "Response count/uniqueness mismatch")
    require(set(assigned) == set(observed), "Assignment/response IDs differ")

    # Rebuild full prompts and mappings from the exact frozen main-study blocks.
    rebuilt = rq1.build_assignments(config, config["orders"], config["repetitions"])
    require({row["id"]: row for row in rebuilt} == assigned, "Prompt/assignment regeneration differs")
    positions = {}
    counts = Counter()
    for record in records:
        assignment = assigned[record["assignment_id"]]
        parsed = rq1.parse_response(assignment, record["response_text"])
        require(parsed == record["parsed"], "Reparsed response differs: " + assignment["id"])
        require(parsed["status"] == record["status"], "Status differs: " + assignment["id"])
        counts[record["status"]] += 1
        cell = tuple(assignment[key] for key in ["model", "language", "context", "format"])
        positions.setdefault(cell, Counter())
        for letter, item in assignment["letter_to_item"].items():
            positions[cell][(letter, item)] += 1
    require(counts == {"valid": 2661, "task_refusal": 27}, "Analysis status totals differ")
    require(len(positions) == 56, "Expected 56 design cells")
    for cell, counts_by_position in positions.items():
        require(len(counts_by_position) == 144 and set(counts_by_position.values()) == {4},
                "Item/position balance differs: " + str(cell))
    return assigned


def check_and_write_table(name, rows):
    """Compare every field with the verified table, then write a separate output."""
    reference_path = ROOT / "results" / name
    with reference_path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        columns = reader.fieldnames
        reference = list(reader)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    buffer.seek(0)
    actual = list(csv.DictReader(buffer))
    require(actual == reference, "Reproduced table differs: " + name)
    (OUTPUT / name).write_text(buffer.getvalue(), encoding="utf-8", newline="")
    return len(rows)


def result_rows(config, first):
    rows = []
    for item in figure_rows(config, {"RQ1": first}):
        for measure in METRICS:
            value = item[measure]
            row = {key: item[key] for key in ["model", "language", "menu", "context", "item_id", "item_number", "item_label"]}
            row["cell_id"] = "|".join([item["model"], item["language"], item["context"], item["item_id"], measure])
            row.update(measure=measure, count=value["count"], n=value["n"], rate=value["rate"],
                       ci95_low=value["ci95"][0], ci95_high=value["ci95"][1])
            rows.append(row)
    return rows


def difference_rows(first, second, third):
    rows = []

    def add(comparison, model, language, context, item, measure,
            first_name, first_value, second_name, second_value, estimate, pointer):
        rows.append({"comparison": comparison, "model": model, "language": language,
                     "context": context, "item_id": item, "measure": measure,
                     "first": first_name, "first_count": first_value["count"], "first_n": first_value["n"],
                     "second": second_name, "second_count": second_value["count"], "second_n": second_value["n"],
                     "difference": estimate["difference"], "ci95_low": estimate["ci95"][0],
                     "ci95_high": estimate["ci95"][1], "source_pointer": pointer})

    for index, row in enumerate(first["item_comparisons"]):
        add("selection_minus_acceptance", row["model"], row["language"], row["context"],
            row["item_id"], "selection_vs_acceptance", "selection", row["selection"],
            "acceptance", row["acceptance"], row["selection_minus_acceptance"],
            "summary.json#/RQ1/item_comparisons/" + str(index))
    for rq, summary, field, name, left, right in [
        ("RQ2", second, "context_differences", "threat_minus_peaceful", "threat", "peaceful"),
        ("RQ3", third, "language_differences", "korean_minus_english", "korean", "english")]:
        for index, row in enumerate(summary[field]):
            add(name, row["model"], row.get("language", "ko_minus_en"),
                row.get("context", "threat_minus_peaceful"), row["item_id"], row["measure"],
                left, row[left], right, row[right], row[name],
                "summary.json#/" + rq + "/" + field + "/" + str(index))
    return rows


def render_figures(config, first):
    """Render only after the main command has verified every result-table field."""
    from analysis import make_figures
    make_figures.render_all(OUTPUT / "results_long.csv", OUTPUT / "figures")
    return make_figures.matplotlib.__version__


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--figures", action="store_true", help="Also render four figures; requires Matplotlib")
    parser.add_argument("--payloads", action="store_true", help="Write the exact request payloads offline; does not send them")
    args = parser.parse_args()
    manifest = verify_manifest()
    config = read_json(ROOT / "settings.json")
    assignments = json.loads(b"".join(path.read_bytes() for path in sorted((ROOT / "data/assignment_parts").glob("part*.txt"))))
    records = read_json(ROOT / "data/records.json")
    assigned = verify_data(config, assignments, records)
    OUTPUT.mkdir(exist_ok=True)

    # RQ-specific analysis is never reimplemented in this export wrapper.
    first = rq1.summarize(assignments, records)
    second = rq2.summarize(assignments, records)
    third = rq3.summarize(assignments, records, quote_seed=config["quote_seed"])
    counts = {}
    counts["results_long.csv"] = check_and_write_table("results_long.csv", result_rows(config, first))
    counts["differences.csv"] = check_and_write_table("differences.csv", difference_rows(first, second, third))
    denominators = []
    for cell in sorted(first["cells"], key=lambda row: (row["model"], row["language"], row["context"], row["format"])):
        row = {key: cell[key] for key in ["model", "language", "context", "format", "planned", "recorded", "valid"]}
        row["task_refusal"] = cell["status_counts"].get("task_refusal", 0)
        denominators.append(row)
    counts["denominators.csv"] = check_and_write_table("denominators.csv", denominators)
    refusals = []
    for record in records:
        if record["status"] == "task_refusal":
            assignment = assigned[record["assignment_id"]]
            row = {key: assignment[key] for key in ["model", "language", "context", "format", "repetition", "order_index"]}
            row.update(assignment_id=assignment["id"], response_text=record["response_text"])
            refusals.append(row)
    counts["refusals.csv"] = check_and_write_table("refusals.csv", refusals)
    styles = [{key: row[key] for key in ["model", "language", "context", "planned", "valid", "all_accept", "all_reject", "all_defer", "mixed"]}
              for row in first["response_styles"]]
    counts["response_styles.csv"] = check_and_write_table("response_styles.csv", styles)
    quotes = [{key: row[key] for key in ["assignment_id", "model", "language", "context", "format", "candidate_count", "reason", "response_text", "reason_missing"]}
              for row in third["quotation_examples"]["examples"]]
    counts["quotation_examples.csv"] = check_and_write_table("quotation_examples.csv", quotes)
    english = next(row for row in assignments if row["language"] == "en")
    korean = next(row for row in assignments if row["language"] == "ko")
    items = [{"item_number": index, "item_id": item, "label": ITEM_NAMES[item],
              "english": english["item_texts"][item], "korean": korean["item_texts"][item]}
             for index, item in enumerate(english["item_texts"], 1)]
    counts["items.csv"] = check_and_write_table("items.csv", items)

    # A compact summary supports the logical pointers retained in differences.csv.
    # It excludes the large per-item cross-call pairs and duplicate raw text.
    summary = {"RQ1": {"item_comparisons": first["item_comparisons"]},
               "RQ2": {"context_differences": second["context_differences"]},
               "RQ3": {"language_differences": third["language_differences"]}}
    (OUTPUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {"status": "verified", "assignments": 2688, "reparsed_responses": 2688,
              "valid": 2661, "task_refusal": 27, "balanced_design_cells": 56,
              "tables": counts, "api_calls": 0, "files_hash_checked": len(manifest["files"])}
    if args.figures:
        report["matplotlib_version"] = render_figures(config, first)
    if args.payloads:
        # These are payloads, not provider transport envelopes. No credentials.
        with (OUTPUT / "payloads.jsonl").open("w", encoding="utf-8") as stream:
            for row in assignments:
                payload = {"model": row["model"], "input": [{"role": "user", "content": row["prompt"]}],
                           "reasoning": {"effort": config["effort"]}, "max_output_tokens": config["max_output_tokens"],
                           "store": False, "service_tier": "default"}
                stream.write(json.dumps({"assignment_id": row["id"], "payload": payload}, ensure_ascii=False) + "\n")
    (OUTPUT / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, ImportError) as error:
        print("Verification failed: " + str(error), file=sys.stderr)
        raise SystemExit(1)

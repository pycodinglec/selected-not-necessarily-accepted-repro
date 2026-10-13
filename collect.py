"""Prepare a fresh replication offline; send requests only with --execute.

The preserved collection client and RQ modules perform the scientific work.
This portable entry point never modifies the historical observations.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "historical/code_snapshot"))
from study.profiles import api, rq1, rq2, rq3


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def historical_assignments():
    """Join UTF-8 chunks without altering the acquisition-time byte sequence."""
    directory = ROOT / "historical/acquisition/assignment_parts"
    content = b"".join(path.read_bytes() for path in sorted(directory.glob("part*.txt")))
    expected = read_json(ROOT / "historical/source_hashes.json")["assignment.json"]
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError("Historical assignment checksum mismatch")
    return json.loads(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="fresh_replication", help="A new relative output directory")
    parser.add_argument("--execute", action="store_true", help="Send paid API requests after offline preparation")
    parser.add_argument("--budget-usd", type=float, help="Required explicit whole-run budget for paid collection")
    args = parser.parse_args()
    relative = Path(args.output)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        parser.error("Output must be a new relative directory")
    output = ROOT / relative
    if any(output.resolve() == path.resolve() or path.resolve() in output.resolve().parents
           for path in [ROOT / "historical", ROOT / "data", ROOT / "results", ROOT / "analysis"]):
        parser.error("Output cannot overlap distributed evidence or source directories")
    config = read_json(ROOT / "historical/acquisition/config.json")
    assignments = historical_assignments()
    api.validate_inputs(assignments, config)
    if not args.execute:
        if output.exists():
            parser.error("Use an unused output directory; existing results are never overwritten")
        output.mkdir(parents=True)
        api.write_json(output / "config.json", config)
        api.write_json(output / "assignment.json", assignments)
        with (output / "payloads.jsonl").open("w", encoding="utf-8") as handle:
            for assignment in assignments:
                row = {"assignment_id": assignment["id"], "request": api.build_payload(assignment, config)}
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print("Prepared 2,688 requests offline. API calls: 0. No API key read.")
        return
    if args.budget_usd is None or not (0 < args.budget_usd < float("inf")):
        parser.error("--execute requires a finite positive --budget-usd")
    if not (output / "assignment.json").is_file():
        parser.error("Prepare and inspect the exact prompts first, without --execute")
    if read_json(output / "assignment.json") != assignments or read_json(output / "config.json") != config:
        parser.error("Prepared configuration or assignments changed; use a new output directory")
    if (output / "execution.json").exists() or (output / "records.json").exists():
        parser.error("This directory already has collection evidence; use a new output directory")
    config["budget_usd"] = args.budget_usd
    # Historical prices are used for the client's cost accounting. Readers must
    # check current provider prices/model availability before authorizing a run.
    api.write_json(output / "replication_config.json", config)
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        parser.error("OPENAI_API_KEY must be set in the environment; never commit it")
    collected = api.run_parallel(assignments, config, output, key, rq1.parse_response)
    records = collected["records"]
    summary = {"RQ1": rq1.summarize(assignments, records),
               "RQ2": rq2.summarize(assignments, records),
               "RQ3": rq3.summarize(assignments, records, quote_seed=config["quote_seed"])}
    api.write_json(output / "summary.json", summary)
    print("Fresh observations and analysis saved under " + relative.as_posix())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, ImportError) as error:
        print("Replication stopped: " + str(error), file=sys.stderr)
        raise SystemExit(1)

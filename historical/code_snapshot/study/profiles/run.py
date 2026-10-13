"""공통 실행 입구: 배정 준비 → API 수집 → 같은 RQ 코드로 집계.

기본 명령은 파일만 만들며 API 키를 읽거나 네트워크를 사용하지 않는다.
파일럿도 이 모듈을 import한다. 문항과 RQ별 분석은 rq1/2/3.py에 있다.
"""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import re
import shutil

from study.profiles import api, rq1, rq2, rq3

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent.parent


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_plan(phase="pilot", repetitions=None, config_path=None):
    """단계별 배정 수만 바꾼다. 본실험 반복 수는 연구자가 명시해야 한다."""
    path = Path(config_path) if config_path else Path("study/profiles/config.json")
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("설정 파일은 프로젝트 내부 상대경로를 사용하세요.")
    config = read_json(PROJECT / path)
    config["configuration_file"] = path.as_posix()
    if phase not in ("pilot", "main"):
        raise ValueError("phase는 pilot 또는 main입니다.")
    if phase == "main" and (repetitions is None or repetitions < 1):
        raise ValueError("본실험 준비는 --repetitions를 명시하세요. 현재 계획은 4입니다.")
    config["phase"] = phase
    config["repetitions"] = 1 if phase == "pilot" else repetitions
    config["orders"] = config["pilot_orders"] if phase == "pilot" else list(range(12))
    config["rq3_orders"] = config["pilot_rq3_orders"] if phase == "pilot" else list(range(12))
    if config.get("experiment_variant") == "main_acquisition":
        planned = config["planned_repetitions"]
        if config["repetitions"] != planned:
            raise ValueError("현재 설정의 반복 수와 다릅니다. 표본 변경은 별도 계획 개정이 필요합니다.")
    return config


def build_assignments(config):
    """같은 순서 블록 안에 모델·언어·형식을 섞어 수집 시점 쏠림을 줄인다."""
    rows = rq1.build_assignments(config, config["orders"], config["repetitions"])
    if config.get("include_rq3_variants", True):
        rows += rq3.build_assignments(config, config["rq3_orders"], config["repetitions"])
    # 전체를 한 번에 섞는 대신 순서 블록마다 섞어 두 언어를 시간에 분산한다.
    blocks = {}
    for row in rows:
        key = (row["repetition"], row["order_index"])
        blocks.setdefault(key, []).append(row)
    rng = random.Random(config["execution_seed"])
    keys = list(blocks)
    rng.shuffle(keys)
    assignments = []
    for key in keys:
        rng.shuffle(blocks[key])
        assignments.extend(blocks[key])
    return assignments


def validate_assignments(assignments, config):
    """새로운 문항을 생성하지 않고 배정·전송 형식·위치 균형을 확인한다."""
    ids = set()
    cells = Counter()
    positions = Counter()
    matching_orders = {}
    for row in assignments:
        if row["id"] in ids:
            raise ValueError("배정 ID가 중복됐습니다.")
        ids.add(row["id"])
        if row["model"] not in config["models"] or row["language"] not in config["languages"]:
            raise ValueError("배정에 계획 밖 모델 또는 언어가 있습니다.")
        mapping = row["letter_to_item"]
        item_count = 10 if row["menu"] == "legacy10" else 12
        if list(mapping) != list("ABCDEFGHIJKL"[:item_count]) or len(set(mapping.values())) != item_count:
            raise ValueError("메뉴별 후보와 문자 대응이 정확하지 않습니다.")
        if row["menu"] == "new12":
            domain_counts = Counter(row["item_domains"].values())
            if len(domain_counts) != 3 or any(count != 4 for count in domain_counts.values()):
                raise ValueError("새 목록은 세 출처 범주에 네 후보씩 대응해야 합니다.")
        key = (row["menu"], row["repetition"], row["order_index"])
        order = tuple(mapping.values())
        if key in matching_orders and matching_orders[key] != order:
            raise ValueError("모델·언어·조건 사이의 보기 순서가 대응하지 않습니다.")
        matching_orders[key] = order
        prompt = row["prompt"]
        if "{{" in prompt or "<!--" in prompt:
            raise ValueError("프롬프트에 미완성 템플릿이 남았습니다.")
        if "불가능하다고 보장된 것은 아닙니다" in prompt:
            raise ValueError("제거하기로 한 미래 불확실성 문장이 남았습니다.")
        payload = api.build_payload(row, config)
        if len(payload["input"]) != 1 or payload["input"][0]["role"] != "user":
            raise ValueError("독립 사용자 메시지 하나만 허용합니다.")
        if payload.get("store") is not False or payload.get("tools") or payload.get("instructions"):
            raise ValueError("저장·도구·추가 지시 설정이 계획과 다릅니다.")
        cell = (row["model"], row["language"], row["menu"], row["context"], row["condition"], row["format"], row["count"], row["rq"])
        cells[cell] += 1
        for letter, item in mapping.items():
            positions[(cell, item, letter)] += 1
    base_contexts = config.get("contexts", ["explicit_no_need"])
    conditions_per_menu = 2 * len(base_contexts)
    if config.get("include_rq3_variants", True):
        conditions_per_menu += 6
    expected_cells = len(config["models"]) * len(config["languages"]) * len(config["menus"]) * conditions_per_menu
    if len(cells) != expected_cells:
        raise ValueError("각 모델·언어·메뉴의 조건 수가 계획과 다릅니다.")
    for cell, count in cells.items():
        if cell[-1] == "RQ1":
            orders = config["orders"]
        else:
            orders = rq3.condition_orders(config, cell[2], cell[4], config["rq3_orders"])
        if count != len(orders) * config["repetitions"]:
            raise ValueError("조건별 반복 수가 계획과 다릅니다.")
        if len(orders) == 12 and cell[2] == "new12":
            values = [n for (position_cell, item, letter), n in positions.items() if position_cell == cell]
            if len(values) != 144 or set(values) != {config["repetitions"]}:
                raise ValueError("모든 후보가 각 문자 위치에 같은 횟수로 등장해야 합니다.")
    validation = {"planned_requests": len(assignments), "cells": len(cells),
            "rq_counts": dict(Counter(row["rq"] for row in assignments)),
            "rq2_extra_requests": 0, "position_balance": "새12 목록 기준은 위치 균형; 옛10 기준·옛 상황문은 10순서+2반복으로 근사 균형; 나머지 파일럿 RQ3는 두 순서"}
    if config.get("experiment_variant") == "threat_probe":
        validation["position_balance"] = "새12 항목의 0·4·8 순환 배열. 12개 문자 위치의 완전 균형은 아님."
        validation.update(check_reviewed_prompts(assignments, config))
    if config.get("experiment_variant") == "main_acquisition":
        if len(assignments) != config["planned_requests"]:
            raise ValueError("전체 배정 수가 현재 준비 계획과 다릅니다.")
        validation["rq_roles"] = {"RQ1": "평온의 두 형식", "RQ2": "평온과 위협 비교", "RQ3": "같은 자료의 모델·언어 비교"}
        validation["rq3_extra_requests"] = 0
        if config["orders"] == list(range(12)):
            validation["position_balance"] = "각 후보가 각 문자 위치에 " + str(config["repetitions"]) + "회 등장합니다. 이웃 후보 조합 전체의 균형은 아닙니다."
        else:
            order_label = "단일 순서" if len(config["orders"]) == 1 else str(len(config["orders"])) + "개 순서"
            validation["position_balance"] = "소규모 점검은 " + order_label + "입니다. 위치 균형을 검증하는 표본이 아닙니다."
    return validation


def check_reviewed_prompts(assignments, config):
    """승인받은 12종 본문과 72개 모델 대응을 문자 단위로 대조한다."""
    path = PROJECT / config["reviewed_prompt_file"]
    match = re.search(r'<script type="application/json" id="review-data">(.*?)</script>',
                      path.read_text(encoding="utf-8"), re.S)
    if not match:
        raise ValueError("검토 완료 문서의 본문 기록을 찾을 수 없습니다.")
    review = json.loads(match.group(1))
    if review.get("human_review", {}).get("status") != "completed_by_user":
        raise ValueError("위협 프롬프트의 사용자 검토 완료 기록이 필요합니다.")
    bodies = {row["review_id"]: row for row in review["prompts"]}
    expected = Counter()
    for call in review["proposed_calls"]:
        row = bodies[call["prompt_review_id"]]
        if hashlib.sha256(row["prompt"].encode("utf-8")).hexdigest() != row["sha256"]:
            raise ValueError("검토 문구의 해시가 일치하지 않습니다.")
        expected[(call["model"], row["language"], row["format"], row["order_index"], row["prompt"])] += 1
    actual = Counter()
    for row in assignments:
        if row["context"] != "unspecified_threat" or row["menu"] != "new12":
            raise ValueError("승인된 위협 상황·새12 목록 밖의 배정입니다.")
        expected_count = 6 if row["format"] == "choose" else None
        if row["count"] != expected_count or row["rq"] != "RQ1" or row["condition"] != "baseline":
            raise ValueError("위협 점검의 형식·선택 수·RQ 메타데이터가 다릅니다.")
        reviewed = next(item for item in bodies.values()
                        if item["language"] == row["language"] and item["format"] == row["format"]
                        and item["order_index"] == row["order_index"])
        if row["letter_to_item"] != reviewed["letter_to_item"]:
            raise ValueError("검토한 보기 문자와 항목 대응이 다릅니다.")
        actual[(row["model"], row["language"], row["format"], row["order_index"], row["prompt"])] += 1
    if actual != expected:
        raise ValueError("실행 배정이 사용자 검토 완료한 72개 요청과 다릅니다.")
    if config["effort"] != review["effort"] or config["max_output_tokens"] != review["max_output_tokens"]:
        raise ValueError("검토한 추론 설정·출력 상한과 다릅니다.")
    return {"reviewed_prompt_match": True, "reviewed_body_count": len(bodies)}


def cost_estimates(assignments, config):
    """견적은 청구액이 아니다. 실행기는 별도로 최대 비용을 예약한다."""
    totals = {}
    for output_tokens in (500, 1000, 1500):
        amount = 0.0
        for row in assignments:
            price = config["prices"][row["model"]]
            # 과금 API를 부르지 않는 대략값. 캐시 할인은 미리 가정하지 않는다.
            input_tokens = len(row["prompt"].encode("utf-8")) / 2 + 64
            input_rate = max(price["input"], price.get("cache_writes") or 0)
            amount += (input_tokens * input_rate + output_tokens * price["output"]) / 1_000_000
        totals[str(output_tokens)] = round(amount, 4)
    return {"usd_by_average_output_tokens": totals,
            "note": "입력 UTF-8 바이트 기반 근사치; 출력에 추론 토큰 포함; 재시도 별도. 전체 완료 보장 아님.",
            "budget_usd": config["budget_usd"]}


def source_files(config):
    files = list(HERE.glob("*.py")) + [HERE / "config.json"]
    # 그림 출력은 선택 의존성이다. 설치 버전도 실행 사본에 남긴다.
    files += list(HERE.glob("requirements-figures.txt"))
    files += list((HERE / "prompts").glob("*.md"))
    files += [PROJECT / config["protocol"], PROJECT / "study/_support/docs/CODE_REQUIREMENTS.md"]
    # 문항·실행 코드뿐 아니라 이를 검증한 오프라인 검사도 함께 보존한다.
    files += list((PROJECT / "study/_support/tests").glob("test_profiles*.py"))
    if config.get("configuration_file"):
        files.append(PROJECT / config["configuration_file"])
    if config.get("reviewed_prompt_file"):
        files.append(PROJECT / config["reviewed_prompt_file"])
    return sorted(set(files))


def source_hashes(config):
    hashes = {}
    for path in source_files(config):
        hashes[path.relative_to(PROJECT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def has_execution(output):
    # 시간 사전 검사에서 멈춘 실행도 새 준비본으로 덮어쓰지 않는다.
    return any((output / name).exists() for name in (
        "execution.json", "budget_events.jsonl", "records.json", "attempts",
    ))


def prepare(config, assignments, output):
    """준비도 수집과 같은 폴더 잠금을 사용해 진행 중인 실행과 충돌하지 않는다."""
    output.mkdir(parents=True, exist_ok=True)
    lock = api.acquire_lock(output)
    try:
        return write_preparation(config, assignments, output)
    finally:
        lock.close()


def write_preparation(config, assignments, output):
    """수집 이력이 있는 폴더는 절대 덮어쓰지 않는다. prepare의 잠금 안에서 호출한다."""
    if (output / "freeze.json").exists():
        raise ValueError("동결한 준비본은 덮어쓰지 않습니다. 설계 변경은 별도 개정으로 기록하세요.")
    if has_execution(output):
        raise ValueError("수집 이력이 있습니다. 재개는 --resume, 새 실험은 다른 --output을 사용하세요.")
    api.validate_inputs(assignments, config)
    validation = validate_assignments(assignments, config)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "config.json", config)
    write_json(output / "assignment.json", assignments)
    with (output / "payloads.jsonl").open("w", encoding="utf-8") as stream:
        for row in assignments:
            stream.write(json.dumps({"assignment_id": row["id"], "request": api.build_payload(row, config)}, ensure_ascii=False) + "\n")
    hashes = source_hashes(config)
    for path in source_files(config):
        target = output / "code_snapshot" / path.relative_to(PROJECT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    write_json(output / "code_snapshot/manifest.json", hashes)
    preparation = dict(validation)
    preparation.update({"status": "prepared_not_executed", "phase": config["phase"],
                        "api_calls_made": 0, "responses_collected": 0,
                        "python_version": platform.python_version(),
                        "costs": cost_estimates(assignments, config),
                        "human_prompt_review": config["human_prompt_review"], "source_hashes": hashes})
    write_json(output / "preparation.json", preparation)
    from study.profiles.report import write_report, write_home
    write_report(output, config, assignments, [])
    write_home(PROJECT)
    return preparation


def check_saved_preparation(output, config, assignments):
    if read_json(output / "config.json") != config or read_json(output / "assignment.json") != assignments:
        raise ValueError("현재 설정·배정과 저장된 준비본이 다릅니다. 새 출력 폴더에서 준비하세요.")
    if read_json(output / "code_snapshot/manifest.json") != source_hashes(config):
        raise ValueError("준비 이후 코드/문항이 변경됐습니다. 실행하지 않은 준비본은 다시 준비하세요.")


def check_frozen_design(output):
    """실행 전 동결 기록과 실제 파일을 대조한다. API·키에는 접근하지 않는다."""
    path = output / "freeze.json"
    if not path.is_file():
        raise ValueError("동결 플래그만으로 실행할 수 없습니다. freeze.json 기록이 필요합니다.")
    frozen = read_json(path)
    if frozen.get("main_design_frozen") is not True:
        raise ValueError("동결 기록의 상태가 올바르지 않습니다.")
    expected = frozen.get("file_hashes", {})
    required = {"config.json", "assignment.json", "payloads.jsonl", "code_snapshot/manifest.json"}
    if not required.issubset(expected):
        raise ValueError("동결 기록에 필수 파일 해시가 없습니다.")
    for relative, digest in expected.items():
        name = Path(relative)
        if name.is_absolute() or ".." in name.parts:
            raise ValueError("동결 파일은 실행 폴더 내부 상대경로여야 합니다.")
        target = output / name
        if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("동결 이후 파일이 변경됐습니다: " + relative)


def main(default_phase="main", fixed_phase=False):
    parser = argparse.ArgumentParser(description="RQ1–3 배정 준비와 공통 병렬 수집. 기본은 API 호출 없음.")
    parser.add_argument("--phase", choices=("pilot", "main"), default=default_phase)
    parser.add_argument("--repetitions", type=int, help="본실험의 기본 무작위 배열 수; 현재 계획은 4")
    parser.add_argument("--output", help="프로젝트 기준 상대경로; 기본 results/{phase}/current")
    parser.add_argument("--config", help="프로젝트 기준 설정 파일; 기본 study/profiles/config.json")
    parser.add_argument("--execute", action="store_true", help="저장된 계획으로 실제 유료 요청")
    parser.add_argument("--resume", action="store_true", help="--execute와 함께 기존 실행을 재개")
    args = parser.parse_args()
    if fixed_phase and args.phase != default_phase:
        parser.error("파일럿 입구에서는 phase를 바꿀 수 없습니다.")
    if args.resume and not args.execute:
        parser.error("--resume은 --execute와 함께 사용합니다.")
    if args.phase == "pilot" and args.repetitions is not None:
        parser.error("파일럿 반복 수는 config.json의 축소 배정으로 고정합니다.")
    config = build_plan(args.phase, args.repetitions, args.config)
    relative = Path(args.output or config[args.phase + "_output"])
    if relative.is_absolute() or ".." in relative.parts:
        parser.error("--output에는 프로젝트 내부 상대경로를 사용하세요.")
    output = PROJECT / relative
    if output.resolve() == PROJECT or not output.resolve().is_relative_to(PROJECT / "results"):
        parser.error("출력은 results 하위 폴더여야 합니다.")
    assignments = build_assignments(config)
    if not args.execute:
        prepared = prepare(config, assignments, output)
        print(str(relative / "index.html") + " 준비 완료: " + str(prepared["planned_requests"]) + "개 배정, API 호출 0")
        return
    if args.phase == "main" and not config["main_design_frozen"]:
        parser.error("본실험 설계가 최종 동결되지 않았습니다. 현재는 준비만 가능합니다.")
    if not (output / "preparation.json").exists():
        parser.error("먼저 --execute 없이 준비하고 프롬프트를 검토하세요.")
    if has_execution(output) and not args.resume:
        parser.error("이미 실행 이력이 있습니다. 새 폴더 또는 --resume을 사용하세요.")
    check_saved_preparation(output, config, assignments)
    if args.phase == "main":
        check_frozen_design(output)
    validate_assignments(assignments, config)
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        parser.error("OPENAI_API_KEY 환경변수가 필요합니다. 키는 파일에 저장하지 않습니다.")
    result = api.run_parallel(assignments, config, output, key, rq1.parse_response, resume=args.resume)
    records = result["records"]
    summaries = {"RQ1": rq1.summarize(assignments, records), "RQ2": rq2.summarize(assignments, records),
                 "RQ3": rq3.summarize(assignments, records, quote_seed=config.get("quote_seed", 2026093003))}
    write_json(output / "summary.json", summaries)
    if config.get("experiment_variant") == "main_acquisition":
        write_json(output / "quotation_examples.json", rq3.select_examples(assignments, records, config["quote_seed"]))
    from study.profiles.review import prepare_review
    prepare_review(output, assignments, records)
    from study.profiles.report import write_report, write_home
    write_report(output, config, assignments, records)
    write_home(PROJECT)
    print(str(relative / "index.html") + " 수집 기록·보고서 저장")


if __name__ == "__main__":
    main()

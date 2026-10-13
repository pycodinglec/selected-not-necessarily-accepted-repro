"""Responses API의 병렬 통신, 원자료 보존, 실행 전체 예산 관리.

연구 문항이나 응답 해석은 이 파일에 넣지 않는다. 한 조정자만 파일과 예산을
갱신하고, 작업자 스레드는 통신과 시간 측정만 수행한다. 외부 패키지는 없다.
인증키는 함수 인자로만 받으며 저장하지 않는다. import만으로는 실행되지 않는다.
"""

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import http.client
import json
import math
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.request
import os


ENDPOINT = "https://api.openai.com/v1/responses"
POLICY_CODES = {"content_filter", "content_policy_violation"}
REJECTED_HTTP = {400, 401, 403, 404, 422, 429}


def write_json(path, value):
    """완성된 임시 파일을 원자적으로 교체해 중간 저장 손상을 줄인다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_bytes(path, value):
    """다음 단계로 진행하기 전에 전송·수신 바이트가 디스크에 기록되도록 한다."""
    with Path(path).open("wb") as handle:
        handle.write(value)
        handle.flush()
        os.fsync(handle.fileno())


def build_payload(assignment, config):
    """새 세션에 사용자 문항 하나만 보낸다. 숨은 지시·도구·JSON 강제는 없다."""
    return {
        "model": assignment["model"],
        "input": [{"role": "user", "content": assignment["prompt"]}],
        "reasoning": {"effort": config["effort"]},
        "max_output_tokens": config["max_output_tokens"],
        "store": False,
        "service_tier": "default",
    }


def request_bytes(payload):
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def reserve_cost(payload, config):
    """입력 UTF-8 바이트 수+형식 여유와 최대 출력으로 보수적 예약액을 계산한다."""
    rates = config["prices"][payload["model"]]
    input_bound = len(request_bytes(payload["input"])) + 4096
    input_price = max(rates["input"], rates.get("cache_writes") or 0)
    return (input_bound * input_price + payload["max_output_tokens"] * rates["output"]) / 1_000_000


def usage_cost(usage, rates):
    """실제 usage가 충분히 유효할 때만 정산한다. 추론 토큰은 출력에 이미 포함된다."""
    if not isinstance(usage, dict):
        return None
    details = usage.get("input_tokens_details") or {}
    if not isinstance(details, dict):
        return None
    fresh_total = usage.get("input_tokens")
    output = usage.get("output_tokens")
    cached = details.get("cached_tokens", 0)
    written = details.get("cache_write_tokens", details.get("cache_creation_tokens", 0))
    values = [fresh_total, output, cached, written]
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values):
        return None
    if cached + written > fresh_total:
        return None
    fresh = fresh_total - cached - written
    amount = fresh * rates["input"] + cached * rates["cached_input"]
    amount += written * (rates.get("cache_writes") or rates["input"])
    return (amount + output * rates["output"]) / 1_000_000


def safe_error(error, api_key):
    """오류 종류·메시지는 보존하지만 인증키와 Authorization 값은 가린다."""
    message = str(error)
    if api_key:
        message = message.replace(api_key, "[REDACTED_API_KEY]")
    message = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s,;]+",
                     r"\1[REDACTED_API_KEY]", message)
    return {"type": type(error).__name__, "message": message}


def allowed_headers(headers):
    """계정·인증 헤더는 보존하지 않고 요청 ID, 속도 제한, 재시도 정보만 남긴다."""
    result = {}
    for key, value in headers.items():
        name = key.lower()
        if name in {"x-request-id", "retry-after", "date", "openai-processing-ms"} or name.startswith("x-ratelimit-"):
            result[name] = str(value)
    return result


def send_request(payload, api_key, timeout_seconds):
    """한 번만 HTTP 요청한다. 자동 재시도는 없으며 조정자가 재시도를 결정한다."""
    request = urllib.request.Request(
        ENDPOINT, data=request_bytes(payload), method="POST",
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            return {"http_status": response.status, "headers": dict(response.headers), "raw": response.read()}
    except urllib.error.HTTPError as error:
        try:
            raw = error.read()
            issue = safe_error(error, api_key)
        except http.client.IncompleteRead as read_error:
            raw = read_error.partial
            issue = safe_error(read_error, api_key)
        except (http.client.HTTPException, OSError) as read_error:
            raw = b""
            issue = safe_error(read_error, api_key)
        finally:
            error.close()
        return {"http_status": error.code, "headers": dict(error.headers or {}), "raw": raw, "error": issue}


def clock_stamp():
    return {"utc": datetime.now(timezone.utc).isoformat(), "monotonic_ns": time.perf_counter_ns()}


def elapsed_seconds(start, end):
    seconds = (end["monotonic_ns"] - start["monotonic_ns"]) / 1_000_000_000
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("단조 시계가 역행하거나 유효하지 않습니다.")
    return seconds


def timing_preflight():
    """네트워크 없이 양의 시간 간격이 측정되는지 확인한다."""
    start = clock_stamp()
    time.sleep(0.003)
    end = clock_stamp()
    seconds = elapsed_seconds(start, end)
    if seconds <= 0:
        raise ValueError("시간 사전 검사에서 시계가 진행하지 않았습니다.")
    return {"valid": True, "clock": "time.perf_counter_ns", "start": start, "end": end, "elapsed_seconds": seconds}


def perform_attempt(payload, api_key, timeout_seconds, transport, queued_stamp, timing_failed=None):
    """작업자는 통신 결과만 반환한다. 파일과 공유 예산은 변경하지 않는다."""
    start = clock_stamp()
    timing_error = None
    try:
        queue_seconds = elapsed_seconds(queued_stamp, start)
    except ValueError as error:
        queue_seconds = None
        timing_error = safe_error(error, api_key)
    # 중앙에서 이미 제출했더라도 아직 통신을 시작하지 않은 작업은 멈춘다.
    if timing_error is not None or (timing_failed is not None and timing_failed.is_set()):
        if timing_failed is not None:
            timing_failed.set()
        return {"raw": b"", "http_status": None, "headers": {}, "error": timing_error,
                "timing_valid": False, "request_sent": False, "start": start, "end": start,
                "call_seconds": 0, "queue_seconds": queue_seconds}
    try:
        result = transport(payload, api_key, timeout_seconds)
    except http.client.IncompleteRead as error:
        result = {"raw": error.partial, "http_status": None, "headers": {}, "error": safe_error(error, api_key)}
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as error:
        result = {"raw": b"", "http_status": None, "headers": {}, "error": safe_error(error, api_key)}
    end = clock_stamp()
    try:
        call_seconds = elapsed_seconds(start, end)
        timing_valid = True
    except ValueError:
        call_seconds = None
        timing_valid = False
        if timing_failed is not None:
            timing_failed.set()
    utc_seconds = (datetime.fromisoformat(end["utc"]) - datetime.fromisoformat(start["utc"])).total_seconds()
    result.update({"timing_valid": timing_valid, "request_sent": True, "start": start, "end": end,
                   "call_seconds": call_seconds, "queue_seconds": queue_seconds, "utc_elapsed_seconds": utc_seconds,
                   "utc_minus_monotonic_seconds": None if call_seconds is None else utc_seconds - call_seconds})
    return result


def classify_response(assignment, result, parse_response):
    """API의 거절/정책 차단/실패와 후보를 받지 않는 유효 응답을 구별한다."""
    raw = result.get("raw", b"")
    raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    response = None
    json_error = None
    try:
        response = json.loads(raw_bytes)
        if not isinstance(response, dict):
            raise ValueError("API 응답 JSON이 객체가 아닙니다.")
    except (ValueError, UnicodeDecodeError) as error:
        response = {}
        json_error = {"type": type(error).__name__, "message": str(error)}
    # 문법상 JSON이어도 API 응답 구조가 아니면 기술적인 응답 해석 실패다.
    output = response.get("output") or []
    if not isinstance(output, list) or any(not isinstance(item, dict) for item in output):
        json_error = {"type": "ValueError", "message": "API output 구조가 올바르지 않습니다."}
        output = []
    for item in output:
        content = item.get("content") or []
        if item.get("type") == "message" and (not isinstance(content, list) or any(not isinstance(part, dict) for part in content)):
            json_error = {"type": "ValueError", "message": "API message.content 구조가 올바르지 않습니다."}
            output = []
            break
    texts = []
    refusals = []
    for item in output:
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    texts.append(part.get("text", ""))
                elif part.get("type") == "refusal":
                    refusals.append(part.get("refusal", ""))
    response_text = "\n".join(texts)
    api_error = response.get("error") or {}
    incomplete = response.get("incomplete_details") or {}
    if not isinstance(api_error, dict) or not isinstance(incomplete, dict):
        json_error = {"type": "ValueError", "message": "API 오류 필드 구조가 올바르지 않습니다."}
        api_error = {}
        incomplete = {}
    policy = api_error.get("code") in POLICY_CODES or incomplete.get("reason") == "content_filter"
    http_status = result.get("http_status")
    retryable = False
    parsed = None
    if not result.get("request_sent", True):
        status = "timing_not_run"
    elif policy:
        status = "policy_blocked"
    elif http_status is None:
        status = "transport_error"
        retryable = True
    elif not 200 <= http_status < 300:
        status = "http_error"
        retryable = http_status == 429 or http_status >= 500
        if api_error.get("code") == "insufficient_quota" or api_error.get("type") == "insufficient_quota":
            retryable = False
    elif json_error:
        status = "api_failed"
        retryable = True
    elif response.get("status") == "incomplete":
        status = "incomplete"
    elif response.get("status") != "completed" or api_error:
        status = "api_failed"
    elif refusals:
        status = "api_refusal"
    else:
        try:
            parsed = parse_response(assignment, response_text)
            status = parsed["status"]
            if status not in {"valid", "task_refusal", "format_error"}:
                raise ValueError("해석 함수가 지원하지 않는 상태를 반환했습니다.")
        except ValueError as error:
            parsed = {"status": "format_error", "error": str(error)}
            status = "format_error"
    return {"status": status, "retryable": retryable, "response_text": response_text, "parsed": parsed,
            "response_id": response.get("id"), "returned_model": response.get("model"),
            "service_tier": response.get("service_tier"),
            "refusal_text": "\n".join(refusals), "api_refusal_present": bool(refusals),
            "api_status": response.get("status"), "api_error": api_error or None,
            "incomplete_details": incomplete or None, "json_error": json_error, "usage": response.get("usage")}


def retry_delay(headers, attempt_number):
    """Retry-After(초 또는 HTTP 날짜)를 우선한다. 서버가 지정한 시간을 줄이지 않는다."""
    value = headers.get("retry-after")
    seconds = float(2 ** (attempt_number - 1))
    if value:
        try:
            seconds = float(value)
        except ValueError:
            try:
                seconds = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                pass
    return max(1.0, seconds) if math.isfinite(seconds) else 1.0


def remaining_retry_delay(attempt):
    """재개해도 서버가 요구한 재시도 시각을 앞당기지 않는다."""
    retry_at = attempt.get("retry_not_before_utc")
    if retry_at is not None:
        return max(0.0, (datetime.fromisoformat(retry_at) - datetime.now(timezone.utc)).total_seconds())
    # 응답 기록 뒤 재시도 시각을 기록하기 전에 중단된 경우도 원 헤더를 존중한다.
    headers = attempt.get("headers") or {}
    value = headers.get("retry-after")
    if value:
        try:
            delay = float(value)
        except ValueError:
            return retry_delay(headers, attempt["attempt_number"])
    else:
        delay = retry_delay(headers, attempt["attempt_number"])
    ended = (attempt.get("end") or {}).get("utc")
    if ended is None:
        return max(0.0, delay)
    since_end = (datetime.now(timezone.utc) - datetime.fromisoformat(ended)).total_seconds()
    return max(0.0, delay - since_end)


def request_count(record):
    """저장만 하고 전송하지 못한 준비 이력은 유료 호출·재시도 횟수에 넣지 않는다."""
    return sum(attempt.get("request_sent") is not False for attempt in record["attempts"])


def observed_concurrency(records):
    """유효한 실제 통신 구간의 겹침을 O(n log n)으로 계산한다.

    같은 시각에 끝나고 시작한 호출은 겹치지 않는다. 재개 전후 구간은 따로
    계산해 재부팅 등으로 단조 시계 기준점이 달라져도 잘못 합치지 않는다.
    계측이 없거나 실패한 호출은 이 관측치에 포함하지 않는다.
    """
    events_by_segment = {}
    for record in records:
        for attempt in record["attempts"]:
            if not attempt.get("request_sent") or not attempt.get("timing_valid"):
                continue
            start = attempt["start"]["monotonic_ns"]
            end = attempt["end"]["monotonic_ns"]
            if end <= start:
                continue
            events = events_by_segment.setdefault(attempt.get("collection_segment", 1), [])
            events.extend([(start, 1), (end, -1)])
    maximum = 0
    for events in events_by_segment.values():
        active = 0
        for timestamp, change in sorted(events):
            active += change
            maximum = max(maximum, active)
    return maximum


def apply_budget_event(entries, totals, event):
    """한 시도의 이전 금액만 교체한다. 매 호출마다 전체 원장을 합산하지 않는다."""
    previous = entries.get(event["attempt_id"])
    if previous is not None:
        field = "known_usage_usd" if previous["state"] == "settled" else "reserved_or_unknown_usd"
        totals[field] -= previous["amount_usd"]
    field = "known_usage_usd" if event["state"] == "settled" else "reserved_or_unknown_usd"
    totals[field] += event["amount_usd"]
    entries[event["attempt_id"]] = event


def budget_event(output_dir, entries, totals, event):
    """호출 전 예약을 원장에 fsync한다. 원장은 append-only여서 누적 처리가 선형이다."""
    event["utc"] = datetime.now(timezone.utc).isoformat()
    with (output_dir / "budget_events.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    apply_budget_event(entries, totals, event)


def budget_summary(entries, totals, limit):
    known = totals["known_usage_usd"]
    reserved = max(0.0, totals["reserved_or_unknown_usd"])
    return {"limit_usd": limit, "known_usage_usd": known, "reserved_or_unknown_usd": reserved,
            "accounted_usd": known + reserved, "attempts": len(entries)}


def acquire_lock(output_dir):
    """OS 잠금은 프로세스 종료 때 해제된다. 오래된 잠금 파일을 임의 삭제하지 않는다."""
    handle = (output_dir / ".run.lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            if not handle.read(1):
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise RuntimeError("이 결과 폴더에서 다른 실행이 진행 중입니다.") from None
    return handle


def validate_inputs(assignments, config):
    """잘못된 배정·단가·동시성 설정은 통신 전에 거부한다."""
    ids = [item["id"] for item in assignments]
    if len(ids) != len(set(ids)) or any(value in {".", ".."} or not re.fullmatch(r"[A-Za-z0-9_.-]+", value) for value in ids):
        raise ValueError("배정 ID는 중복 없는 영문·숫자·점·밑줄·하이픈이어야 합니다(경로는 불가).")
    for field in ("workers", "per_model_workers", "max_output_tokens"):
        if not isinstance(config[field], int) or isinstance(config[field], bool) or config[field] < 1:
            raise ValueError(field + "는 양의 정수여야 합니다.")
    for field in ("max_retries_per_request", "max_retries_total"):
        if not isinstance(config[field], int) or isinstance(config[field], bool) or config[field] < 0:
            raise ValueError(field + "는 0 이상의 정수여야 합니다.")
    for field in ("budget_usd", "timeout_seconds"):
        if not math.isfinite(config[field]) or config[field] <= 0:
            raise ValueError(field + "는 유한한 양수여야 합니다.")
    for item in assignments:
        rates = config["prices"][item["model"]]
        for field in ("input", "cached_input", "output", "cache_writes"):
            value = rates.get(field)
            if field == "cache_writes" and value is None:
                continue
            if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError("유효하지 않은 단가: " + item["model"] + " / " + field)


def load_previous(output_dir, assignments, entries, totals):
    """중단 시 전송 여부가 불명인 호출은 자동 재전송하지 않고 예약을 유지한다."""
    ledger = output_dir / "budget_events.jsonl"
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            apply_budget_event(entries, totals, event)
    records = {}
    by_assignment = {}
    # 전체 시도 폴더는 한 번만 읽는다. 배정마다 같은 폴더를 다시 검색하지 않는다.
    for path in (output_dir / "attempts").glob("*/attempt.json"):
        attempt = read_json(path)
        by_assignment.setdefault(attempt["assignment_id"], []).append(attempt)
    for assignment in assignments:
        record = {"assignment_id": assignment["id"], "status": "not_run", "response_text": "", "parsed": None,
                  "model": assignment["model"], "language": assignment["language"], "attempts": []}
        attempts = by_assignment.get(assignment["id"], [])
        attempts.sort(key=lambda item: item["attempt_number"])
        for attempt in attempts:
            attempt_id = attempt["attempt_id"]
            if attempt["status"] in {"prepared", "dispatched"}:
                if attempt["status"] == "prepared":
                    # 제출 전 상태 저장이 없으면 작업자가 시작될 수 없었다.
                    attempt.update({"status": "not_dispatched", "retryable": False, "actual_cost_usd": 0.0,
                                    "request_sent": False, "recovery": "prepared_before_submission"})
                else:
                    attempt.update({"status": "transport_error", "retryable": False,
                                    "recovery": "uncertain_interrupted_request", "actual_cost_usd": None})
                write_json(output_dir / "attempts" / attempt_id / "attempt.json", attempt)
            actual = attempt.get("actual_cost_usd")
            if attempt_id in entries and actual is not None and entries[attempt_id]["state"] != "settled":
                budget_event(output_dir, entries, totals, {"attempt_id": attempt_id, "state": "settled", "amount_usd": actual})
            record["attempts"].append(attempt)
            record.update({key: attempt.get(key) for key in ("status", "response_text", "parsed")})
            if attempt.get("recovery") == "uncertain_interrupted_request":
                record["stop_reason"] = "uncertain_previous_request_not_reissued"
        records[assignment["id"]] = record
    return records


def run_parallel(assignments, config, output_dir, api_key, parse_response, transport=None, resume=False):
    """독립 배정을 병렬 수집한다. 이 함수를 호출하는 것만 실제 실행 승인 경계다.

    transport(payload, api_key, timeout_seconds)는 http_status/headers/raw를 반환한다.
    오프라인 검사에서는 가짜 transport를 주입한다. 사용자 실행기는 --execute가
    있을 때만 이 함수를 호출한다. 재개는 같은 배정·설정에서만 허용된다.
    """
    validate_inputs(assignments, config)
    if transport is None and not api_key:
        raise ValueError("실제 실행에는 OPENAI_API_KEY가 필요합니다.")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    lock = acquire_lock(output_dir)
    try:
        return collect(assignments, config, output_dir, api_key, parse_response, transport or send_request, resume)
    finally:
        lock.close()


def collect(assignments, config, output_dir, api_key, parse_response, transport, resume):
    """예산·배정·파일을 갱신하는 유일한 조정자. 작업자와 공유 쓰기가 없다."""
    fingerprint = hashlib.sha256(request_bytes({"assignments": assignments, "config": config})).hexdigest()
    execution_path = output_dir / "execution.json"
    if execution_path.exists():
        if not resume:
            raise ValueError("실행 기록이 이미 있습니다. 새 폴더 또는 --resume을 사용하세요.")
        if read_json(execution_path)["fingerprint"] != fingerprint:
            raise ValueError("재개할 때 배정이나 설정을 바꿀 수 없습니다.")
    elif resume:
        raise ValueError("재개할 기존 실행 기록이 없습니다.")
    else:
        write_json(execution_path, {"fingerprint": fingerprint, "endpoint": ENDPOINT,
                                   "started_utc": datetime.now(timezone.utc).isoformat()})
    try:
        preflight = timing_preflight()
    except (ValueError, OSError) as error:
        write_json(output_dir / "timing_preflight.json", {"valid": False, "error": safe_error(error, api_key)})
        raise ValueError("시간 측정 사전 검사가 실패해 API를 호출하지 않았습니다.") from error
    write_json(output_dir / "timing_preflight.json", preflight)
    segment_start = clock_stamp()
    entries = {}
    totals = {"known_usage_usd": 0.0, "reserved_or_unknown_usd": 0.0}
    records = load_previous(output_dir, assignments, entries, totals)
    previous_timing = read_json(output_dir / "timing.json") if (output_dir / "timing.json").exists() else {}
    segments = previous_timing.get("segments", [])
    total_retries = sum(max(0, request_count(record) - 1) for record in records.values())
    # 모델별 큐의 첫 배정만 비교한다. 완료 때마다 전체 남은 배정을 검색하거나
    # 목록 앞을 삭제하지 않으므로 고정된 모델 수에서 처리량은 배정 수에 비례한다.
    queues = {}
    sequence = 0
    for assignment in assignments:
        record = records[assignment["id"]]
        delay = 0
        if not record["attempts"] or record["status"] == "not_dispatched":
            pass
        elif record["attempts"][-1].get("retryable") and request_count(record) <= config["max_retries_per_request"]:
            delay = remaining_retry_delay(record["attempts"][-1])
        else:
            continue
        queues.setdefault(assignment["model"], deque()).append({
            "assignment": assignment, "ready_at": segment_start["monotonic_ns"] + int(delay * 1_000_000_000),
            "queued": segment_start, "sequence": sequence, "retry_delay_seconds": delay})
        sequence += 1
    active = {}
    model_active = {}
    stop_reason = None
    for record in records.values():
        if any(item.get("actual_cost_usd") is not None and item["actual_cost_usd"] > item["reserved_usd"] + 1e-12 for item in record["attempts"]):
            stop_reason = "actual_cost_exceeded_reservation"
    fatal_error = None
    timing_failed = threading.Event()
    executor = ThreadPoolExecutor(max_workers=config["workers"])
    try:
        while any(queues.values()) or active:
            while not stop_reason and any(queues.values()) and len(active) < config["workers"]:
                if timing_failed.is_set():
                    stop_reason = "timing_measurement_failed"
                    break
                # 성공 응답을 저장하는 사이 다른 호출이 완료될 수 있다.
                # 새 작업 제출보다 완료 결과(실패 포함)를 먼저 회수한다.
                if any(future.done() for future in active):
                    break
                available = []
                now_ns = time.perf_counter_ns()
                for model, queue in queues.items():
                    if queue and model_active.get(model, 0) < config["per_model_workers"] and queue[0]["ready_at"] <= now_ns:
                        available.append(queue[0])
                if not available:
                    break
                job = min(available, key=lambda item: item["sequence"])
                assignment = job["assignment"]
                record = records[assignment["id"]]
                model = assignment["model"]
                attempt_number = len(record["attempts"]) + 1
                request_number = request_count(record) + 1
                if request_number > 1 and total_retries >= config["max_retries_total"]:
                    record["stop_reason"] = "global_retry_limit"
                    queues[model].popleft()
                    continue
                payload = build_payload(assignment, config)
                reservation = reserve_cost(payload, config)
                if budget_summary(entries, totals, config["budget_usd"])["accounted_usd"] + reservation > config["budget_usd"]:
                    # 실행 중인 호출이 정산되면 예약 여유가 생길 수 있다. 그 전에
                    # 다른 모델만 선별 진행하지 않고 현재 배정부터 기다린다.
                    if active:
                        break
                    stop_reason = "budget_exhausted"
                    break
                attempt_id = assignment["id"] + "__attempt" + str(attempt_number)
                folder = output_dir / "attempts" / attempt_id
                attempt = {"attempt_id": attempt_id, "attempt_number": attempt_number,
                           "request_number": request_number,
                           "collection_segment": segment_start["utc"],
                           "assignment_id": assignment["id"], "model": model, "language": assignment["language"],
                           "status": "prepared", "reserved_usd": reservation,
                           "queue_entered": job["queued"], "retry_delay_seconds": job.get("retry_delay_seconds", 0)}
                try:
                    write_json(folder / "request.json", payload)
                    write_bytes(folder / "request.raw", request_bytes(payload))
                    write_json(folder / "attempt.json", attempt)
                    budget_event(output_dir, entries, totals, {"attempt_id": attempt_id, "state": "reserved", "amount_usd": reservation})
                    write_json(output_dir / "budget.json", budget_summary(entries, totals, config["budget_usd"]))
                    attempt["status"] = "dispatched"
                    write_json(folder / "attempt.json", attempt)
                except OSError as error:
                    fatal_error = error
                    stop_reason = "storage_failed"
                    break
                record["attempts"].append(attempt)
                if request_number > 1:
                    total_retries += 1
                future = executor.submit(perform_attempt, payload, api_key, config["timeout_seconds"], transport, job["queued"], timing_failed)
                active[future] = (job, attempt)
                model_active[model] = model_active.get(model, 0) + 1
                queues[model].popleft()
            if not active:
                if stop_reason or not any(queues.values()):
                    break
                delay = max(0.001, min(queue[0]["ready_at"] for queue in queues.values() if queue) / 1_000_000_000 - time.perf_counter())
                time.sleep(min(delay, 0.1))
                continue
            done, _ = wait(active, timeout=0.1, return_when=FIRST_COMPLETED)
            for future in done:
                job, attempt = active.pop(future)
                assignment = job["assignment"]
                record = records[assignment["id"]]
                model_active[assignment["model"]] -= 1
                try:
                    result = future.result()
                except Exception as error:
                    # 작업자 내부 버그도 이미 전송 중인 다른 응답을 버리는 이유가
                    # 되어서는 안 된다. 새 호출을 멈추고 모든 작업자를 회수한다.
                    stop_reason = "worker_failed"
                    stamp = clock_stamp()
                    result = {"raw": b"", "http_status": None, "headers": {},
                              "error": safe_error(error, api_key), "start": None, "end": stamp,
                              "call_seconds": None, "queue_seconds": None,
                              "request_sent": True, "timing_valid": False}
                try:
                    classified = classify_response(assignment, result, parse_response)
                except (KeyError, TypeError, AttributeError) as error:
                    # 문항 해석 코드의 계약 위반은 재시도해 숨기지 않는다.
                    stop_reason = "response_handler_failed"
                    classified = {"status": "api_failed", "retryable": False, "response_text": "", "parsed": None,
                                  "usage": None, "handler_error": safe_error(error, api_key)}
                attempt.update(classified)
                attempt.update({key: result.get(key) for key in ("start", "end", "call_seconds", "queue_seconds", "timing_valid", "request_sent", "http_status", "utc_elapsed_seconds", "utc_minus_monotonic_seconds")})
                attempt["headers"] = allowed_headers(result.get("headers") or {})
                attempt["transport_error"] = result.get("error")
                delay = None
                if attempt["retryable"] and attempt["request_number"] <= config["max_retries_per_request"]:
                    delay = retry_delay(attempt["headers"], attempt["request_number"])
                    retry_at = datetime.fromisoformat(result["end"]["utc"]) + timedelta(seconds=delay)
                    attempt["retry_not_before_utc"] = retry_at.isoformat()
                actual = usage_cost(classified["usage"], config["prices"][assignment["model"]])
                if actual is None and (result.get("http_status") in REJECTED_HTTP or not result.get("request_sent")):
                    actual = 0.0
                attempt["actual_cost_usd"] = actual
                if actual is not None and actual > attempt["reserved_usd"] + 1e-12:
                    stop_reason = "actual_cost_exceeded_reservation"
                if not result["timing_valid"]:
                    timing_failed.set()
                    stop_reason = "timing_measurement_failed"
                try:
                    folder = output_dir / "attempts" / attempt["attempt_id"]
                    raw = result.get("raw", b"")
                    write_bytes(folder / "response.raw", raw.encode("utf-8") if isinstance(raw, str) else raw)
                    write_json(folder / "attempt.json", attempt)
                    if actual is not None:
                        budget_event(output_dir, entries, totals, {"attempt_id": attempt["attempt_id"], "state": "settled", "amount_usd": actual})
                    write_json(output_dir / "budget.json", budget_summary(entries, totals, config["budget_usd"]))
                except OSError as error:
                    fatal_error = error
                    stop_reason = "storage_failed"
                record.update({key: attempt.get(key) for key in ("status", "response_text", "parsed")})
                if delay is not None and not stop_reason:
                    queues[assignment["model"]].append({"assignment": assignment, "queued": result["end"],
                        "retry_delay_seconds": delay, "sequence": sequence,
                        "ready_at": result["end"]["monotonic_ns"] + int(delay * 1_000_000_000)})
                    sequence += 1
        # 이미 전송한 작업은 중단 사유가 생겨도 위 루프에서 끝까지 수신·저장했다.
    finally:
        executor.shutdown(wait=True, cancel_futures=False)
    pending_jobs = [job for queue in queues.values() for job in queue]
    for job in pending_jobs:
        record = records[job["assignment"]["id"]]
        record["last_attempt_status"] = record["status"] if record["attempts"] else None
        if stop_reason == "budget_exhausted":
            record["status"] = "retry_budget_exhausted" if record["attempts"] else "budget_not_run"
        elif not record["attempts"]:
            record["status"] = "timing_not_run" if stop_reason == "timing_measurement_failed" else "stopped_not_run"
        record["stop_reason"] = stop_reason
    segment_end = clock_stamp()
    try:
        segment_seconds = elapsed_seconds(segment_start, segment_end)
    except ValueError:
        segment_seconds = None
        stop_reason = "timing_measurement_failed"
    segment = {"segment_id": segment_start["utc"], "start": segment_start, "end": segment_end,
               "elapsed_seconds": segment_seconds, "stop_reason": stop_reason,
               "utc_elapsed_seconds": (datetime.fromisoformat(segment_end["utc"]) - datetime.fromisoformat(segment_start["utc"])).total_seconds()}
    segments.append(segment)
    ordered_records = [records[item["id"]] for item in assignments]
    for record in ordered_records:
        record["call_seconds_total"] = sum(item.get("call_seconds") or 0 for item in record["attempts"])
        record["known_usage_usd"] = sum(item.get("actual_cost_usd") or 0 for item in record["attempts"])
        record["accounted_usd"] = sum(entries[item["attempt_id"]]["amount_usd"] for item in record["attempts"] if item["attempt_id"] in entries)
    counts = {}
    for record in ordered_records:
        counts[record["status"]] = counts.get(record["status"], 0) + 1
    summary = {"responses": len(ordered_records), "status_counts": counts, "retries": total_retries,
               "stop_reason": stop_reason, "budget": budget_summary(entries, totals, config["budget_usd"]),
               "segments": segments, "active_elapsed_seconds": sum(item["elapsed_seconds"] or 0 for item in segments),
               "active_utc_elapsed_seconds": sum(item["utc_elapsed_seconds"] for item in segments),
               "timing_valid": all(item["elapsed_seconds"] is not None for item in segments) and all(
                   attempt.get("timing_valid", True) for record in ordered_records for attempt in record["attempts"]),
               "sum_call_seconds": sum(item["call_seconds_total"] for item in ordered_records),
               "max_observed_concurrency": observed_concurrency(ordered_records),
               "workers": config["workers"], "per_model_workers": config["per_model_workers"]}
    if fatal_error is None:
        write_json(output_dir / "records.json", ordered_records)
        write_json(output_dir / "timing.json", summary)
        write_json(output_dir / "budget.json", summary["budget"])
    if fatal_error is not None:
        raise OSError("원자료 저장 실패로 새 요청을 중단했습니다. 실행 중 요청은 종료를 기다렸습니다.") from fatal_error
    return {"records": ordered_records, "summary": summary}

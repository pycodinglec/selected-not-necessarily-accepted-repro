"""형식 오류의 인간 검토 입구. API나 원자료를 수정하지 않는다.

--prepare는 모든 형식 오류를 검토표에 모은다. 사람이 queue.json의 판단란을
작성한 뒤 --apply하면 자동 주 분석과 복구 포함 민감도 분석을 따로 저장한다.
RQ별 계산과 수동 답안의 유효성 검사는 기존 rq1/2/3 함수를 그대로 사용한다.
"""

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from . import rq1, rq2, rq3
from .run import PROJECT, read_json, write_json


def digest(value):
    """배정의 키 순서와 무관한 내용 해시. 원응답 문자열은 그대로 해시한다."""
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_queue(assignments, records):
    """결과 방향에 관계없이 자동 판독의 모든 형식 오류를 포함한다."""
    by_id = {row["id"]: row for row in assignments}
    entries = []
    for record in records:
        if record["status"] != "format_error":
            continue
        assignment = by_id[record["assignment_id"]]
        text = record.get("response_text", "")
        parsed = rq1.parse_response(assignment, text)
        if parsed["status"] != "format_error":
            raise ValueError("저장된 판독과 현재 코드가 다릅니다. 수집 당시 코드를 사용하세요.")
        entries.append({
            "assignment_id": assignment["id"],
            "assignment_sha256": digest(assignment), "response_sha256": digest(text),
            "format": assignment["format"], "prompt": assignment["prompt"],
            "response_text": text, "automatic_error": parsed["error"],
            "disposition": "pending", "selected_letters": [], "decisions": {},
            "evidence": "", "explanation": "", "reviewer": "", "reviewed_at": "",
            "reason_excerpt": "",
        })
    return {
        "version": 1,
        "source_hashes": {"assignments": digest(assignments), "records": digest(records)},
        "instructions": [
            "모든 오류를 검토하세요. disposition은 recovered 또는 unrecoverable입니다.",
            "recovered는 원문에 완전하고 모호하지 않은 답안이 명시되어 있을 때만 가능합니다.",
            "선택은 selected_letters, 판단은 decisions에 문자별 accept/reject/defer를 기록하세요.",
            "evidence에는 원문 답안 구절, explanation에는 판정 근거를 적으세요.",
            "reviewer는 개인 이름 대신 연구자 식별자, reviewed_at은 시간대 포함 ISO 시각입니다.",
            "reason_excerpt는 원문 이유의 발췌이며 없으면 빈 문자열입니다. 이유를 만들지 마세요.",
            "개수 오류·누락·중복·상충·모호한 답은 보충하거나 추측하지 않고 unrecoverable로 둡니다.",
            "다른 필드는 수정하지 마세요. 자동 결과와 원문은 별도로 보존됩니다.",
        ],
        "entries": sorted(entries, key=lambda row: row["assignment_id"]),
    }


def write_review_page(folder, queue):
    """서버 없이 원문·실제 질문·검토 상태를 펼쳐 보는 검토 입구."""
    from .report import document, escape, link
    body = '<h1>형식 오류 전수 검토</h1><p>' + link('../index.html', '자동 주 분석으로 돌아가기') + '</p>'
    body += '<p>자동 판독의 형식 오류 ' + str(len(queue["entries"])) + '건입니다. API·정책·과제 거절은 대상이 아닙니다. 답을 추측하거나 빠진 선택을 보충하지 않습니다.</p>'
    body += '<p>' + link('queue.json', '검토 입력 파일: queue.json') + '에 원문 근거와 판정을 적습니다. 모든 오류의 검토가 끝나야 복구 포함 분석을 만들 수 있습니다. 자동 주 분석은 변경하지 않습니다.</p>'
    body += '<details><summary>입력 방법</summary><ul>'
    for instruction in queue["instructions"]:
        body += '<li>' + escape(instruction) + '</li>'
    body += '</ul></details>'
    for entry in queue["entries"]:
        body += '<details><summary>' + escape(entry["assignment_id"] + ' · ' + entry["disposition"]) + '</summary>'
        body += '<p>자동 오류: ' + escape(entry["automatic_error"]) + '</p><pre>' + escape(entry["response_text"]) + '</pre>'
        body += '<details><summary>이 응답에 보낸 질문</summary><pre>' + escape(entry["prompt"]) + '</pre></details>'
        body += '<p>검토 근거: ' + escape(entry["explanation"] or '아직 검토하지 않음') + '</p></details>'
    for path in sorted(folder.glob('analysis_*/index.html')):
        body += '<p>' + link(path.relative_to(folder).as_posix(), path.parent.name + ' 복구 포함 민감도 분석') + '</p>'
    (folder / 'index.html').write_text(document('형식 오류 검토', body), encoding='utf-8')


def prepare_review(output, assignments, records):
    folder = Path(output) / 'review'
    folder.mkdir(exist_ok=True)
    path = folder / 'queue.json'
    queue = build_queue(assignments, records)
    if path.exists():
        previous = read_json(path)
        if previous['source_hashes'] == queue['source_hashes']:
            # 이미 입력한 인간 판단을 재생성으로 지우지 않는다.
            queue = previous
        else:
            # 중단 뒤 재개로 자료가 추가되면 이전 검토도 보존한다.
            number = 1
            while (folder / ('queue_previous_' + str(number) + '.json')).exists():
                number += 1
            path.rename(folder / ('queue_previous_' + str(number) + '.json'))
            write_json(path, queue)
    else:
        write_json(path, queue)
    write_review_page(folder, queue)
    return queue


def apply_reviews(output, config, assignments, records):
    """완결된 전수 검토만 적용한다. 재적용 결과도 새로운 번호에 보존한다."""
    folder = Path(output) / 'review'
    queue = read_json(folder / 'queue.json')
    expected = build_queue(assignments, records)
    if queue['source_hashes'] != expected['source_hashes']:
        raise ValueError('검토표의 원자료 해시가 다릅니다. 현재 자료의 검토표를 준비하세요.')
    entries = queue['entries']
    reviews = {entry['assignment_id']: entry for entry in entries}
    expected_by_id = {entry['assignment_id']: entry for entry in expected['entries']}
    if len(reviews) != len(entries) or set(reviews) != set(expected_by_id):
        raise ValueError('일부 오류만 골라 검토하거나 중복 추가할 수 없습니다.')
    for identifier, entry in reviews.items():
        for field in ('assignment_sha256', 'response_sha256', 'format', 'prompt',
                      'response_text', 'automatic_error'):
            if entry[field] != expected_by_id[identifier][field]:
                raise ValueError('검토표의 원문·자동 판독 필드가 변경됐습니다: ' + field)
        if entry['disposition'] not in ('recovered', 'unrecoverable'):
            raise ValueError('모든 형식 오류를 검토한 뒤 적용하세요.')
    # 검토 답안과 증거의 검증은 rq1에서 수행한다. 같은 오버레이를 세 RQ에 전달한다.
    automatic = rq1.summarize(assignments, records)
    summaries = {
        'RQ1': rq1.summarize(assignments, records, manual_reviews=reviews),
        'RQ2': rq2.summarize(assignments, records, manual_reviews=reviews),
        'RQ3': rq3.summarize(assignments, records, quote_seed=config.get('quote_seed', 2026093003),
                             manual_reviews=reviews),
    }
    # 주 분석의 고정 시드 인용은 바꾸지 않는다. 민감도 결과에서는 재추출하지 않는다.
    summaries['RQ3'].pop('quotation_examples', None)
    number = 1
    while (folder / ('analysis_' + str(number).zfill(3))).exists():
        number += 1
    target = folder / ('analysis_' + str(number).zfill(3))
    target.mkdir()
    write_json(target / 'reviews.json', queue)
    write_json(target / 'summary.json', summaries)
    write_json(target / 'audit.json', {
        'analysis': 'human_recovered_sensitivity_only',
        'created_at': datetime.now(timezone.utc).isoformat(),
        'source_hashes': queue['source_hashes'],
        'reviewed': len(entries),
        'recovered': sum(entry['disposition'] == 'recovered' for entry in entries),
        'automatic_results_replaced': False, 'primary_quotations_reselected': False,
    })
    from .report import document, escape, link, table, metric_html
    columns = ['model', 'language', 'context', 'item_id', 'measure',
               'automatic_count', 'automatic_n', 'reviewed_count', 'reviewed_n']
    comparisons = []
    html_rows = []
    for before, after in zip(automatic['item_comparisons'], summaries['RQ1']['item_comparisons']):
        for measure in ('selection', 'acceptance', 'rejection', 'defer'):
            row = {field: before[field] for field in columns[:4]}
            row.update({'measure': measure, 'automatic_count': before[measure]['count'],
                        'automatic_n': before[measure]['n'], 'reviewed_count': after[measure]['count'],
                        'reviewed_n': after[measure]['n']})
            comparisons.append(row)
            html_rows.append([escape(row[field]) for field in columns[:5]] +
                             [metric_html(before[measure]), metric_html(after[measure])])
    with (target / 'comparison.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(comparisons)
    body = '<h1>인간 복구 포함 민감도 분석</h1><p>자동 주 분석은 변경하지 않았습니다. 아래는 모든 항목의 자동 결과와 복구 포함 결과입니다. RQ2 상황 차이와 RQ3 언어 차이는 전체 요약에 함께 보존합니다.</p>'
    body += '<p>' + link('../index.html', '검토표') + ' · ' + link('reviews.json', '적용한 검토 사본') + ' · ' + link('summary.json', 'RQ1–3 전체 요약') + ' · ' + link('comparison.csv', '전 항목 비교 CSV') + '</p>'
    body += table(['모델', '언어', '상황', '항목', '지표', '자동 주 분석', '복구 포함'], html_rows)
    (target / 'index.html').write_text(document('복구 포함 민감도 분석', body), encoding='utf-8')
    write_review_page(folder, queue)
    return target


def main():
    parser = argparse.ArgumentParser(description='형식 오류 전수 검토. 유료 호출과 원자료 변경 없음.')
    parser.add_argument('--input', type=Path, required=True, help='프로젝트 기준 수집 폴더 상대경로')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--prepare', action='store_true')
    action.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if args.input.is_absolute() or '..' in args.input.parts:
        parser.error('수집 폴더는 프로젝트 내부 상대경로를 사용하세요.')
    output = PROJECT / args.input
    from .report import check_analysis_sources
    check_analysis_sources(output)
    # 수동 검토 절차 자체도 수집 전에 정한 코드로 적용한다.
    manifest = read_json(output / 'code_snapshot/manifest.json')
    relative = 'study/profiles/review.py'
    current_hash = hashlib.sha256((PROJECT / relative).read_bytes()).hexdigest()
    if manifest.get(relative) != current_hash:
        parser.error('수집 당시 검토 코드와 다릅니다. 당시 코드 사본으로 적용하세요.')
    config = read_json(output / 'config.json')
    assignments = read_json(output / 'assignment.json')
    records = read_json(output / 'records.json')
    if args.prepare:
        prepare_review(output, assignments, records)
        print(str(args.input / 'review/index.html'))
    else:
        target = apply_reviews(output, config, assignments, records)
        print(str((target / 'index.html').relative_to(PROJECT)))


if __name__ == '__main__':
    main()

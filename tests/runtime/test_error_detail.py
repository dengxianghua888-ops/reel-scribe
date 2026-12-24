"""Structured errors: the receipt's ``error`` string stays as it was; ``error_detail`` adds structure.

The strings below are pinned. They were observed before ``error_detail`` existed,
and callers match on them, so they must not change. Every case fails before any media
tool runs, so no fixture files are needed.
"""

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime  # noqa: E402


class NoTools:
    def doctor(self):
        return {}


ABSENT = '/nonexistent-reel-scribe-fixture/clip.mov'
CASES = [
    ('unknown operation', {'operation': 'media-inspct'}, 'UNSUPPORTED_OPERATION: media-inspct'),
    ('missing operation', {'source': {'path': ABSENT}}, 'UNSUPPORTED_OPERATION: None'),
    ('missing field', {'operation': 'media-inspect'}, 'MISSING_FIELDS: source'),
    (
        'unknown field',
        {'operation': 'media-inspect', 'source': {'path': ABSENT}, 'extra': 1, 'more': 2},
        'UNKNOWN_FIELDS: extra,more',
    ),
    (
        'nested unknown field',
        {'operation': 'media-inspect', 'source': {'path': ABSENT, 'size': 1}},
        'UNKNOWN_FIELDS: size',
    ),
    ('relative path', {'operation': 'media-inspect', 'source': {'path': 'clip.mov'}}, 'ABSOLUTE_SOURCE_PATH_REQUIRED'),
    ('bad digest', {'operation': 'media-inspect', 'source': {'path': ABSENT, 'sha256': 'abc'}}, 'SHA256_REQUIRED'),
    ('absent file', {'operation': 'media-inspect', 'source': {'path': ABSENT}}, 'SOURCE_NOT_FOUND: ' + ABSENT),
    ('plan not an object', {'operation': 'timeline-render', 'plan': []}, 'SOURCES_REQUIRED'),
    (
        'caption source absent',
        {
            'operation': 'caption-burn',
            'source': {'path': ABSENT, 'sha256': 'a' * 64},
            'font': {'path': ABSENT, 'sha256': 'a' * 64},
            'font_family': 'Sans',
            'font_size': 20,
            'margin_v': 10,
            'color_rgb': 'FFFFFF',
            'cues': 'none',
        },
        'SOURCE_NOT_FOUND: ' + ABSENT,
    ),
    ('unknown action', {'operation': 'work-version', 'action': 'rewind'}, 'WORK_ACTION_UNSUPPORTED'),
    (
        'relative store',
        {'operation': 'work-version', 'action': 'read', 'store': 'work.sqlite'},
        'ABSOLUTE_STORE_PATH_REQUIRED',
    ),
    (
        'provider fields',
        {'operation': 'generation-task', 'action': 'task-read', 'store': '/work/generation.sqlite'},
        'GENERATION_REQUEST_FIELDS_INVALID',
    ),
    ('model text action', {'operation': 'model-text', 'action': 'stream'}, 'MODEL_TEXT_ACTION_UNSUPPORTED'),
]


def _run(request, tmp_path):
    return editing_runtime.run(request, tmp_path / 'run', NoTools())


@pytest.mark.parametrize('label, request_body, expected', CASES, ids=[case[0] for case in CASES])
def test_error_strings_are_unchanged(label, request_body, expected, tmp_path):
    receipt = _run(request_body, tmp_path)
    assert receipt['status'] == 'FAILED'
    assert receipt['error'] == expected
    assert 'internal_error' not in receipt


@pytest.mark.parametrize('label, request_body, expected', CASES, ids=[case[0] for case in CASES])
def test_every_failure_carries_a_coded_detail(label, request_body, expected, tmp_path):
    receipt = _run(request_body, tmp_path)
    detail = receipt['error_detail']
    assert detail['kind'] == 'contract'
    assert detail['code'] == editing_runtime.error_code(expected)
    assert set(detail) <= {'code', 'kind', 'path', 'hint', 'retryable', 'details'}


def test_unknown_operation_names_the_nearest_ones(tmp_path):
    detail = _run({'operation': 'media-inspct'}, tmp_path)['error_detail']
    assert detail['details']['nearest'][0] == 'media-inspect'
    assert len(detail['details']['nearest']) == 3
    assert detail['retryable'] is False and 'media-inspect' in detail['hint']


def test_field_errors_list_the_fields(tmp_path):
    missing = _run({'operation': 'media-inspect'}, tmp_path / 'a')['error_detail']
    assert missing['details'] == {'fields': ['source']} and missing['retryable'] is False
    unknown = _run({'operation': 'media-inspect', 'source': {'path': ABSENT}, 'extra': 1, 'more': 2}, tmp_path / 'b')[
        'error_detail'
    ]
    assert unknown['details']['fields'] == ['extra', 'more'] and unknown['details']['allowed'] == [
        'operation',
        'source',
    ]


def test_a_missing_file_says_to_ask_and_not_to_try_another_path(tmp_path):
    detail = _run({'operation': 'media-inspect', 'source': {'path': ABSENT}}, tmp_path)['error_detail']
    assert detail['code'] == 'SOURCE_NOT_FOUND' and 'ask the user' in detail['hint']


def test_a_non_string_path_is_a_contract_error_not_a_type_error(tmp_path):
    receipt = _run({'operation': 'media-inspect', 'source': {'path': 5}}, tmp_path)
    assert receipt['error'] == 'SOURCE_PATH_REQUIRED'
    assert receipt['error_detail'] == {'code': 'SOURCE_PATH_REQUIRED', 'kind': 'contract', 'retryable': False}


@pytest.mark.parametrize(
    'raised, error, kind, code',
    [
        (KeyError('plan'), "'plan'", 'key', 'KEY_MISSING'),
        (TypeError('unsupported operand'), 'unsupported operand', 'type', 'TYPE_INVALID'),
        (
            editing_runtime.OperationCancelled('TOOL_CANCELLED: ffmpeg'),
            'TOOL_CANCELLED: ffmpeg',
            'cancelled',
            'TOOL_CANCELLED',
        ),
        (ValueError('WORK_VERSION_CONFLICT'), 'WORK_VERSION_CONFLICT', 'contract', 'WORK_VERSION_CONFLICT'),
    ],
)
def test_errors_outside_contract_checks_keep_their_string(raised, error, kind, code, tmp_path, monkeypatch):
    def failing(request, directory, tools):
        raise raised

    monkeypatch.setattr(editing_runtime, 'execute', failing)
    receipt = _run({'operation': 'media-inspect'}, tmp_path)
    assert receipt['error'] == error and 'internal_error' not in receipt
    assert receipt['error_detail']['kind'] == kind and receipt['error_detail']['code'] == code


def test_conflicts_are_retryable_with_a_hint():
    detail = editing_runtime.error_detail(editing_runtime.ContractError('DOCUMENT_REVISION_CONFLICT'))
    assert detail['retryable'] is True and 'Re-read' in detail['hint']


def test_a_defect_is_internal(tmp_path, monkeypatch):
    def failing(request, directory, tools):
        return 1 / 0

    monkeypatch.setattr(editing_runtime, 'execute', failing)
    receipt = _run({'operation': 'media-inspect'}, tmp_path)
    assert receipt['internal_error'] is True
    assert receipt['error_detail'] == {
        'code': 'INTERNAL_ERROR',
        'kind': 'internal',
        'details': {'exception': 'ZeroDivisionError'},
    }


def test_success_has_no_error_detail(tmp_path):
    clip = tmp_path / 'clip.txt'
    clip.write_text('not media', encoding='utf-8')

    class ProbeTools(NoTools):
        def probe(self, path):
            return {'streams': [], 'format': {}}

    receipt = editing_runtime.run(
        {'operation': 'media-inspect', 'source': {'path': str(clip)}}, tmp_path / 'run', ProbeTools()
    )
    assert receipt['status'] == 'SUCCEEDED' and 'error_detail' not in receipt and 'error' not in receipt

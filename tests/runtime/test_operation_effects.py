"""The manifest's ``read-only`` effect, observed on real runs.

A read-only operation may leave nothing in its run directory beyond the
request copy and the receipt that ``editing_runtime.run`` always writes, and it
must not change any file it reads. Every read-only row needs a case here, so a
new one cannot claim the effect unobserved.
"""

from pathlib import Path

import pytest

import synthetic_media as sm
import operations
from host_bridge import _digest

RUN_FILES = {'request.json', 'receipt.json'}


def _state(sequence=1):
    document = {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': '25',
            'width': 64,
            'height': 36,
            'fit': 'contain',
            'sources': {'main': {'path': '/media/main.mkv', 'sha256': 'a' * 64}},
            'clips': [{'id': 'one', 'source_id': 'main', 'start': 0, 'end': 2, 'gain_db': 0}],
        },
        'captions': {},
        'caption_style': None,
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }
    digest = _digest(document)
    return {
        'work_id': 'w1',
        'sequence': sequence,
        'document_sha256': digest,
        'document': document,
        'version': _digest({'work_id': 'w1', 'sequence': sequence, 'document_sha256': digest}),
    }


def _media_inspect(folder):
    clip = sm.colour_video(folder / 'clip.mkv', 1, audio='sine')
    return [{'operation': 'media-inspect', 'source': sm.ref(clip)}], [clip]


def _host_bridge(folder):
    return [
        {
            'operation': 'host-bridge',
            'action': 'export',
            'work_state': _state(),
            'project_id': 'p1',
            'host_revision': 'r1',
        }
    ], []


CASES = {'media-inspect': _media_inspect, 'host-bridge': _host_bridge}


def test_every_read_only_row_has_a_case():
    read_only = {row.name for row in operations.OPERATIONS if row.effects == ('read-only',)}
    assert read_only == set(CASES)


@pytest.mark.parametrize('name', sorted(CASES))
def test_read_only_operation_leaves_only_request_and_receipt(name, tmp_path):
    inputs = tmp_path / 'inputs'
    inputs.mkdir()
    requests, sources = CASES[name](inputs)
    before = {path: path.read_bytes() for path in sources}
    run = sm.Runner(tmp_path / 'runs', sm.tools())
    for request in requests:
        run.ok(request)
    for directory in sorted((tmp_path / 'runs').iterdir()):
        written = {str(path.relative_to(directory)) for path in directory.rglob('*')}
        assert written == RUN_FILES, (name, sorted(written))
    assert {path: path.read_bytes() for path in sources} == before
    assert sorted(path.name for path in inputs.iterdir()) == sorted(Path(path).name for path in sources)

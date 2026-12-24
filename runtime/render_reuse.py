"""Verified reuse of a finished Work render for the same document (roadmap batch 6).

A Work render is a function of the rendered document (its sources and fonts are bound by path and
SHA-256), the audio-backend and source-consumption requests, the runtime files and the tool
identities. When a donor render with the same five inputs exists, ``work-render`` copies the donor's
picture and sound instead of rendering again:

- the donor receipt is checked by SHA-256, must be an executed ``work-render`` that succeeded (never
  itself a reuse, never a shared-timeline reuse), and must name the same document, requests, runtime
  files and tool identities;
- every copied file is checked against the donor receipt before anything is copied (a mismatch declines
  the donor) and again while and after it is copied (a change in between fails the render);
- the sources are bound and observed again in this run (a fresh ``source-binding.json``);
- the files that name the Work version are written again for this version;
- technical QC (``media-qc``) runs again on the copy, so QA is never inherited;
- the donor's production receipts (timeline, colour, audio, layers, captions) stay where they are and
  are referenced by path and SHA-256 with ``execution: REUSED_VERIFIED_NOT_EXECUTED``.

The caller decides which donors to offer (``provider``); a donor that fails a check before anything
is copied is declined with a reason and the render runs normally.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import copy
import json
from pathlib import Path

from contract_core import fingerprint, require, sha256, write_json

PROVIDER = ContextVar('render_donor_provider', default=None)
SCHEMA = 'render-reuse/1'
EXECUTION = 'REUSED_VERIFIED_NOT_EXECUTED'
# Written again for this run, never copied: receipts carry the donor's trace, the rest name its version or run.
REGENERATED = (
    'render-binding.json',
    'source-binding.json',
    'output-captions.json',
    'output-visual-layers.json',
    'rendered-document.json',
    'render-reuse.json',
    'timeline-reuse.json',
    'internal-error-traceback.txt',
)
QC_STEP = 'qc'
QC_REQUEST = QC_STEP + '/request.json'
VERSIONED = ('output-captions.json', 'output-visual-layers.json')  # they name the Work version
READ_AGAIN = (QC_REQUEST, *VERSIONED)  # not copied, but what is written here is made from them


@contextmanager
def provider(callback):
    """``callback(signature) -> {"path", "sha256"} of a donor receipt, or None``."""
    token = PROVIDER.set(callback)
    try:
        yield
    finally:
        PROVIDER.reset(token)


def runtime_files():
    return {p.name: sha256(p) for p in sorted(Path(__file__).parent.glob('*.py'))}


def tool_projection(doctor):
    """The parts of a tool report that identify the bytes: path, file hash, chain identity, version."""
    return {
        name: {
            'path': row.get('path'),
            'sha256': row.get('sha256'),
            'identity_sha256': (row.get('identity') or {}).get('identity_sha256'),
            'version': row.get('version'),
        }
        for name, row in sorted((doctor or {}).items())
    }


def signature(document_sha256, audio_backend_sha256, source_consumption_sha256, files, tools_report):
    return {
        'schema': 'render-signature/1',
        'document_sha256': document_sha256,
        'audio_backend_request_sha256': audio_backend_sha256,
        'source_consumption_request_sha256': source_consumption_sha256,
        'runtime_files_sha256': fingerprint(files),
        'tools_sha256': fingerprint(tool_projection(tools_report)),
    }


def request_signature(document, request, tools):
    return signature(
        fingerprint(document),
        fingerprint(request.get('audio_backend')),
        fingerprint(request.get('source_consumption')),
        runtime_files(),
        tools.doctor(),
    )


def donor_signature(receipt):
    """Signature of an executed, successful work-render receipt; None when it cannot be a donor."""
    result = receipt.get('result') or {}
    if (
        receipt.get('schema') != 'operation-receipt/1'
        or receipt.get('operation') != 'work-render'
        or receipt.get('status') != 'SUCCEEDED'
        or result.get('render_reuse')
        or result.get('timeline_reuse')
        or 'changed_range' in result  # an excerpt of a candidate, never a whole render
        or not isinstance(receipt.get('runtime_files'), dict)
    ):
        return None
    return signature(
        result['document_sha256'],
        result['audio_backend_request_sha256'],
        result['source_consumption_request_sha256'],
        receipt['runtime_files'],
        receipt.get('tools'),
    )


def _relocate(value, old, new):
    if isinstance(value, dict):
        return {k: _relocate(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_relocate(v, old, new) for v in value]
    if isinstance(value, str) and (value == old or value.startswith(old + '/')):
        return new + value[len(old) :]
    return value


def _decline(reason):
    return None, reason


def _load_donor(ref, wanted):
    from shared_timeline import checked_bytes

    path = Path(ref['path'])
    if not path.is_file():
        return _decline('RENDER_REUSE_DONOR_MISSING')
    try:
        receipt = json.loads(checked_bytes(path, ref['sha256']))
    except Exception:  # noqa: BLE001 - a donor that cannot be read is declined, never trusted
        return _decline('RENDER_REUSE_DONOR_CHANGED')
    found = donor_signature(receipt)
    if found is None:
        return _decline('RENDER_REUSE_DONOR_NOT_EXECUTED_RENDER')
    if found != wanted:
        return _decline(
            'RENDER_REUSE_SIGNATURE_MISMATCH: ' + ','.join(sorted(k for k in wanted if wanted[k] != found.get(k)))
        )
    folder = path.parent
    for item in receipt['artifacts']:
        relative = Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:
            return _decline('RENDER_REUSE_PATH_INVALID')
        source = folder / relative
        if not (_copied(item) or item['path'] in READ_AGAIN):
            continue
        if (
            source.is_symlink()
            or not source.is_file()
            or source.stat().st_size != item['bytes']
            or sha256(source) != item['sha256']
        ):
            return _decline('RENDER_REUSE_ARTIFACT_CHANGED: ' + item['path'])
    if QC_REQUEST not in {item['path'] for item in receipt['artifacts']}:
        return _decline('RENDER_REUSE_QC_REQUEST_MISSING')
    return receipt, None


def _copied(item):
    parts = Path(item['path']).parts
    return not (
        parts[-1] in ('receipt.json', 'request.json')
        or (len(parts) == 1 and parts[0] in REGENERATED)
        or parts[0] == QC_STEP
    )


def obtain(document, request, directory, tools, *, work_version):
    """Return ``render_document``'s result built from a verified donor, or None to render normally."""
    callback = PROVIDER.get()
    if callback is None:
        return None
    wanted = request_signature(document, request, tools)
    ref = callback(copy.deepcopy(wanted))
    if ref is None:
        return None
    receipt, reason = _load_donor(ref, wanted)
    if receipt is None:
        write_json(
            Path(directory) / 'render-reuse-declined.json',
            {'schema': SCHEMA, 'donor_receipt': copy.deepcopy(ref), 'declined': reason},
        )
        return None
    return _adopt(document, request, Path(directory), tools, ref, receipt, wanted, work_version)


def _adopt(document, request, directory, tools, ref, receipt, wanted, work_version):
    from editing_runtime import run
    from shared_timeline import checked_bytes, copy_bound
    from source_binding import consumption_session, document_references

    donor_dir = Path(ref['path']).parent
    donor = receipt['result']
    copied = [copy.deepcopy(item) for item in receipt['artifacts'] if _copied(item)]
    recorded = {item['path']: item for item in receipt['artifacts'] if item['path'] in READ_AGAIN}

    def read_again(name):
        item = recorded[name]
        return json.loads(checked_bytes(donor_dir / name, item['sha256'], item['bytes']))

    source_consumption = request.get('source_consumption')
    with consumption_session(document_references(document), source_consumption, directory, tools) as (_, bound):
        for item in copied:
            target = directory / item['path']
            require(target.resolve().is_relative_to(directory.resolve()), 'RENDER_REUSE_PATH_ESCAPE')
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_bound(donor_dir / item['path'], target, item['sha256'], item['bytes'])
        video = _relocate(donor['video'], str(donor_dir), str(directory))
        require(
            Path(video['path']).is_file() and sha256(video['path']) == donor['video']['sha256'],
            'RENDER_REUSE_VIDEO_MISSING',
        )
        # Technical QC runs again on the copy: same expectations as the donor's, this file, this run.
        qc_request = read_again(QC_REQUEST)
        require(qc_request.get('operation') == 'media-qc', 'RENDER_REUSE_QC_REQUEST_INVALID')
        qc_request['source'] = copy.deepcopy(video)
        qc = run(qc_request, directory / QC_STEP, bound)
        require(qc['status'] == 'SUCCEEDED', 'WORK_RENDER_FAILED: qc: ' + str(qc.get('error', '')))
    donor_children = [c for c in donor['source_consumption']['child_receipts'] if c['operation'] != 'media-qc']
    children = [dict(copy.deepcopy(c), execution=EXECUTION) for c in donor_children]
    qc_receipt = directory / QC_STEP / 'receipt.json'
    children.append({'operation': 'media-qc', 'path': str(qc_receipt), 'sha256': sha256(qc_receipt)})
    # Files that name the Work version or this run are written again.
    write_json(directory / 'rendered-document.json', copy.deepcopy(document))
    versioned = [name for name in VERSIONED if name in recorded]
    for name in versioned:
        write_json(directory / name, {**read_again(name), 'work_version': work_version})
    lineage = {
        'schema': SCHEMA,
        'execution': EXECUTION,
        'donor_receipt': copy.deepcopy(ref),
        'donor_trace': copy.deepcopy(receipt.get('trace')),
        'signature': wanted,
        'artifacts': copied,
        'regenerated': sorted(['rendered-document.json', 'source-binding.json', 'qc/', *versioned]),
        'qa_inherited': False,
        'scope': 'same document, requests, runtime files and tool identities; production steps not executed again',
    }
    write_json(directory / 'render-reuse.json', lineage)
    binding = directory / 'source-binding.json'
    evidence = json.loads(binding.read_text(encoding='utf-8'))
    rendered = {
        'video': video,
        'document_sha256': wanted['document_sha256'],
        'render_reuse': lineage,
        'source_consumption': {
            'schema': evidence['schema'],
            'selection': evidence['selection'],
            'status': evidence['status'],
            'adoptable': evidence['adoptable'],
            'binding': {'path': str(binding), 'sha256': sha256(binding)},
            'child_receipts': children,
        },
    }
    for key in ('color_check', 'texture'):
        if key in donor:
            rendered[key] = _relocate(donor[key], str(donor_dir), str(directory))
    return rendered

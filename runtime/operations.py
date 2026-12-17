"""Declarative operation manifest: one row per runtime operation.

Pure data and two lookups; imports nothing from the runtime. ``editing_runtime.execute``
dispatches through ``OPERATIONS``, ``dependency_discovery`` derives its dependency
profiles and branch keys from it, and ``scripts/verify_library.py structure`` checks
it against the registry, the Skill entry files, contract links and package members.

Fields
  name            operation string in the request
  layer           ``atomic`` (a registry atomic of the same id) or ``supporting``
                  (declared through another entry's ``runtime_operations``)
  module, function
                  where the dispatcher sends the request, imported on first use
  requirements    local components the diagnosis probes before a run
  branch_key      request field that selects a dependency branch, if any
  effects         worst case over all branches; ``read-only`` stands alone:
                  read-only       writes nothing beyond the run's request and receipt
                  writes-run-dir  writes artifacts into the new run directory
                  writes-store    may change an existing Work, task or ledger store
                  paid-provider   may send a request to a paid external provider
  contract        the document that defines the request; the entry SKILL.md itself
                  when it carries the contract
  registry_entry  the registry entry that declares the operation
The request schema path is derived from the name (``request_schema``).
"""
from collections import namedtuple

EFFECTS = ('read-only', 'writes-run-dir', 'writes-store', 'paid-provider')
SCHEMA_DIRECTORY = 'contracts/schemas/requests'

_Fields = namedtuple('Operation', ('name', 'layer', 'module', 'function', 'requirements', 'branch_key',
                                   'effects', 'contract', 'registry_entry'))


class Operation(_Fields):
    __slots__ = ()

    @property
    def request_schema(self):
        return SCHEMA_DIRECTORY + '/' + self.name + '.schema.json'


OPERATIONS = (
    Operation('audio-envelope', 'atomic', 'audio_ops', 'envelope',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'audio-envelope'),
    Operation('audio-extract', 'atomic', 'media_ops', 'audio_extract',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'audio-extract'),
    Operation('audio-mix', 'atomic', 'media_ops', 'audio_mix',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'audio-mix'),
    Operation('caption-burn', 'atomic', 'caption_core', 'caption_burn',
              ('ffmpeg', 'ffprobe'), 'font',
              ('writes-run-dir',), 'contracts/operation-contract.md', 'caption-burn'),
    Operation('caption-coverage-check', 'atomic', 'caption_ops', 'coverage_check',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'caption-coverage-check'),
    Operation('caption-map', 'atomic', 'caption_core', 'map_captions',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'caption-map'),
    Operation('color-consistency-check', 'atomic', 'color_check_ops', 'check',
              ('ffmpeg', 'ffprobe', 'numpy'), None,
              ('writes-run-dir',), 'contracts/color-consistency-contract.md', 'color-consistency-check'),
    Operation('color-grade-adjust', 'atomic', 'color_adjust_ops', 'adjust',
              ('numpy',), None,
              ('writes-run-dir',), 'contracts/color-grade-adjust-contract.md', 'color-grade-adjust'),
    Operation('color-grade-compile', 'atomic', 'color_grade_ops', 'compile_grade',
              ('numpy',), None,
              ('writes-run-dir',), 'contracts/color-grade-contract.md', 'color-grade-compile'),
    Operation('color-input-transform', 'atomic', 'color_input_ops', 'transform',
              ('ffmpeg', 'ffprobe', 'numpy'), None,
              ('writes-run-dir',), 'contracts/color-input-transform-contract.md', 'color-input-transform'),
    Operation('color-log-transform', 'atomic', 'log_ops', 'transform',
              ('ffmpeg', 'ffprobe', 'numpy', 'opencolorio'), None,
              ('writes-run-dir',), 'contracts/color-log-transform-contract.md', 'color-log-transform'),
    Operation('color-lut-apply', 'atomic', 'color_ops', 'apply_lut',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'atomic/color-lut-apply/SKILL.md', 'color-lut-apply'),
    Operation('color-profile-scan', 'atomic', 'color_profile_ops', 'scan',
              ('ffmpeg', 'ffprobe', 'numpy'), None,
              ('writes-run-dir',), 'contracts/color-profile-contract.md', 'color-profile-scan'),
    Operation('color-reference-fit', 'atomic', 'color_fit_ops', 'fit',
              ('ffmpeg', 'ffprobe', 'numpy'), None,
              ('writes-run-dir',), 'contracts/color-reference-fit-contract.md', 'color-reference-fit'),
    Operation('creation-brief-prepare', 'atomic', 'creation_brief_ops', 'execute',
              ('sqlite',), None,
              ('writes-run-dir',), 'contracts/creation-brief-contract.md', 'creation-brief-prepare'),
    Operation('creation-recommendation', 'atomic', 'creation_recommendation_ops', 'execute',
              ('sqlite',), None,
              ('writes-run-dir',), 'contracts/creation-recommendation-contract.md', 'creation-recommendation'),
    Operation('cue-alignment-check', 'atomic', 'cue_ops', 'alignment_check',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/work-contract.md', 'cue-alignment-check'),
    Operation('event-plan-compile', 'atomic', 'highlight_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/highlight-contract.md', 'event-plan-compile'),
    Operation('evidence-plan-compile', 'atomic', 'evidence_ops', 'compile_evidence',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/evidence-contract.md', 'evidence-plan-compile'),
    Operation('film-texture-apply', 'atomic', 'texture_ops', 'texture',
              ('ffmpeg', 'ffprobe', 'numpy'), None,
              ('writes-run-dir',), 'contracts/film-texture-contract.md', 'film-texture-apply'),
    Operation('frame-extract', 'atomic', 'media_ops', 'frame_extract',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'frame-extract'),
    Operation('localization-plan-compile', 'atomic', 'localization_ops', 'compile_localization',
              ('ffprobe',), None,
              ('writes-run-dir',), 'atomic/localization-plan-compile/SKILL.md', 'localization-plan-compile'),
    Operation('media-inspect', 'atomic', 'media_ops', 'media_inspect',
              ('ffprobe',), None,
              ('read-only',), 'contracts/operation-contract.md', 'media-inspect'),
    Operation('media-qc', 'atomic', 'media_ops', 'media_qc',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'media-qc'),
    Operation('media-signal-scan', 'atomic', 'highlight_ops', 'execute',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/highlight-contract.md', 'media-signal-scan'),
    Operation('multicam-plan-compile', 'atomic', 'multicam_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/multicam-contract.md', 'multicam-plan-compile'),
    Operation('reference-transfer-prepare', 'atomic', 'reference_transfer_ops', 'execute',
              ('sqlite', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/reference-transfer-contract.md', 'reference-transfer-prepare'),
    Operation('result-preview-compile', 'atomic', 'result_preview_ops', 'execute',
              ('sqlite', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/result-preview-contract.md', 'result-preview-compile'),
    Operation('revision-impact-inspect', 'atomic', 'revision_impact', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/revision-impact-contract.md', 'revision-impact-inspect'),
    Operation('screen-focus', 'atomic', 'tutorial_ops', 'execute',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/tutorial-contract.md', 'screen-focus'),
    Operation('speech-plan-compile', 'atomic', 'speech_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/speech-contract.md', 'speech-plan-compile'),
    Operation('speech-transcribe-local', 'atomic', 'asr_ops', 'transcribe',
              ('ffmpeg', 'ffprobe', 'asr-environment', 'asr-model'), 'locks',
              ('writes-run-dir',), 'contracts/local-asr-contract.md', 'speech-transcribe-local'),
    Operation('still-color-normalize', 'atomic', 'still_color_ops', 'normalize_still',
              ('Pillow', 'numpy'), None,
              ('writes-run-dir',), 'atomic/still-color-normalize/SKILL.md', 'still-color-normalize'),
    Operation('still-image-render', 'atomic', 'still_ops', 'render_still',
              ('ffmpeg', 'ffprobe', 'Pillow'), None,
              ('writes-run-dir',), 'atomic/still-image-render/SKILL.md', 'still-image-render'),
    Operation('style-recipe-compile', 'atomic', 'style_recipe_ops', 'execute',
              ('ffprobe',), 'recipe.layout_constraints',
              ('writes-run-dir',), 'contracts/style-recipe-contract.md', 'style-recipe-compile'),
    Operation('style-recipe-preview', 'atomic', 'style_preview_ops', 'execute',
              ('sqlite', 'ffmpeg', 'ffprobe'), 'variants[].recipe.layout_constraints',
              ('writes-run-dir',), 'contracts/style-preview-contract.md', 'style-recipe-preview'),
    Operation('sync-offset-measure', 'atomic', 'multicam_ops', 'execute',
              ('ffprobe',), 'method',
              ('writes-run-dir',), 'contracts/multicam-contract.md', 'sync-offset-measure'),
    Operation('timeline-patch', 'atomic', 'timeline_render', 'patch_plan',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'timeline-patch'),
    Operation('timeline-render', 'atomic', 'timeline_render', 'timeline_render',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'timeline-render'),
    Operation('timeline-revise', 'atomic', 'work_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/work-contract.md', 'timeline-revise'),
    Operation('transcript-import', 'atomic', 'speech_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/speech-contract.md', 'transcript-import'),
    Operation('transcript-reference-compare', 'atomic', 'text_compare_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/text-comparison-contract.md', 'transcript-reference-compare'),
    Operation('tts-macos', 'atomic', 'media_ops', 'tts_macos',
              ('say', 'ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/operation-contract.md', 'tts-macos'),
    Operation('tutorial-artifact-check', 'atomic', 'artifact_check_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/artifact-check-contract.md', 'tutorial-artifact-check'),
    Operation('tutorial-plan-compile', 'atomic', 'tutorial_ops', 'execute',
              ('ffprobe',), None,
              ('writes-run-dir',), 'contracts/tutorial-contract.md', 'tutorial-plan-compile'),
    Operation('video-reframe', 'atomic', 'reframe_ops', 'reframe',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'atomic/video-reframe/SKILL.md', 'video-reframe'),
    Operation('visual-layer-render', 'atomic', 'overlay_ops', 'composite',
              ('ffmpeg', 'ffprobe'), None,
              ('writes-run-dir',), 'contracts/visual-layer-contract.md', 'visual-layer-render'),
    Operation('work-batch-render', 'atomic', 'batch_ops', 'execute',
              ('sqlite', 'fcntl'), 'action',
              ('writes-run-dir', 'writes-store'), 'atomic/work-batch-render/SKILL.md', 'work-batch-render'),
    Operation('work-render', 'atomic', 'work_ops', 'execute',
              ('sqlite', 'ffmpeg', 'ffprobe'), 'document',
              ('writes-run-dir',), 'contracts/work-contract.md', 'work-render'),
    Operation('work-variant-create', 'atomic', 'batch_ops', 'execute',
              ('sqlite', 'ffprobe', 'fcntl'), None,
              ('writes-run-dir', 'writes-store'), 'atomic/work-variant-create/SKILL.md', 'work-variant-create'),
    Operation('work-version', 'atomic', 'work_ops', 'execute',
              ('sqlite',), 'action',
              ('writes-run-dir', 'writes-store'), 'contracts/work-contract.md', 'work-version'),
    Operation('generation-task', 'supporting', 'generation_dispatch', 'execute',
              ('sqlite',), 'action',
              ('writes-store', 'paid-provider'), 'contracts/generation-task-contract.md', 'generation-task'),
    Operation('host-bridge', 'supporting', 'host_bridge', 'execute',
              (), None,
              ('read-only',), 'contracts/host-bridge-contract.md', 'work-version'),
    Operation('model-text', 'supporting', 'model_text_dispatch', 'execute',
              ('sqlite',), 'action',
              ('writes-store', 'paid-provider'), 'contracts/generation-task-contract.md', 'generation-task'),
    Operation('model-text-deepseek', 'supporting', 'deepseek_dispatch', 'execute',
              ('sqlite',), 'action',
              ('writes-store', 'paid-provider'), 'contracts/generation-task-contract.md', 'generation-task'),
    Operation('work-delivery', 'supporting', 'delivery_ops', 'execute',
              ('sqlite',), 'action',
              ('writes-store',), 'contracts/work-contract.md', 'work-version'),
)

BY_NAME = {operation.name: operation for operation in OPERATIONS}


def find(name):
    """The row for an operation name, or None (also for a non-string name)."""
    return BY_NAME.get(name) if isinstance(name, str) else None


def _distance(a, b):
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def nearest(name, count=3):
    """The ``count`` operation names closest to ``name`` by edit distance (ties by name)."""
    text = name if isinstance(name, str) else ''
    return [row.name for row in sorted(OPERATIONS, key=lambda row: (_distance(text, row.name), row.name))[:count]]

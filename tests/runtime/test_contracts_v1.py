"""Architecture v2 contracts v1 (R1.1): task-spec, evidence-record, edit-intent, write-receipt.

Schema validity, examples, the rules each schema must enforce, and the intent digest
rule shared with the runtime fingerprint. Requires jsonschema (installed in CI).
"""

import copy
import json
from pathlib import Path
import sys

import pytest

jsonschema = pytest.importorskip('jsonschema')
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
from editing_runtime import fingerprint  # noqa: E402

SCHEMAS = ROOT / 'contracts' / 'schemas'
NAMES = ('task-spec', 'evidence-record', 'edit-intent', 'write-receipt', 'compliance-signoff', 'preference-consent')


def validator(name):
    schema = json.loads((SCHEMAS / (name + '.schema.json')).read_text(encoding='utf-8'))
    return jsonschema.Draft202012Validator(schema)


def example(name):
    return json.loads((SCHEMAS / 'examples' / (name + '.json')).read_text(encoding='utf-8'))


def valid(name, doc):
    return not list(validator(name).iter_errors(doc))


@pytest.mark.parametrize('name', NAMES)
def test_schemas_are_valid_and_versioned(name):
    schema = json.loads((SCHEMAS / (name + '.schema.json')).read_text(encoding='utf-8'))
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema['properties']['schema'] == {'const': name + '/1'}
    assert schema['$id'] == 'reel-scribe/contracts/' + name + '/1'


def test_every_example_validates_against_its_schema():
    # <operation>.examples.json are the request examples (tests/runtime/test_request_schemas.py)
    paths = [p for p in sorted((SCHEMAS / 'examples').glob('*.json')) if not p.name.endswith('.examples.json')]
    assert {p.name.split('.')[0] for p in paths} == set(NAMES)
    for path in paths:
        doc = json.loads(path.read_text(encoding='utf-8'))
        assert doc['schema'] == path.name.split('.')[0] + '/1'
        assert valid(path.name.split('.')[0], doc), path.name


def test_intent_digest_is_the_runtime_fingerprint_of_the_intent():
    intent = example('edit-intent.replace-hug')
    receipt = example('write-receipt.replace-hug')
    assert receipt['intent_digest'] == fingerprint(intent)
    assert receipt['edit_id'] == intent['edit_id'] and receipt['base_version'] == intent['base_version']


def test_edit_intent_rules():
    good = example('edit-intent.replace-hug')
    for field in ('base_version', 'edit_id', 'frozen'):
        broken = copy.deepcopy(good)
        del broken[field]
        assert not valid('edit-intent', broken), field
    missing_policy = copy.deepcopy(good)
    del missing_policy['params']['audio_policy']
    assert not valid('edit-intent', missing_policy)
    extra = copy.deepcopy(good)
    extra['params']['document'] = {'plan': {}}
    assert not valid('edit-intent', extra), 'whole documents must not ride along with an intent'
    both = copy.deepcopy(good)
    both['params']['source']['source_id'] = 's1'
    assert not valid('edit-intent', both)
    unknown = copy.deepcopy(good)
    unknown['op'] = 'rewrite_document'
    assert not valid('edit-intent', unknown)
    adopt = example('edit-intent.adopt-generation')
    del adopt['params']['reuse_review']
    assert valid('edit-intent', adopt), 'reuse review is only needed once the Work has moved on'


def test_write_receipt_outcome_and_readback_rules():
    committed = example('write-receipt.replace-hug')
    rejected = example('write-receipt.rejected-frozen')
    no_version = copy.deepcopy(committed)
    no_version['new_version'] = None
    assert not valid('write-receipt', no_version)
    with_rejection = copy.deepcopy(committed)
    with_rejection['rejection'] = rejected['rejection']
    assert not valid('write-receipt', with_rejection)
    unexplained = copy.deepcopy(rejected)
    del unexplained['rejection']
    assert not valid('write-receipt', unexplained)
    moved = copy.deepcopy(rejected)
    moved['new_version'] = committed['new_version']
    assert not valid('write-receipt', moved)
    vague = copy.deepcopy(committed)
    vague['readback']['status'] = 'done'
    assert not valid('write-receipt', vague)
    unrecorded = copy.deepcopy(committed)
    unrecorded['cost']['tokens'] = 0
    assert valid('write-receipt', unrecorded)
    unrecorded['cost']['tokens'] = 'unknown'
    assert not valid('write-receipt', unrecorded)


def test_task_spec_rules():
    spec = example('task-spec.revision-hug')
    unbound = copy.deepcopy(spec)
    del unbound['work']
    assert not valid('task-spec', unbound), 'a revision task must name the Work it revises'
    analysis = copy.deepcopy(unbound)
    analysis['delivery_mode'] = {'value': 'analysis', 'source': 'utterance'}
    assert valid('task-spec', analysis)
    remote = copy.deepcopy(spec)
    remote['state_authority'] = 'remote'
    assert not valid('task-spec', remote)
    unsourced = copy.deepcopy(spec)
    del unsourced['frozen'][0]['source']
    assert not valid('task-spec', unsourced)
    priced = copy.deepcopy(spec)
    priced['budget']['credits'] = {'amount': 448, 'currency': 'xjm'}
    assert not valid('task-spec', priced)
    priced['budget']['credits']['currency'] = 'XJM'
    assert valid('task-spec', priced)


def test_evidence_record_rules():
    record = example('evidence-record.reunion-glance')
    for path in (('method', 'audio_heard'), ('method', 'frame_interval_s'), ('considered_but_rejected',)):
        broken = copy.deepcopy(record)
        target = broken
        for key in path[:-1]:
            target = target[key]
        del target[path[-1]]
        assert not valid('evidence-record', broken), path
    anonymous = copy.deepcopy(record)
    del anonymous['asset']['path']
    assert not valid('evidence-record', anonymous)
    reasonless = copy.deepcopy(record)
    del reasonless['considered_but_rejected'][0]['reason']
    assert not valid('evidence-record', reasonless)
    unseen = copy.deepcopy(record)
    unseen['method']['frame_interval_s'] = None
    assert valid('evidence-record', unseen), 'null records that the picture was not looked at'


def test_edit_intent_ops_added_in_v2_1():
    """set_clip, trim_clip and edit_caption: the R0.7 baseline needs them (T01, T05-T08)."""
    base = example('edit-intent.replace-hug')

    def make(op, params):
        return {**base, 'op': op, 'params': params}

    assert valid('edit-intent', make('set_clip', {'clip_id': 'c2', 'gain_db': -3}))
    assert valid('edit-intent', make('set_clip', {'clip_id': 'c5', 'mute': True}))
    assert not valid('edit-intent', make('set_clip', {'clip_id': 'c2'}))
    assert not valid('edit-intent', make('set_clip', {'clip_id': 'c2', 'gain_db': -3, 'speed': 2}))
    assert not valid('edit-intent', make('set_clip', {'clip_id': 'c2', 'gain_db': -200}))
    assert valid('edit-intent', make('trim_clip', {'clip_id': 'c1', 'end': 1.8}))
    assert not valid('edit-intent', make('trim_clip', {'clip_id': 'c1'}))
    assert valid('edit-intent', make('edit_caption', {'caption_id': 'cap2', 'text': '三点之前提交'}))
    assert not valid('edit-intent', make('edit_caption', {'caption_id': 'cap2', 'text': ''}))
    assert not valid('edit-intent', make('edit_caption', {'caption_id': 'cap2'}))
    assert valid('edit-intent', make('set_caption_style', {'font_size': 42, 'color_rgb': 'FFFFFF'}))
    assert not valid('edit-intent', make('set_caption_style', {}))
    assert not valid('edit-intent', make('set_caption_style', {'color_rgb': 'white'}))
    assert valid('edit-intent', make('restore_version', {'sequence': 1}))
    assert not valid('edit-intent', make('restore_version', {'sequence': 0}))
    assert valid('edit-intent', {**base, 'frozen': ['positions:c3..c5', 'duration']})
    words = {'path': '/w/talk.words.json', 'sha256': '0' * 64}
    assert valid(
        'edit-intent', make('trim_words', {'transcript': words, 'word_ids': ['w2'], 'protected_word_ids': ['w1']})
    )
    assert not valid('edit-intent', make('trim_words', {'word_ids': ['w2']})), 'cuts need the transcript they come from'
    assert not valid(
        'edit-intent',
        make(
            'trim_words',
            {
                'transcript': words,
                'word_ids': ['w2'],
                'boundary_evidence': {'method': 'looked-fine', 'artifact': words},
            },
        ),
    )
    assert valid('edit-intent', make('restore_words', {'transcript': words, 'word_ids': ['w2']}))


def test_write_channel_structure_check_agrees_with_the_schema():
    import write_channel

    base = example('edit-intent.replace-hug')
    cases = [
        base,
        {**base, 'op': 'set_clip', 'params': {'clip_id': 'c2', 'gain_db': -3}},
        {**base, 'op': 'set_clip', 'params': {'clip_id': 'c2'}},
        {**base, 'op': 'trim_clip', 'params': {'clip_id': 'c1', 'end': 1.8, 'speed': 2}},
        {**base, 'op': 'rewrite_document', 'params': {}},
        {**base, 'schema': 'edit-intent/2'},
        {k: v for k, v in base.items() if k != 'frozen'},
        {**base, 'author': 'agent'},
        {**base, 'params': {**base['params'], 'source': {**base['params']['source'], 'source_id': 's1'}}},
        {**base, 'params': {**base['params'], 'audio_policy': 'loud'}},
        {**base, 'op': 'set_caption_style', 'params': {}},
        {**base, 'op': 'set_caption_style', 'params': {'font_size': 42}},
        {**base, 'op': 'restore_version', 'params': {'sequence': 2, 'fields': []}},
    ]
    for case in cases:
        try:
            write_channel.check_intent(case)
            runtime_ok = True
        except write_channel.Rejection:
            runtime_ok = False
        assert runtime_ok == valid('edit-intent', case), case


def test_compliance_signoff_rules():
    signoff = example('compliance-signoff.example')
    unsigned = {k: v for k, v in signoff.items() if k != 'confirmed_by'}
    assert not valid('compliance-signoff', unsigned)
    licence = {**signoff, 'waivers': [{'check': 'license-or-filing-no', 'reason': 'later'}]}
    assert not valid('compliance-signoff', licence), 'a missing filing number cannot be waived'
    reasonless = {**signoff, 'waivers': [{'check': 'ad-words', 'reason': ''}]}
    assert not valid('compliance-signoff', reasonless)

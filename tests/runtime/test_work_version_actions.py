"""work-version actions that had no direct test: style-card relink and protection changes (success and refusal).

Real Work SQLite with declared synthetic clock metadata; no media is decoded or rendered.
"""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_generation_intents as fixtures
import work_ops
from contract_core import ContractError, sha256


@pytest.fixture
def styled(tmp_path):
    contracts = fixtures.GenerationIntentContracts()
    contracts.setUp()
    try:
        base = contracts.work_fixture()
        card = (tmp_path / 'cards' / 'old' / 'card.json').resolve()
        card.parent.mkdir(parents=True)
        card.write_text('{"style": "synthetic card, not a real look"}\n', encoding='utf-8')
        document = dict(
            base['document'],
            style_bindings={
                '*': {
                    'family': 'synthetic',
                    'style_id': 'plain',
                    'version': '1',
                    'card': {'path': str(card), 'sha256': sha256(card)},
                    'parameters': {},
                }
            },
        )
        store = tmp_path / 'styled.sqlite3'
        calls = []

        def call(action, **fields):
            output = tmp_path / ('op-%d' % len(calls))
            output.mkdir()
            calls.append(output)
            return work_ops.work_version(
                {'operation': 'work-version', 'action': action, 'store': str(store), **fields}, output, base['tools']
            )

        state = call('init', work_id='styled', document=document, author='agent', message='Styled fixture')
        yield {'call': call, 'state': state, 'card': card, 'tmp': tmp_path}
    finally:
        contracts.doCleanups()


def test_relink_moves_only_the_card_path_and_keeps_history(styled):
    old = styled['card']
    new = (styled['tmp'] / 'cards' / 'new' / 'card.json').resolve()
    new.parent.mkdir(parents=True)
    shutil.copyfile(old, new)
    digest = sha256(old)
    result = styled['call'](
        'relink-style-resources',
        expected_version=styled['state']['version'],
        relocations=[
            {'style_key': '*', 'from': {'path': str(old), 'sha256': digest}, 'to': {'path': str(new), 'sha256': digest}}
        ],
        message='Cards moved to a new folder',
        author='agent',
    )
    assert result['action'] == 'relink-style-resources'
    assert result['history_preserved'] is True
    assert result['document']['style_bindings']['*']['card'] == {'path': str(new), 'sha256': digest}
    assert result['previous_version'] == styled['state']['version']
    assert [r['style_key'] for r in result['relocations']] == ['*']
    assert 'render' in result['invalidated'] and 'protection_validation' in result
    assert result['protection_validation']['mode'] == 'NOT_RUN'
    history = styled['call']('read')['history']
    assert [row['action'] for row in history] == ['init', 'relink-style-resources']


def test_relink_rejects_a_card_whose_bytes_changed(styled):
    old = styled['card']
    new = (styled['tmp'] / 'cards' / 'new' / 'card.json').resolve()
    new.parent.mkdir(parents=True)
    new.write_text('{"style": "different bytes"}\n', encoding='utf-8')
    with pytest.raises(ContractError, match='STYLE_RELOCATION_SHA256_CHANGED'):
        styled['call'](
            'relink-style-resources',
            expected_version=styled['state']['version'],
            relocations=[
                {
                    'style_key': '*',
                    'from': {'path': str(old), 'sha256': sha256(old)},
                    'to': {'path': str(new), 'sha256': sha256(new)},
                }
            ],
            message='Changed card',
            author='agent',
        )


@pytest.mark.parametrize(
    'basis, error', [('  ', 'PROTECTION_CHANGE_BASIS_REQUIRED'), ('Remove nothing', 'NO_CHANGE_TO_COMMIT')]
)
def test_set_protection_needs_a_basis_and_a_real_change(styled, basis, error):
    with pytest.raises(ContractError, match=error):
        styled['call'](
            'set-protection',
            expected_version=styled['state']['version'],
            protection=None,
            change_basis=basis,
            message='Protection change',
            author='human',
        )
    assert [row['action'] for row in styled['call']('read')['history']] == ['init']


def protection(ref, start=0.2, end=0.8):
    """A declared claim on the synthetic clip; validated as mapping, not as meaning."""
    return {
        'schema': 'work-evidence-protection/1',
        'units': [
            dict(
                id='u',
                label='u',
                kind='claim',
                speaker='human',
                modality='video',
                source=ref,
                start=start,
                end=end,
                evidence=ref,
                requires=[],
            )
        ],
        'required_units': ['u'],
        'occurrences': [dict(id='o', unit_id='u', carriers=[dict(type='clip-video', id='clip')], dependencies={})],
        'chapters': [dict(id='c', title='synthetic', occurrence_ids=['o'])],
    }


def test_set_protection_adds_then_removes_a_validated_protection_and_records_both_digests(styled):
    current = styled['call']('read')
    ref = current['document']['plan']['sources']['source']
    added = styled['call'](
        'set-protection',
        expected_version=styled['state']['version'],
        protection=protection(ref),
        change_basis='Protect the declared claim',
        message='Add protection',
        author='human',
    )
    assert added['previous_protection_sha256'] is None and added['protection_sha256']
    assert added['invalidated'] == ['evidence-map', 'content-review', 'listening-review']
    assert added['semantic_review'] == 'NOT_RUN' and 'not proof of human approval' in added['authorization']
    assert styled['call']('read')['document']['evidence_protection'] == protection(ref)
    removed = styled['call'](
        'set-protection',
        expected_version=added['version'],
        protection=None,
        change_basis='The claim was cut',
        message='Remove protection',
        author='human',
    )
    assert removed['previous_protection_sha256'] == added['protection_sha256'] and removed['protection_sha256'] is None
    after = styled['call']('read')
    assert 'evidence_protection' not in after['document']
    assert [row['action'] for row in after['history']] == ['init', 'set-protection', 'set-protection']


def test_set_protection_outside_the_carrier_is_refused_and_nothing_is_committed(styled):
    ref = styled['call']('read')['document']['plan']['sources']['source']
    with pytest.raises(ContractError, match='SOURCE_RANGE_INVALID'):  # the clip is 0–1 s
        styled['call'](
            'set-protection',
            expected_version=styled['state']['version'],
            protection=protection(ref, 0.5, 1.5),
            change_basis='Protect past the clip',
            message='Bad protection',
            author='human',
        )
    assert [row['action'] for row in styled['call']('read')['history']] == ['init']

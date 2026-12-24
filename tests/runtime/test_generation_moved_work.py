"""Adopting generated results after the bound Work has moved on (architecture v2.1 P1).

Several shots bound to one animatic Work version, and a pickup shot whose Work keeps
changing while it generates. The ordinary adoption gate must refuse; the explicit reuse
branch, a current-use review and the Work-version CAS must adopt without resubmitting.
Synthetic bytes and declared clocks only: no media decoding or aesthetic acceptance.
"""

from contextlib import closing
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
from generation_tasks import Conflict, GenerationStore, ProviderCapabilities, ProviderObservation, SubmissionAck
import editing_runtime
import work_ops


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')
    return path


class ShotAdapter:
    """Same-key lookup provider whose output bytes are distinct per shot."""

    provider_id = 'synthetic'

    def __init__(self, root, label):
        root.mkdir(parents=True, exist_ok=True)
        self.root = root
        self.submits = []
        self.output = root / (label + '-result.bin')
        self.output.write_bytes(('Synthetic result for ' + label + '; not generated media.\n').encode())

    def capabilities(self):
        return ProviderCapabilities('XJM', False, True)

    def submit(self, payload, *, idempotency_key, max_cost_micros):
        self.submits.append(idempotency_key)
        return SubmissionAck('jobs/' + idempotency_key, 'RUNNING')

    def query(self, *, idempotency_key, provider_task_id):
        response = write_json(
            self.root / (idempotency_key + '-response.json'), {'job': 'jobs/' + idempotency_key, 'status': 'SUCCEEDED'}
        )
        return ProviderObservation(
            'SUCCEEDED',
            provider_task_id='jobs/' + idempotency_key,
            actual_cost_micros=None,
            result_available=True,
            response_path=str(response),
            response_sha256=digest(response),
            output_id='outputs/' + idempotency_key,
            output_checksum_sha256=digest(self.output),
        )


class DeclaredClockTools:
    """Declared fixture metadata for Work CAS only; no probe or encode claim."""

    def probe(self, path):
        return {'duration': 1, 'streams': [{'codec_type': 'video', 'index': 0}]}

    def selected_video_clock(self, path, media, start, end):
        return {
            'stream_index': 0,
            'stream_selector': 'v:0',
            'time_base': '1/24',
            'observed_intervals': [['0', '1']],
            'playback_intervals': [['0', '1']],
            'max_observed_frame_duration': '1/24',
            'observation_window': ['0', '1'],
            'observation': 'Synthetic fixture declaration; not decoded media',
        }


SHOTS = ('shot-a', 'shot-b', 'pickup')


class MovedWorkAdoption(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='generation-moved-work-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.tools = DeclaredClockTools()
        self.store = GenerationStore(self.root / 'tasks.sqlite3')
        self.store.create_budget('batch-1', 'XJM', 3 * 224 * 10**6)
        self.work_store = self.root / 'animatic.sqlite3'
        self.ops = 0
        sources, clips = {}, []
        for shot in SHOTS:
            placeholder = self.root / (shot + '-placeholder.bin')
            placeholder.write_bytes(('Animatic placeholder for ' + shot + '\n').encode())
            sources[shot] = {'path': str(placeholder), 'sha256': digest(placeholder)}
            clips.append({'id': shot, 'source_id': shot, 'start': 0, 'end': 1, 'gain_db': 0})
        self.v0_document = {
            'schema': 'work-document/1',
            'plan': {
                'schema': 'execution-plan/1',
                'fps': '24',
                'width': 64,
                'height': 64,
                'fit': 'contain',
                'sources': sources,
                'clips': clips,
            },
            'captions': {},
            'caption_style': None,
            'audio_tracks': {},
            'style_bindings': {},
            'notes': {'manual-note': 'Hand-written note that every adoption must keep.'},
            'visual_layers': {},
        }
        self.v0 = self.work(
            'init',
            work_id='registration-desk-animatic',
            document=self.v0_document,
            author='agent',
            message='Animatic Work with one placeholder per shot',
        )

    # -- Work helpers -------------------------------------------------------------------
    def work(self, action, **kwargs):
        self.ops += 1
        output = self.root / ('work-op-' + str(self.ops))
        output.mkdir()
        return work_ops.work_version(
            {'operation': 'work-version', 'action': action, 'store': str(self.work_store), **kwargs}, output, self.tools
        )

    @staticmethod
    def token(state):
        return {key: state[key] for key in ('work_id', 'version', 'document_sha256')}

    def revise(self, base, document, name, *, sources=(), notes=()):
        output = self.root / name
        output.mkdir()
        scope = {
            'clip_ids': list(sources),
            'source_ids': list(sources),
            'caption_ids': [],
            'audio_ids': [],
            'style_keys': [],
            'note_keys': list(notes),
            'output_fields': [],
            'caption_style': False,
            'freeze_positions': list(SHOTS),
            'freeze_duration': True,
        }
        work_ops.timeline_revise(
            {
                'operation': 'timeline-revise',
                'base_version': base['version'],
                'document': base['document'],
                'expected_document_sha256': base['document_sha256'],
                'candidate': document,
                'scope': scope,
            },
            output,
            self.tools,
        )
        return output / 'candidate.json'

    def commit(self, head, candidate, message):
        return self.work(
            'commit',
            expected_version=head['version'],
            candidate={'path': str(candidate), 'sha256': digest(candidate)},
            author='agent',
            message=message,
        )

    def with_result(self, base, shot, task):
        document = copy.deepcopy(base['document'])
        document['plan']['sources'][shot] = {'path': task['result_path'], 'sha256': task['result_sha256']}
        return document

    # -- Generation helpers ----------------------------------------------------------------
    def verified(self, shot, binding):
        adapter = ShotAdapter(self.root / shot, shot)
        task = self.store.create_task(
            idempotency_key='submit-' + shot,
            provider_id='synthetic',
            model='seedance-2.5',
            kind='video',
            payload={'shot_id': shot, 'purpose': 'fill ' + shot},
            budget_key='batch-1',
            max_cost_micros=224 * 10**6,
            work_binding=self.token(binding),
        )
        self.store.submit_once(task['task_id'], adapter)
        task = self.store.poll(task['task_id'], adapter)
        source_ref = 'synthetic-output:' + task['provider_output_id']
        self.store.begin_output_attempt(task['task_id'], shot + '-download', 'explicit-import', source_ref)
        receipt = write_json(
            self.root / (shot + '-receipt.json'),
            {
                'schema': 'generation-output-receipt/1',
                'task_id': task['task_id'],
                'provider_id': task['provider_id'],
                'provider_task_id': task['provider_task_id'],
                'provider_output_id': task['provider_output_id'],
                'provider_response_sha256': task['provider_response_sha256'],
                'provider_output_checksum_sha256': task['provider_output_checksum_sha256'],
                'attempt_key': shot + '-download',
                'source_kind': 'explicit-import',
                'source_ref': source_ref,
                'result_path': str(adapter.output),
                'result_sha256': digest(adapter.output),
            },
        )
        return self.store.record_result(task['task_id'], receipt, digest(receipt)), adapter

    def accept_on_bound_version(self, task, shot):
        """The director's ordinary review, made against the version the task was bound to."""
        candidate = self.revise(self.v0, self.with_result(self.v0, shot, task), shot + '-origin', sources=[shot])
        review = write_json(
            self.root / (shot + '-origin-review.json'),
            {
                'schema': 'generation-candidate-review/1',
                'task_id': task['task_id'],
                'candidate_sha256': digest(candidate),
                'result_sha256': task['result_sha256'],
                'result_receipt_sha256': task['result_receipt_sha256'],
                'provider_output_id': task['provider_output_id'],
                'decision': 'ACCEPT',
                'rationale': 'Synthetic: this take serves the purpose stated in the shot card.',
            },
        )
        self.store.record_review(task['task_id'], candidate, digest(candidate), review, digest(review))
        return candidate, review

    def current_use(self, task, shot, head, origin_candidate, origin_review, name):
        """Candidate on the current head plus the current-use review the reuse branch requires."""
        candidate = self.revise(head, self.with_result(head, shot, task), name, sources=[shot])
        body = {
            'schema': 'generation-reuse-review/1',
            'task_id': task['task_id'],
            'result_sha256': task['result_sha256'],
            'result_receipt_sha256': task['result_receipt_sha256'],
            'origin_candidate_sha256': digest(origin_candidate),
            'origin_review_sha256': digest(origin_review),
            'target_work': self.token(head),
            'candidate_sha256': digest(candidate),
            'decision': 'ACCEPT',
            'rationale': 'Synthetic: still serves the shot purpose in the current version.',
        }
        proof = write_json(self.root / (name + '-reuse-review.json'), body)
        reuse = {
            key: body[key]
            for key in ('result_sha256', 'result_receipt_sha256', 'origin_candidate_sha256', 'origin_review_sha256')
        }
        reuse.update(intent='reuse-verified-result', review_path=str(proof), review_sha256=digest(proof))
        return candidate, reuse

    def ledger(self):
        with closing(sqlite3.connect(self.store.path)) as db, db:
            return {
                name: db.execute('SELECT * FROM ' + name + ' ORDER BY rowid').fetchall()
                for name in ('budgets', 'tasks', 'candidate_reviews', 'output_attempts')
            }

    # -- Contracts ----------------------------------------------------------------------
    def test_g5_shots_bound_to_one_version_are_adopted_in_turn(self):
        task_a, adapter_a = self.verified('shot-a', self.v0)
        task_b, adapter_b = self.verified('shot-b', self.v0)
        self.assertNotEqual(task_a['result_sha256'], task_b['result_sha256'])

        origin_a, _ = self.accept_on_bound_version(task_a, 'shot-a')
        gate_a = self.store.adoption_gate(task_a['task_id'], self.token(self.v0), origin_a, digest(origin_a))
        self.assertEqual(gate_a['expected_work'], self.token(self.v0))
        v1 = self.commit(self.v0, origin_a, 'Adopt shot A into its placeholder')
        v1 = self.work('read')

        origin_b, review_b = self.accept_on_bound_version(task_b, 'shot-b')
        with self.assertRaisesRegex(Conflict, 'WORK_HEAD_CHANGED'):
            self.store.adoption_gate(task_b['task_id'], self.token(v1), origin_b, digest(origin_b))

        candidate_b, reuse_b = self.current_use(task_b, 'shot-b', v1, origin_b, review_b, 'shot-b-on-v1')
        gate_b = self.store.adoption_gate(
            task_b['task_id'], self.token(v1), candidate_b, digest(candidate_b), reuse=reuse_b
        )
        self.assertEqual(gate_b['status'], 'READY_FOR_WORK_VERSION_CAS_ONLY')
        self.assertFalse(gate_b['publishable'])
        self.assertEqual(gate_b['expected_work'], self.token(v1))
        self.commit(v1, candidate_b, 'Adopt shot B after shot A moved the head')

        actual = self.work('read')
        sources = actual['document']['plan']['sources']
        self.assertEqual(sources['shot-a']['sha256'], task_a['result_sha256'])
        self.assertEqual(sources['shot-b']['sha256'], task_b['result_sha256'])
        self.assertEqual(sources['pickup'], self.v0_document['plan']['sources']['pickup'])
        self.assertEqual(actual['document']['notes'], self.v0_document['notes'])
        self.assertEqual((adapter_a.submits, adapter_b.submits), (['submit-shot-a'], ['submit-shot-b']))

    def test_g6_pickup_survives_two_unrelated_edits_while_generating(self):
        task, adapter = self.verified('pickup', self.v0)
        origin, review = self.accept_on_bound_version(task, 'pickup')
        head = self.v0
        for step in (1, 2):
            document = copy.deepcopy(head['document'])
            document['notes']['edit-' + str(step)] = 'Unrelated edit made while the pickup generated.'
            self.commit(
                head,
                self.revise(head, document, 'unrelated-' + str(step), notes=['edit-' + str(step)]),
                'Unrelated edit',
            )
            head = self.work('read')
        with self.assertRaisesRegex(Conflict, 'WORK_HEAD_CHANGED'):
            self.store.adoption_gate(task['task_id'], self.token(head), origin, digest(origin))

        candidate, reuse = self.current_use(task, 'pickup', head, origin, review, 'pickup-on-v2')
        gate = self.store.adoption_gate(task['task_id'], self.token(head), candidate, digest(candidate), reuse=reuse)
        self.assertEqual(gate['expected_work'], self.token(head))
        self.commit(head, candidate, 'Adopt the pickup into the current version')
        actual = self.work('read')
        self.assertEqual(actual['document']['plan']['sources']['pickup']['sha256'], task['result_sha256'])
        self.assertEqual(set(actual['document']['notes']), {'manual-note', 'edit-1', 'edit-2'})
        self.assertEqual(adapter.submits, ['submit-pickup'])

    def test_g7_review_for_an_older_head_cannot_adopt_into_a_newer_one(self):
        task, adapter = self.verified('pickup', self.v0)
        origin, review = self.accept_on_bound_version(task, 'pickup')
        document = copy.deepcopy(self.v0['document'])
        document['notes']['edit-1'] = 'First unrelated edit.'
        self.commit(self.v0, self.revise(self.v0, document, 'unrelated-1', notes=['edit-1']), 'Edit 1')
        v1 = self.work('read')
        stale_candidate, stale_reuse = self.current_use(task, 'pickup', v1, origin, review, 'pickup-on-v1')
        document = copy.deepcopy(v1['document'])
        document['notes']['edit-2'] = 'Second unrelated edit lands before adoption.'
        self.commit(v1, self.revise(v1, document, 'unrelated-2', notes=['edit-2']), 'Edit 2')
        v2 = self.work('read')

        before = self.ledger()
        with self.assertRaisesRegex(Conflict, 'CANDIDATE_BASE_CONFLICT'):
            self.store.adoption_gate(
                task['task_id'], self.token(v2), stale_candidate, digest(stale_candidate), reuse=stale_reuse
            )
        new_candidate, _ = self.current_use(task, 'pickup', v2, origin, review, 'pickup-on-v2')
        with self.assertRaisesRegex(Conflict, 'REUSE_REVIEW_BINDING_MISMATCH'):
            self.store.adoption_gate(
                task['task_id'], self.token(v2), new_candidate, digest(new_candidate), reuse=stale_reuse
            )
        self.assertEqual(self.ledger(), before)
        with self.assertRaisesRegex(editing_runtime.ContractError, 'WORK_VERSION_CONFLICT'):
            self.commit(v1, stale_candidate, 'A stale candidate must not move the head')
        self.assertEqual(self.work('read')['version'], v2['version'])
        self.assertEqual(adapter.submits, ['submit-pickup'])


if __name__ == '__main__':
    unittest.main()

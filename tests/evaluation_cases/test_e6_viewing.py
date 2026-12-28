"""E6 blind viewing: who watches what, what a page gives away, and the way back to a decision."""

import collections
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('e6_viewing', ROOT / 'evals/e6/viewing.py')
viewing = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(viewing)
decide, PLAIN, AGENT = viewing.decide, viewing.PLAIN, viewing.AGENT
PACKS = ['bold@0.1.0', 'notebook@0.1.0', 'redline@0.1.0']
PEOPLE = {f'v{n:02d}': {'consent_ref': f'C-{n}'} for n in range(1, 19)}


class Study:
    def __init__(self, root, talks=26):
        self.root, self.round, self.ids = root, 0, [f'talk{n:02d}' for n in range(talks)]
        for n, talk in enumerate(self.ids):
            blind = root / 'runs' / talk / 'blind'
            blind.mkdir(parents=True)
            letters = dict(zip('ABCDE', [*PACKS, PLAIN, AGENT][n % 5 :] + [*PACKS, PLAIN, AGENT][: n % 5], strict=True))
            arms = {}
            for letter, arm in letters.items():
                (blind / f'{letter}.mp4').write_bytes(f'{talk} {arm}'.encode())
                sha = hashlib.sha256(f'{talk} {arm}'.encode()).hexdigest()
                checks = {'B0': {'status': 'PASSED', 'failed': {}, 'not_run': []}}
                if arm != AGENT:
                    arms[arm] = {'events': {'SCHEDULED': 1}, 'same_cut': True, 'release_checks': checks}
                    arms[arm]['delivered'] = {'sha256': sha}
            self.write(talk, 'arms.json', {'arms': arms, 'deviations': [], 'definition': {'sha256': 'd'}})
            self.write(talk, 'unblind.json', letters)
        prepared = {'materials': [{'id': i} for i in self.ids], 'per_pack': {p: {'ids': self.ids} for p in PACKS}}
        (root / 'prepared.json').write_text(json.dumps(prepared), encoding='utf-8')
        question = [{'q': f'第 {n} 题 <b>', 'choices': ['甲', '乙', '丙'], 'answer': '乙'} for n in (1, 2)]
        (root / 'questions.json').write_text(json.dumps({i: question for i in self.ids}), encoding='utf-8')
        self.people(PEOPLE)

    def write(self, talk, name, value):
        (self.root / 'runs' / talk / name).write_text(json.dumps(value), encoding='utf-8')

    def people(self, value):
        (self.root / 'viewers.json').write_text(json.dumps(value), encoding='utf-8')

    def make(self, answers=(), seed=7):
        self.round += 1
        self.out = self.root / f'viewing-{self.round}'
        paths = (self.root / n for n in ('prepared.json', 'runs', 'questions.json', 'viewers.json'))
        return viewing.make(*paths, self.out, answers, seed)

    def pages(self):
        for page in sorted((self.out / 'share').glob('*.html')):
            data = page.read_text(encoding='utf-8').split('type="application/json">')[1].split('</script>')[0]
            yield json.loads(data)

    def arm(self, name):
        talk, arm = (self.out / 'share' / 'media' / f'{name}.mp4').read_text().split(' ')
        return talk, arm

    def answers(self, better):
        """What the pages save when everybody chooses by ``better(first arm, second arm, viewer)``."""
        for page in self.pages():
            rows = []
            for i in page['items']:
                choice = better(self.arm(i['left'])[1], self.arm(i['right'])[1], page['viewer'])
                rows.append({'item': i['item'], 'better': choice, 'publishable': {'left': True, 'right': True}})
                rows[-1].update(seconds=90, picked=i['questions'] and [1, 1])
            yield {'schema': 'e6-viewing/1', 'plan': page['plan'], 'viewer': page['viewer'], 'answers': rows}

    def collect(self, returned, answers=()):
        return viewing.collect(json.loads((self.out / 'plan.json').read_text(encoding='utf-8')), returned, answers)

    def decide(self, answers):
        (self.root / 'answers.jsonl').write_text('\n'.join(map(json.dumps, answers)), encoding='utf-8')
        return decide.decide(self.root / 'prepared.json', self.root / 'runs', self.root / 'answers.jsonl')


def packs_win(first, second, viewer):
    """The pack, but for one viewer in five."""
    pack = 'left' if first in PACKS else 'right'
    return pack if int(viewer[1:]) % 5 else 'same'


@pytest.fixture
def study(tmp_path):
    return Study(tmp_path)


def test_the_first_round_asks_five_viewers_for_24_talks_and_shares_the_work(study):
    made = study.make()
    assert made['comparisons'] == 3 * 24 * 2 and made['talks'] == 24 and made['settled'] == {}
    assert sum(made['for_each_viewer'].values()) == 720 and set(made['for_each_viewer'].values()) <= {39, 40, 41}
    viewers, first, asked, asked_first = collections.defaultdict(set), collections.Counter(), set(), set()
    for page in study.pages():
        met = set()
        for item in page['items']:
            (talk, left), (same, right) = study.arm(item['left']), study.arm(item['right'])
            assert talk == same and len({left, right} & {PLAIN, AGENT}) == 1
            viewers[talk, frozenset((left, right))].add(page['viewer'])
            first[left in PACKS] += 1
            assert bool(item['questions']) == (talk not in met), (
                'asked the first time a viewer meets the talk, only then'
            )
            if item['questions']:
                asked_first.add((talk, left))
            met.add(talk)
        asked |= met
    assert len(viewers) == 144 and all(len(v) == 5 for v in viewers.values())
    assert abs(first[True] - first[False]) < 72, 'packs and baselines are first about equally often'
    assert asked_first >= {(talk, arm) for talk in asked for arm in (*PACKS, PLAIN)}


def test_nothing_the_viewers_get_names_an_arm_a_talk_or_a_right_answer(study):
    study.make()
    shared = [p for p in (study.out / 'share').rglob('*') if p.is_file()]
    assert not (study.out / 'share' / 'plan.json').exists() and (study.out / 'plan.json').exists()
    for path in shared:
        text = str(path.relative_to(study.out)) + (path.read_text(encoding='utf-8') if path.suffix == '.html' else '')
        assert not any(word in text for word in (*PACKS, PLAIN, AGENT, 'talk', 'answer"', 'letter')), path
    page = next(p for p in shared if p.suffix == '.html').read_text(encoding='utf-8')
    assert '<b>' not in page and '\\u003cb>' in page


def test_the_answers_lead_to_a_decision(study):
    study.make()
    rows, done = study.collect(study.answers(packs_win))
    assert len(rows) == 720 and all(answered == asked for answered, asked in done.values())
    assert sum('correct' in r for r in rows) == len({(r['viewer'], r['material']) for r in rows})
    assert all(r['correct'] == {r['left']: [True, True]} for r in rows if 'correct' in r)
    found = study.decide(rows)
    assert {p: f['decision'] for p, f in found.items()} == dict.fromkeys(PACKS, 'default')
    assert study.make(rows) == {'comparisons': 0, 'settled': dict.fromkeys(PACKS, 'default')}


def test_who_drops_out_is_replaced_and_nobody_judges_the_same_pair_twice(study):
    study.make()
    rows, _ = study.collect([a for a in study.answers(packs_win) if a['viewer'] != 'v03'])
    missing = 720 - len(rows)
    study.people({v: p for v, p in PEOPLE.items() if v != 'v03'})
    made = study.make(rows)
    assert sum(made['for_each_viewer'].values()) == missing
    rows, _ = study.collect(study.answers(packs_win), rows)
    assert len(rows) == 720 and study.decide(rows)[PACKS[0]]['decision'] == 'default', 'no ANSWERED_TWICE'


def test_an_open_result_asks_for_more_talks_and_a_settled_pack_for_none(tmp_path):
    study = Study(tmp_path, talks=90)
    study.make()

    def choice(first, second, viewer):
        pack, other = ('left', 'right') if first in PACKS else ('right', 'left')
        name = first if first in PACKS else second
        if name == PACKS[1] or (name == PACKS[2] and AGENT in (first, second)):
            return packs_win(first, second, viewer)
        return pack if name == PACKS[2] and int(viewer[1:]) % 10 in (1, 2, 3, 4, 5, 6) else other  # one loses

    rows, _ = study.collect(study.answers(choice))
    found = study.decide(rows)
    assert [found[p]['decision'] for p in PACKS] == ['not-released', 'default', 'more-materials']
    made = study.make(rows)  # beside B1-A the third pack has won already: only the open half is asked for
    needs = found[PACKS[2]]['against_plain']['needs']
    assert made['comparisons'] == needs - 24 and sorted(made['settled']) == PACKS[:2]
    rows, _ = study.collect(study.answers(choice), rows)
    assert study.decide(rows)[PACKS[2]]['materials'] == needs


def test_a_pack_that_fails_the_technical_gate_is_not_shown_to_anyone(study):
    manifest = json.loads((study.root / 'runs' / 'talk03' / 'arms.json').read_text(encoding='utf-8'))
    manifest['arms'][PACKS[1]]['release_checks']['B0']['failed'] = {'true-peak': '0.4 dBTP'}
    study.write('talk03', 'arms.json', manifest)
    made = study.make()
    assert made['comparisons'] == 2 * 24 * 2 and list(made['settled']) == [PACKS[1]]


def test_nobody_judges_a_talk_they_had_a_part_in(study):
    study.people({**PEOPLE, 'v05': {'consent_ref': 'C-5', 'not': ['talk02', 'talk09']}})
    study.make()
    mine = next(p for p in study.pages() if p['viewer'] == 'v05')
    assert not {study.arm(i['left'])[0] for i in mine['items']} & {'talk02', 'talk09'}


def test_what_cannot_be_shown_is_refused_before_anything_is_written(study):
    study.people({v: PEOPLE[v] for v in list(PEOPLE)[:4]})
    with pytest.raises(SystemExit, match='NOT_ENOUGH_VIEWERS'):
        study.make()
    study.people({**PEOPLE, 'v19': {}})
    with pytest.raises(SystemExit, match='NO_CONSENT_REF: v19'):
        study.make()
    study.people(PEOPLE)
    letters = json.loads((study.root / 'runs' / 'talk01' / 'unblind.json').read_text(encoding='utf-8'))
    of = {arm: study.root / 'runs' / 'talk01' / 'blind' / f'{letter}.mp4' for letter, arm in letters.items()}
    kept = of[PLAIN].read_bytes()
    of[PLAIN].write_bytes(b'another render')
    with pytest.raises(SystemExit, match='VERSION_CHANGED'):
        study.make()
    of[PLAIN].write_bytes(kept)
    of[AGENT].unlink()
    with pytest.raises(SystemExit, match='VERSION_MISSING.*B1-A'):
        study.make()
    (study.root / 'questions.json').write_text('{}', encoding='utf-8')
    with pytest.raises(SystemExit, match='QUESTIONS: talk00'):
        study.make()
    assert not list(study.root.glob('viewing-*'))


def test_answers_from_elsewhere_or_changed_later_are_refused(study):
    study.make()
    one, two = list(study.answers(packs_win))[:2]
    rows, _ = study.collect([one])
    assert study.collect([one], rows)[0] == rows, 'the same file twice adds nothing'
    with pytest.raises(SystemExit, match='NOT_ASKED'):
        study.collect([{**one, 'viewer': two['viewer']}])
    with pytest.raises(SystemExit, match='OTHER_PLAN'):
        study.collect([{**one, 'plan': 'x'}])
    changed = json.loads(json.dumps(one))
    changed['answers'][0]['publishable']['left'] = False
    with pytest.raises(SystemExit, match='ANSWERED_TWICE'):
        study.collect([changed], rows)

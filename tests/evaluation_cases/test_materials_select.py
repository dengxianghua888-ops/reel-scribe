"""evals/materials/select.py: the shortlist rules for E6 R0.11 and the speech check on openings."""
import importlib.util
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('materials_select', ROOT / 'evals' / 'materials' / 'select.py')
select = importlib.util.module_from_spec(spec)
spec.loader.exec_module(select)


def entry(eid, title, source='Category:A', allowed=True, width=1280, duration=200, description='', short='CC BY 3.0'):
    return {'id': eid, 'title': title, 'found_in': source, 'use': ['E7'], 'description': description,
            'licence': {'allowed': allowed, 'short': short}, 'media': {'width': width, 'duration': duration}}


@pytest.mark.parametrize('item, reason', [
    (entry('c1', 'File:专访非遗传承人：作品只送不卖.webm'), 'ok'),
    (entry('c2', 'File:Wikidata 中文講座 第一講.webm'), 'ok'),
    (entry('c3', 'File:专访非遗传承人.webm', allowed=False), 'licence'),
    (entry('c4', 'File:专访非遗传承人.webm', width=480), 'resolution'),
    (entry('c5', 'File:专访非遗传承人.webm', duration=40), 'duration'),
    (entry('c5b', 'File:专访非遗传承人.webm', duration=900), 'duration'),
    (entry('c5c', 'File:专访非遗传承人.webm', short='CC BY-SA 4.0'), 'licence'),
    (entry('c5d', 'File:专访非遗传承人.webm', short='Public domain'), 'ok'),
    (entry('c5e', 'File:专访非遗传承人.webm', short='CC0'), 'ok'),
    (entry('c5f', 'File:专访香港驻京办主任：加强合作.webm'), 'excluded-topic'),
    (entry('c5g', 'File:北京101中学 高三开学 讲解.webm'), 'excluded-topic'),
    (entry('c6', 'File:仪仗方队高擎党旗接受检阅.webm'), 'excluded-topic'),
    (entry('c7', 'File:专访立法会主席：聚焦经济民生.webm'), 'excluded-topic'),
    (entry('c8', 'File:Snowy fairyland in Jilin.webm'), 'not-a-speaker'),
    (entry('c9', 'File:Clip 17.webm', description='An interview with a ceramic artist'), 'ok'),
])
def test_eligibility_rules(item, reason):
    assert select.eligible(item)[1] == reason


def test_the_shortlist_caps_each_source_and_is_reproducible():
    registry = {'candidates': [entry(f'a{k}', f'File:专访{"甲乙丙丁戊己庚辛壬癸"[k]}老师.webm', 'Category:News') for k in range(10)]
                + [entry(f'b{k}', f'File:{"子丑寅"[k]}老师讲座.webm', 'Category:Talks') for k in range(3)]
                + [entry('x', 'File:阅兵.webm')]}
    report = select.shortlist(registry, per_source=4)
    ranked = sorted((e for e in registry['candidates'] if 'shortlist' in e), key=lambda e: e['shortlist']['rank'])
    assert report['shortlisted'] == 7 and report['by_source'] == {'Category:News': 4, 'Category:Talks': 3}
    assert report['reasons']['excluded-topic'] == 1 and all('E6-R0.11' in e['use'] for e in ranked)
    assert all(e['shortlist']['review'] == 'pending' for e in ranked), 'people-level checks stay with the organiser'
    again = {'candidates': [dict(e, use=['E7']) for e in registry['candidates']]}
    select.shortlist(again, per_source=4)
    assert [e['id'] for e in sorted((e for e in again['candidates'] if 'shortlist' in e), key=lambda e: e['shortlist']['rank'])] \
        == [e['id'] for e in ranked]


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg required')
def test_speech_share_separates_talk_from_silence(tmp_path):
    pytest.importorskip('numpy')
    talk, quiet = tmp_path / 'talk.wav', tmp_path / 'quiet.wav'
    # 8 s: a syllable-like tone burst for 0.6 s of every second, over a faint noise floor
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    "aevalsrc='0.002*random(0)+if(lt(mod(t,1),0.6),0.2*sin(2*PI*220*t),0)':s=16000:d=8", str(talk)], check=True)
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', "aevalsrc='0.002*random(0)':s=16000:d=8", str(quiet)],
                   check=True)
    assert select.speech_share(talk) > 0.9 and select.speech_share(quiet) < 0.2


def test_slices_of_one_recording_count_once():
    registry = {'candidates': [entry('a1', 'File:南榕廣場吳叡人老師演講 part 01.webm'), entry('a2', 'File:南榕廣場吳叡人老師演講 part 02.webm'),
                               entry('a3', 'File:陈老师讲座（上）.webm'), entry('a4', 'File:陈老师讲座（下）.webm'),
                               entry('a5', 'File:另一场讲座.webm')]}
    report = select.shortlist(registry)
    assert report['shortlisted'] == 3 and report['reasons']['same-recording'] == 2
    assert {e['id'] for e in registry['candidates'] if 'shortlist' in e} == {'a1', 'a3', 'a5'}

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


@pytest.mark.parametrize('a, b', [
    ('File:武汉：健身热持续升温 大批女学员火力拳开.webm', 'File:武汉：健身热持续升温 大批女学员火力“拳”开.webm'),
    ('File:20210213 中国哪里最有年味儿 洋教授眼中的中国年.webm', 'File:2021年2月13日 中国哪里最有年味儿？洋教授眼中的中国年.webm'),
    ('File:COSCUP 2022 OpenStreetMap x Wikidata 02.webm', 'File:COSCUP_2022_OpenStreetMap_x_Wikidata_03.webm'),
])
def test_reuploads_that_differ_in_punctuation_or_date_style_are_one_recording(a, b):
    assert select.recording({'title': a}) == select.recording({'title': b})


def test_two_interviews_of_one_speaker_stay_apart():
    assert select.recording({'title': 'File:徐卓一：初中开始训练 眼镜跨栏没掉过.webm'}) != \
        select.recording({'title': 'File:徐卓一：期望成为奥运会110米栏前八的第二个中国人.webm'})


def test_extending_the_shortlist_keeps_existing_ranks():
    registry = {'candidates': [entry(f'a{k}', f'File:专访{"甲乙丙丁戊己庚辛壬癸"[k]}老师.webm', 'Category:News') for k in range(10)]
                + [entry('d1', 'File:2021年2月13日 专访甲老师.webm', 'Category:News')]}
    select.shortlist(registry, per_source=4)
    before = {e['id']: e['shortlist']['rank'] for e in registry['candidates'] if 'shortlist' in e}
    report = select.extend(registry)
    after = {e['id']: e['shortlist']['rank'] for e in registry['candidates'] if 'shortlist' in e}
    assert all(after[i] == r for i, r in before.items()), 'fetched openings keep their place'
    assert sorted(after.values()) == list(range(1, len(after) + 1)) and report['appended'] == len(after) - len(before)
    assert len(after) == 10, 'the re-upload of 专访甲老师 with a date prefix is not added as a new recording'


def test_units_take_verified_unique_reviewed_files_in_rank_order():
    def item(eid, rank, title, ok=True, review='pending'):
        return {'id': eid, 'title': title, 'shortlist': {'rank': rank, 'review': review}, 'verified': {'ok': ok}}
    lock = {'files': [item('c3', 3, 'File:2021年2月13日 洋教授眼中的中国年.webm'), item('c1', 1, 'File:洋教授眼中的中国年.webm', ok=False),
                      item('c2', 2, 'File:20210213 洋教授眼中的中国年.webm'), item('c4', 4, 'File:专访乙.webm', review='excluded'),
                      item('c5', 5, 'File:专访丙.webm', review='ok')]}
    report = select.units(lock)
    e6 = {f['id']: f['e6'] for f in lock['files']}
    assert e6['c1'] == {'skip': 'verify failed'} and e6['c2']['unit'] == 1 and e6['c3'] == {'skip': 'same recording as c2'}
    assert e6['c4']['skip'].startswith('excluded by review') and e6['c5'] == {'unit': 2, 'review': 'ok'}
    assert report['units'] == 2 and report['units_review_pending'] == 1


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg required')
def test_review_sheets_and_filled_reviews_flow_back_into_the_units(tmp_path):
    import csv
    cache = tmp_path / 'cache'
    cache.mkdir()
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=320x180:r=25:d=60', '-c:v', 'libx264',
                    '-pix_fmt', 'yuv420p', str(cache / 'a.mp4')], check=True)

    def item(eid, rank, title, ok=True):
        return {'id': eid, 'title': title, 'page': 'https://commons.wikimedia.org/wiki/' + title, 'segment': {'file': 'a.mp4'},
                'shortlist': {'rank': rank, 'review': 'pending'}, 'verified': {'ok': ok}}
    lock = {'files': [item('c1', 1, 'File:专访甲.webm'), item('c2', 2, 'File:专访乙.webm'), item('c3', 3, 'File:专访丙.webm', ok=False)]}
    report = select.review_sheet(lock, cache, tmp_path / 'review')
    assert report['sheets'] == 2 and (tmp_path / 'review' / 'c1.jpg').is_file() and not (tmp_path / 'review' / 'c3.jpg').exists()
    path = tmp_path / 'review' / 'review.csv'
    with path.open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    rows[0].update(review='excluded', review_note='知名运动员，未获授权')
    rows[1].update(review='ok', gender='女', topic='知识')
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=select.REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    select.apply_review(lock, path)
    select.units(lock)
    e6 = {f['id']: f['e6'] for f in lock['files']}
    assert e6['c1']['skip'].startswith('excluded by review') and e6['c2'] == {'unit': 1, 'review': 'ok'}
    assert lock['files'][1]['shortlist']['tags']['topic'] == '知识'
    rows[1].update(review='maybe')
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=select.REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    with pytest.raises(SystemExit, match='REVIEW_VALUE_INVALID'):
        select.apply_review(lock, path)

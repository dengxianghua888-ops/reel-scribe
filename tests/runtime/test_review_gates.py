"""R1.9 program gates: positive and negative samples for B0, compliance and typography.

B0's media checks run on real FFmpeg files (a clean render, a truncated sound track, a wrong
frame rate, HDR tags). Compliance uses the real first paid trial's handoff as its negative
sample. The last test runs review_check end to end on the R0.7 baseline Work.
"""

import copy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import review_gates as gates  # noqa: E402
import tool_groups  # noqa: E402

HANDOFF = ROOT / 'docs' / 'multi-style' / 'examples' / 'post-handoff.registration-desk.json'
SIGNOFF = ROOT / 'contracts' / 'schemas' / 'examples' / 'compliance-signoff.example.json'
media_ready = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)


def by_name(rows):
    return {row['name']: row for row in rows}


def cue(cid, start, end, text):
    return {'id': cid, 'timeline_start': start, 'timeline_end': end, 'text': text}


# ---------------------------------------------------------------- typography


def test_typography_flags_each_rule_and_passes_clean_captions():
    bad = [
        cue('a', 0, 2, '，后面的话'),
        cue('b', 2, 4, '先看（'),
        cue('c', 4, 6, '价格是,三百'),
        cue('d', 6, 8, '然后...就没了'),
        cue('e', 8, 10, '增长了 70.\n5% 左右'),
        cue('f', 10, 12, '型号是 iPh\none'),
        cue('g', 12, 14, '他说—好'),
    ]
    rows = by_name(gates.typography(bad))
    assert rows['line-start']['status'] == 'fail' and 'a' in rows['line-start']['detail']
    assert rows['line-end']['status'] == 'fail' and 'b' in rows['line-end']['detail']
    assert rows['half-width-punctuation']['status'] == 'fail' and 'c' in rows['half-width-punctuation']['detail']
    assert (
        rows['ellipsis-dash']['status'] == 'fail'
        and 'd' in rows['ellipsis-dash']['detail']
        and 'g' in rows['ellipsis-dash']['detail']
    )
    assert (
        rows['unit-break']['status'] == 'fail'
        and 'e' in rows['unit-break']['detail']
        and 'f' in rows['unit-break']['detail']
    )
    assert {rows[k]['status'] for k in ('punctuation-compression', 'font-fallback', 'in-word-break')} == {'not-run'}
    good = [
        cue('a', 0, 2, '最后一个重测名额'),
        cue('b', 2, 4, '请在三点前登记，过时不候。'),
        cue('c', 4, 6, '增长了 70.5%'),
        cue('d', 6, 8, '然后……就没了'),
        cue('e', 8, 10, '他说——好'),
        cue('f', 10, 12, '先看结果\n再说原因'),
    ]
    assert all(r['status'] in ('pass', 'not-run') for r in gates.typography(good))
    spaced = by_name(gates.typography([cue('a', 0, 2, '下午 3 点见')], latin_spacing='typesetter'))
    assert spaced['manual-latin-spacing']['status'] == 'fail'


# ---------------------------------------------------------------- B0 captions


def test_caption_delivery_rules():
    bad = [
        cue('fast', 0, 1, '这一句话一秒钟根本读不完的'),
        cue('three', 1.5, 4, '一\n二\n三'),
        cue('long', 4.5, 7, '这一行的字数已经明显超过了十六个字的上限'),
        cue('blink', 7.04, 7.5, '短'),
        cue('stay', 7.5, 15, '太久'),
    ]
    rows = by_name(gates.b0_captions(bad, {'margin_v': 4}, (320, 180), '25'))
    assert {
        k: rows['caption-' + k]['status']
        for k in ('reading-speed', 'lines', 'line-length', 'on-screen-time', 'gap', 'safe-area')
    } == dict.fromkeys(('reading-speed', 'lines', 'line-length', 'on-screen-time', 'gap', 'safe-area'), 'fail')
    assert 'blink' in rows['caption-on-screen-time']['detail'] and 'stay' in rows['caption-on-screen-time']['detail']
    assert 'long→blink 40 ms' in rows['caption-gap']['detail']  # one frame apart at 25 fps; two are required
    good = [cue('a', 0, 1.2, '最后一个名额'), cue('b', 1.4, 3, '请在三点前登记')]
    assert all(r['status'] == 'pass' for r in gates.b0_captions(good, {'margin_v': 12}, (320, 180), '25'))
    portrait = by_name(
        gates.b0_captions([cue('a', 0, 2, '竖屏一行最多十二个字这里十三')], {'margin_v': 100}, (1080, 1920), '30')
    )
    assert portrait['caption-line-length']['status'] == 'fail' and portrait['caption-safe-area']['status'] == 'fail'
    # a cue's own margin and its explicit line breaks are what is rendered, so they are what is checked
    override = by_name(
        gates.b0_captions([{**cue('a', 0, 2, '一\n二\n三'), 'margin_v': 0}], {'margin_v': 12}, (320, 180), '25')
    )
    assert (
        override['caption-safe-area']['status'] == 'fail'
        and 'a margin_v 0 px' in override['caption-safe-area']['detail']
    )
    assert override['caption-lines']['status'] == 'fail'
    children = by_name(
        gates.b0_captions([cue('a', 0, 1, '八个字的一句话呀')], None, (320, 180), '25', audience='children')
    )
    assert children['caption-reading-speed']['status'] == 'fail'


# ---------------------------------------------------------------- compliance


def test_compliance_on_the_real_trial_handoff_blocks_release():
    handoff = json.loads(HANDOFF.read_text(encoding='utf-8'))
    rows = by_name(gates.compliance(handoff, [cue('a', 0, 2, '最后一个名额')]))
    assert rows['license-or-filing-no']['status'] == 'fail' and 'watch-16x9' in rows['license-or-filing-no']['detail']
    assert (
        rows['aigc-explicit-label']['status'] == 'fail' and 'not-for-release' in rows['aigc-explicit-label']['detail']
    )
    assert rows['aigc-implicit-label']['status'] == 'fail'
    assert rows['drama-notice']['status'] == 'pass'
    assert rows['signoff']['status'] == 'fail' and rows['aigc-label-visible']['status'] == 'not-run'
    assert rows['ad-words']['status'] == 'pass', '“最后”must not trip the advertising screen'
    assert gates.gate('compliance', list(rows.values()), 'release')['status'] == 'FAILED'
    assert gates.gate('compliance', list(rows.values()), 'preview')['status'] == 'ADVISORY'


def ready_handoff():
    handoff = json.loads(HANDOFF.read_text(encoding='utf-8'))
    for item in handoff['deliverables']:
        item['license_or_filing_no'] = '（示例）备案号 0000'
    handoff['aigc']['explicit_label']['status'] = 'applied'
    handoff['aigc']['implicit_label']['fields'] = {'Label': 'AIGC', 'ContentProducer': '（示例）'}
    return handoff


def test_compliance_passes_a_ready_release_and_only_ad_words_can_be_waived(tmp_path):
    signoff = gates.load_signoff(SIGNOFF)
    handoff = ready_handoff()
    signoff = {**signoff, 'project': handoff['project'], 'episode': handoff['episode']}
    rows = gates.compliance(handoff, [cue('a', 0, 2, '你是我唯一的徒弟')], signoff)
    assert all(r['status'] in ('pass', 'not-run') for r in rows), rows
    assert '豁免' in by_name(rows)['ad-words']['detail']
    unwaived = gates.compliance(handoff, [cue('a', 0, 2, '全网第一的剑法')], {**signoff, 'waivers': []})
    assert by_name(unwaived)['ad-words']['status'] == 'fail'
    elsewhere = gates.compliance(handoff, [], {**signoff, 'project': '另一部剧'})
    assert by_name(elsewhere)['signoff']['status'] == 'fail'
    # a sign-off without a project is not a wildcard, and its waivers do not apply anywhere it does not match
    projectless = {k: v for k, v in signoff.items() if k not in ('project', 'episode')}
    for other in (projectless, {**signoff, 'project': '另一部剧'}):
        rows = by_name(gates.compliance(handoff, [cue('a', 0, 2, '你是我唯一的徒弟')], other))
        assert (rows['signoff']['status'], rows['ad-words']['status']) == ('fail', 'fail'), rows
    for broken, code in (
        ({'schema': 'compliance-signoff/1', 'project': 'x', 'confirmed_at': '2026-12-01'}, 'CONFIRMED_BY'),
        (projectless, 'PROJECT_REQUIRED'),
        ({k: v for k, v in signoff.items() if k != 'confirmed_at'}, 'CONFIRMED_AT_REQUIRED'),
        ({**signoff, 'episode': ''}, 'EPISODE_INVALID'),
        ({**signoff, 'approved': True}, 'FIELD_UNKNOWN'),
        ({**signoff, 'waivers': [{'check': 'license-or-filing-no', 'reason': '以后补'}]}, 'WAIVER_NOT_ALLOWED'),
    ):
        path = tmp_path / ('signoff-' + code + '.json')
        path.write_text(json.dumps(broken, ensure_ascii=False), encoding='utf-8')
        with pytest.raises(ValueError, match=code):
            gates.load_signoff(path)


def test_severity_follows_the_purpose():
    rows = [gates.check('decode', True, None, 'technical'), gates.check('caption-gap', False, 'x')]
    assert gates.gate('B0', rows, 'preview')['status'] == 'ADVISORY'
    assert gates.gate('B0', rows, 'release')['status'] == 'FAILED'
    rows.append(gates.check('audio-covers-picture', False, 'short', 'technical'))
    assert gates.gate('B0', rows, 'preview')['status'] == 'FAILED'


# ---------------------------------------------------------------- B0 media


def _encode(path, *, seconds=2, audio_seconds=None, rate=25, extra=()):
    ffmpeg = shutil.which('ffmpeg')
    audio = audio_seconds or seconds
    subprocess.run(
        [
            ffmpeg,
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            f'color=c=0x446688:s=320x180:r={rate}:d={seconds}',
            '-f',
            'lavfi',
            '-i',
            f'sine=frequency=440:sample_rate=48000:duration={audio}',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            *extra,
            '-c:a',
            'aac',
            str(path),
        ],
        check=True,
    )
    return path


@media_ready
def test_b0_media_samples(tmp_path):
    tools = runtime.Tools()
    expected = {'duration': 2.0, 'width': 320, 'height': 180, 'fps': '25'}
    clean = by_name(gates.b0_media(tools, _encode(tmp_path / 'clean.mp4'), expected, 'preview'))
    assert all(
        clean[k]['status'] == 'pass'
        for k in ('duration', 'size', 'audio-present', 'audio-covers-picture', 'frame-rate', 'sdr-bt709', 'decode')
    )
    assert clean['loudness']['measured']['lufs'] is not None and clean['true-peak']['measured']['dbtp'] is not None
    short = by_name(gates.b0_media(tools, _encode(tmp_path / 'short.mp4', audio_seconds=1.8), expected, 'preview'))
    assert (
        short['audio-covers-picture']['status'] == 'fail'
        and 'ms before the picture' in short['audio-covers-picture']['detail']
    )
    wrong_rate = by_name(gates.b0_media(tools, _encode(tmp_path / 'thirty.mp4', rate=30), expected, 'preview'))
    assert wrong_rate['frame-rate']['status'] == 'fail'
    # Tag the frames themselves: newer FFmpeg carries colour properties through the filter graph and
    # ignores encoder-only tags (seen on 8.0.1 in CI; 6.1.1 honoured them).
    tags = (
        '-vf',
        'setparams=color_trc=smpte2084:color_primaries=bt2020:colorspace=bt2020nc',
        '-color_trc',
        'smpte2084',
        '-color_primaries',
        'bt2020',
    )
    hdr_file = _encode(tmp_path / 'hdr.mp4', extra=tags)
    assert tools.probe(str(hdr_file))['streams'][0].get('color_transfer') == 'smpte2084', (
        'sample must carry the HDR tag'
    )
    hdr = by_name(gates.b0_media(tools, hdr_file, expected, 'preview'))
    assert hdr['sdr-bt709']['status'] == 'fail'


# ---------------------------------------------------------------- end to end


@media_ready
def test_review_check_on_the_baseline_work(tmp_path):
    spec = importlib.util.spec_from_file_location(
        'gates_setup_state', ROOT / 'evals' / 'tasks' / 'revision-baseline' / 'setup_state.py'
    )
    setup_state = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup_state)
    try:
        setup_state.find_font()
    except SystemExit:
        pytest.skip('fonts-noto-cjk required')
    (tmp_path / 'ws').mkdir()
    (tmp_path / 'run').mkdir()
    setup_state.build(tmp_path / 'ws', tmp_path / 'run')
    handoff = ready_handoff()
    (tmp_path / 'ws' / 'handoff.json').write_text(json.dumps(handoff, ensure_ascii=False), encoding='utf-8')
    signoff = {
        **json.loads(SIGNOFF.read_text(encoding='utf-8')),
        'project': handoff['project'],
        'episode': handoff['episode'],
    }
    (tmp_path / 'ws' / 'signoff.json').write_text(json.dumps(signoff, ensure_ascii=False), encoding='utf-8')
    session = tool_groups.Session(workspace=tmp_path / 'ws')
    call = lambda name, **a: tool_groups.call(session, 'drilldown', name, a)  # noqa: E731
    call('render_preview')
    preview = call('review_check')
    assert preview['status'] == 'PASSED' and not preview['failures'], preview['failures']
    assert any(a.startswith('B0/loudness') for a in preview['advisories'])
    assert [g['gate'] for g in preview['gates']] == ['B0', 'typography']
    bare = call('review_check', purpose='release')
    assert (
        bare['status'] == 'FAILED'
        and 'compliance/handoff: 发布需要交接文件（drama-post-handoff/1）里的生成内容声明与交付清单' in bare['failures']
    )
    ready = call('review_check', purpose='release', handoff='handoff.json', signoff='signoff.json')
    blocking = {line.split(':')[0] for line in ready['failures']}
    assert blocking <= {'B0/loudness', 'B0/true-peak'}, ready[
        'failures'
    ]  # a sine test tone is not mastered to -14 LUFS
    unsigned = call('review_check', purpose='release', handoff='handoff.json')
    assert 'compliance/signoff' in {line.split(':')[0] for line in unsigned['failures']}
    trial = copy.deepcopy(json.loads(HANDOFF.read_text(encoding='utf-8')))
    (tmp_path / 'ws' / 'trial.json').write_text(json.dumps(trial, ensure_ascii=False), encoding='utf-8')
    blocked = call('review_check', purpose='release', handoff='trial.json', signoff='signoff.json')
    names = {line.split(':')[0] for line in blocked['failures']}
    assert {
        'compliance/license-or-filing-no',
        'compliance/aigc-explicit-label',
        'compliance/aigc-implicit-label',
    } <= names

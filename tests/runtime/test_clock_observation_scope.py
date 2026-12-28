"""Reuse of decoded-clock observations across the validations of an edit and the edits of a session.

Fake tools supply ffprobe-shaped metadata; no media is decoded here. The edit-level counts on real media are in
test_write_channel.py and test_tool_groups.py.
"""

import hashlib
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import contract_core  # noqa: E402
import media_tools  # noqa: E402
from process_core import CLOCK_OBSERVATIONS  # noqa: E402
import timeline_render  # noqa: E402


class ClockTools:
    """Reports the bytes it finds as the clock, so a stale answer is visible in the result."""

    def __init__(self, during=None):
        self.calls = []
        self.during = during

    def probe(self, path):
        return {'duration': 10.0, 'format': {}, 'streams': [{'index': 0, 'codec_type': 'video'}]}

    def selected_video_clock(self, path, media, start, end):
        self.calls.append((start, end))
        if self.during is not None:
            self.during()
        return {
            'stream_index': 0,
            'stream_selector': 'v:0',
            'time_base': '1/25',
            'observation_window': [str(start), str(end)],
            'observed_intervals': [['0', '10']],
            'playback_intervals': [['0', '10']],
            'max_observed_frame_duration': '1/25',
            'seen': Path(path).read_text(encoding='utf-8'),
        }


@pytest.fixture
def media(tmp_path):
    path = tmp_path / 'source.mp4'
    path.write_text('first', encoding='utf-8')
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def observe(tools, path, identity, start=0, end=2):
    return media_tools.windowed_mix_clock(
        tools, str(path), tools.probe(path), end, kind='video', start=start, identity=identity
    )


def plan(path):
    return {
        'schema': 'execution-plan/1',
        'fps': 25,
        'width': 64,
        'height': 64,
        'fit': 'contain',
        'sources': {'a': {'path': str(path), 'sha256': digest(path)}},
        'clips': [{'id': 'c1', 'source_id': 'a', 'start': 0, 'end': 2, 'gain_db': 0}],
    }


def test_a_scope_shares_observations_and_ends_with_the_block(media):
    tools = ClockTools()
    with media_tools.clock_observation_scope():
        assert timeline_render.normalize_plan(plan(media), tools) == timeline_render.normalize_plan(plan(media), tools)
        with media_tools.clock_observation_scope():  # a nested scope joins the one that is open
            timeline_render.normalize_plan(plan(media), tools)
    assert len(tools.calls) == 1
    assert CLOCK_OBSERVATIONS.get() is None
    with media_tools.clock_observation_scope():  # nothing is left behind
        timeline_render.normalize_plan(plan(media), tools)
    assert len(tools.calls) == 2


def test_a_scope_closes_when_the_edit_fails(media):
    with pytest.raises(contract_core.ContractError, match='FAILED_INSIDE'):
        with media_tools.clock_observation_scope({}):
            raise contract_core.ContractError('FAILED_INSIDE')
    assert CLOCK_OBSERVATIONS.get() is None


def test_kept_observations_serve_the_next_scope(media):
    tools, kept = ClockTools(), {}
    for _ in range(3):
        with media_tools.clock_observation_scope(kept):
            timeline_render.normalize_plan(plan(media), tools)
    assert len(tools.calls) == 1 and len(kept) == 1
    with media_tools.clock_observation_scope(kept):  # another tools object is another ffprobe
        timeline_render.normalize_plan(plan(media), ClockTools())
    assert len(tools.calls) == 1


def test_changed_bytes_are_refused_before_a_kept_observation_is_used(media):
    tools, kept, stale = ClockTools(), {}, plan(media)
    with media_tools.clock_observation_scope(kept):
        timeline_render.normalize_plan(stale, tools)
    media.write_text('other', encoding='utf-8')
    with media_tools.clock_observation_scope(kept):
        with pytest.raises(contract_core.ContractError, match='SOURCE_HASH_MISMATCH'):
            timeline_render.normalize_plan(stale, tools)
        fresh = timeline_render.normalize_plan(plan(media), tools)
    assert fresh['clips'][0]['selected_video_clock']['seen'] == 'other'


def test_an_observation_of_a_file_that_moved_is_not_kept(media, tmp_path):
    # The bytes were verified, then the file was swapped while ffprobe read it, then the first file came back:
    # its SHA-256 is right again, and the clock of the other file must not answer for it.
    identity, aside = digest(media), tmp_path / 'aside.mp4'

    def swap():
        os.rename(media, aside)
        media.write_text('other', encoding='utf-8')

    kept, tools = {}, ClockTools(during=swap)
    with media_tools.clock_observation_scope(kept):
        assert observe(tools, media, identity)['seen'] == 'other'
    assert kept == {}
    os.replace(aside, media)
    tools.during = None
    with media_tools.clock_observation_scope(kept):
        assert observe(tools, media, identity)['seen'] == 'first'


def test_a_file_swapped_before_the_observation_does_not_answer_for_the_first_one(media, tmp_path):
    identity, aside, tools, kept = digest(media), tmp_path / 'aside.mp4', ClockTools(), {}
    os.rename(media, aside)
    media.write_text('other', encoding='utf-8')
    with media_tools.clock_observation_scope(kept):
        assert observe(tools, media, identity)['seen'] == 'other'
    os.replace(aside, media)
    with media_tools.clock_observation_scope(kept):
        assert observe(tools, media, identity)['seen'] == 'first'
        assert observe(tools, media, identity)['seen'] == 'first'
    assert len(tools.calls) == 2


def test_kept_observations_are_bounded_and_drop_the_oldest(media, monkeypatch):
    monkeypatch.setattr(media_tools, 'CLOCK_OBSERVATION_LIMIT', 3)
    tools, kept, identity = ClockTools(), {}, digest(media)
    with media_tools.clock_observation_scope(kept):
        for end in range(1, 6):
            observe(tools, media, identity, end=end)
        assert len(kept) == 5  # nothing is dropped while an edit still needs it
    assert len(kept) == 3
    with media_tools.clock_observation_scope(kept):
        observe(tools, media, identity, end=5)
        assert len(tools.calls) == 5
        observe(tools, media, identity, end=1)
        assert len(tools.calls) == 6

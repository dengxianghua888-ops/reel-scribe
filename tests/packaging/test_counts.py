"""R0.19: tagged numbers in the docs equal the counts computed from the registry and the material files."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import check_counts  # noqa: E402


def test_tagged_numbers_match_their_sources():
    problems, used = check_counts.check()
    assert problems == []
    assert used >= 6, 'the material and unit counts in evals/materials/README.md are tagged'


def test_drift_and_unknown_tags_are_reported():
    values = check_counts.counts()
    text = (f'候选 {values["materials.candidates"] + 1:,}<!--#materials.candidates--> 条\n'
            f'保留 **{values["materials.e6-units"]}<!--#materials.e6-units--> 个单元**\n'
            '共 3<!--#materials.no-such-count--> 条')
    problems, used = check_counts.check(texts={'x.md': text})
    assert used == 3
    assert problems == [f'x.md:1: says {values["materials.candidates"] + 1} for materials.candidates, '
                        f'the source gives {values["materials.candidates"]}',
                        'x.md:3: unknown count tag materials.no-such-count']


def test_registry_counts_agree_with_the_plugin_surface_check():
    import check_plugin_surface
    surface = check_plugin_surface.counts(ROOT)
    values = check_counts.counts()
    assert {k: values['registry.' + k] for k in ('complex', 'atomic', 'synthetic-tested', 'experimental')} == \
        {k: surface[k] for k in ('complex', 'atomic', 'synthetic-tested', 'experimental')}

"""color-grade-compile, shared color numerics and color-lut-apply strength.

Reference values come from independent formulas in this file, the published
CIEDE2000 test pairs (Sharma, Wu and Dalal 2005) and, when installed, an
OpenColorIO evaluation of the exported files. Synthetic media only; nothing
here judges whether a grade looks good.
"""

import hashlib
import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
np = pytest.importorskip('numpy')
import color_media as cm
import color_grade_ops as cg
import color_numerics as cn
import editing_runtime as rt
from kernel_seams import patch_kernel  # noqa: E402
from editing_runtime import ContractError


def ref(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def grade(ops, strength=None, gid='fixture', interpretation='bt709-sdr-display'):
    value = {'schema': 'color-grade/1', 'id': gid, 'interpretation': interpretation, 'ops': ops}
    if strength is not None:
        value['strength'] = strength
    return value


def compile_run(tmp_path, spec, size=33, exports=('cube',), name='run'):
    return rt.run(
        {'operation': 'color-grade-compile', 'grade': spec, 'lut_size': size, 'exports': list(exports)},
        tmp_path / name,
        rt.Tools(),
    )


CDL = {
    'type': 'cdl',
    'slope': [1.1, 1.0, 0.9],
    'offset': [0.02, 0.0, -0.01],
    'power': [0.95, 1.0, 1.05],
    'saturation': 0.85,
}


# --- numerics ---------------------------------------------------------------


@pytest.mark.parametrize(
    'lab1,lab2,expected',
    [  # Sharma, Wu and Dalal (2005) test data.
        ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
        ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
        ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
        ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
        ((50.0, 2.5, 0.0), (73.0, 25.0, -18.0), 27.1492),
        ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
        ((63.0109, -31.0961, -5.8663), (62.8187, -29.7946, -4.0864), 1.2630),
        ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
    ],
)
def test_ciede2000_matches_published_pairs(lab1, lab2, expected):
    assert float(cn.ciede2000(np.array(lab1), np.array(lab2))[0]) == pytest.approx(expected, abs=1e-4)
    assert float(cn.ciede2000(np.array(lab2), np.array(lab1))[0]) == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize('method', ['tetrahedral', 'trilinear'])
def test_interpolation_is_exact_for_affine_tables_and_at_nodes(method):
    size = 5
    identity = cn.identity_table(size)
    affine = identity @ np.array([[0.5, 0.1, 0.0], [0.2, 0.6, 0.1], [0.0, 0.1, 0.7]]) + 0.05
    points = np.random.default_rng(3).random((500, 3))
    expected = points @ np.array([[0.5, 0.1, 0.0], [0.2, 0.6, 0.1], [0.0, 0.1, 0.7]]) + 0.05
    assert np.allclose(cn.interpolate(affine, points, method), expected, atol=1e-12)
    nodes = identity.reshape(-1, 3)
    curved = identity**2.2
    assert np.allclose(cn.interpolate(curved, nodes, method), curved.reshape(-1, 3), atol=1e-12)


def test_cube_text_round_trips_through_the_shared_parser_in_red_fastest_order():
    table = cn.identity_table(3) ** np.array([1.0, 2.0, 0.5])
    info, rows = cn.parse_cube_text(cn.cube_text(table, 'round trip'))
    assert info['size'] == 3 and rows[1] == pytest.approx([0.5, 0.0, 0.0], abs=1e-6)
    assert np.allclose(cn.table_from_rows(rows, 3), table, atol=1e-6)


# --- grade arithmetic --------------------------------------------------------


def _to_linear(c, transfer):
    c = max(c, 0.0)
    if transfer == 'bt1886':
        return c**2.4
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4  # IEC 61966-2-1


def _to_code(v, transfer):
    v = max(v, 0.0)
    if transfer == 'bt1886':
        return v ** (1 / 2.4)
    return 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055


def _shoulder(v, knee, white):
    if v <= knee:
        return v
    if v >= white:
        return 1.0
    m = (white - knee) / (1 - knee)
    return knee + (1 - knee) * (1 - (1 - (v - knee) / (white - knee)) ** m)


def reference_chain(rgb, ops, strength=1.0, transfer='bt1886'):
    """Independent per-pixel implementation of the documented chain."""
    x = [min(max(c, 0.0), 1.0) for c in rgb]
    out = list(x)
    for op in ops:
        if op['type'] in ('exposure', 'white_balance'):
            gains = [2 ** op['stops']] * 3 if op['type'] == 'exposure' else list(op['gains'])
            if op['type'] == 'white_balance' and op['preserve_luminance']:
                scale = 0.2126 * gains[0] + 0.7152 * gains[1] + 0.0722 * gains[2]
                gains = [g / scale for g in gains]
            out = [
                _to_code(_to_linear(c, transfer) * g, transfer) for c, g in zip(out, gains, strict=True)
            ]  # no clamp at 1
        elif op['type'] == 'highlight_rolloff':
            white = _to_code(2 ** op['headroom_stops'], transfer)
            if op['mode'] == 'per-channel':
                out = [_shoulder(c, op['knee'], white) for c in out]
            else:
                peak = max(out)
                scale = _shoulder(peak, op['knee'], white) / peak if peak > op['knee'] else 1.0
                out = [c * scale for c in out]
        elif op['type'] == 'cdl':
            sop = [
                min(max(c * s + o, 0.0), 1.0) ** p
                for c, s, o, p in zip(out, op['slope'], op['offset'], op['power'], strict=True)
            ]
            luma = 0.2126 * sop[0] + 0.7152 * sop[1] + 0.0722 * sop[2]
            out = [min(max(luma + op['saturation'] * (c - luma), 0.0), 1.0) for c in sop]
    return [min(max(a + strength * (b - a), 0.0), 1.0) for a, b in zip(x, out, strict=True)]


ROLLOFF = {'type': 'highlight_rolloff', 'knee': 0.8, 'headroom_stops': 1.0, 'mode': 'max-rgb'}


@pytest.mark.parametrize(
    'ops,strength',
    [
        ([{'type': 'exposure', 'stops': 1}], 1.0),
        ([{'type': 'exposure', 'stops': -1.5}], 1.0),
        ([{'type': 'white_balance', 'gains': [1.2, 1.0, 0.8], 'preserve_luminance': True}], 1.0),
        ([{'type': 'white_balance', 'gains': [1.2, 1.0, 0.8], 'preserve_luminance': False}], 1.0),
        ([CDL], 1.0),
        ([{'type': 'exposure', 'stops': 0.5}, CDL], 0.4),
        ([{'type': 'exposure', 'stops': 2}, {**CDL, 'slope': [0.4, 0.45, 0.5]}], 1.0),  # values above 1 reach the CDL
        ([{'type': 'exposure', 'stops': 1}, ROLLOFF], 1.0),
        (
            [{'type': 'exposure', 'stops': 0.7}, {**ROLLOFF, 'mode': 'per-channel', 'knee': 0.6, 'headroom_stops': 3}],
            0.7,
        ),
    ],
)
@pytest.mark.parametrize('interpretation,transfer', [('bt709-sdr-display', 'bt1886'), ('srgb-sdr-display', 'srgb')])
def test_compiled_chain_matches_independent_reference(tmp_path, ops, strength, interpretation, transfer):
    spec, luts = cg.normalize(grade(ops, strength, interpretation=interpretation))
    points = np.random.default_rng(11).random((300, 3))
    got = cg.evaluate(spec, luts, points)
    expected = np.array([reference_chain(p, ops, strength, transfer) for p in points])
    assert np.allclose(got, expected, atol=1e-12)


def test_highlight_rolloff_keeps_detail_that_exposure_alone_clips():
    clip_only = cg.normalize(grade([{'type': 'exposure', 'stops': 1}]))
    rolled = cg.normalize(grade([{'type': 'exposure', 'stops': 1}, ROLLOFF]))
    bright = np.linspace(0.75, 1.0, 26)[:, None].repeat(3, axis=1)
    hard = cg.evaluate(*clip_only, bright)[:, 0]
    soft = cg.evaluate(*rolled, bright)[:, 0]
    assert (hard == 1.0).sum() > 15  # most of this ramp clips without the shoulder
    assert (np.diff(soft) > 0).all() and soft.max() <= 1.0  # strictly increasing: tonal separation kept
    mid = np.array([[0.3, 0.3, 0.3]])  # below the knee after +1 stop: untouched
    assert np.allclose(cg.evaluate(*rolled, mid), cg.evaluate(*clip_only, mid))
    color = [0.9, 0.6, 0.3]  # max-rgb keeps the channel ratios it receives, so hue and saturation hold
    before = np.array([_to_code(_to_linear(c, 'bt1886') * 2, 'bt1886') for c in color])  # +1 stop, unclamped
    out = cg.evaluate(*rolled, np.array([color]))[0]
    assert before.max() > 1.0 and out.max() < 1.0
    assert np.allclose(out / out.max(), before / before.max(), atol=1e-12)
    knee, white = 0.8, cg.rolloff_white(ROLLOFF, 'bt1886')
    assert white == pytest.approx(2 ** (1 / 2.4))
    assert cg.shoulder(np.array([white]), knee, white)[0] == pytest.approx(1.0)
    eps = 1e-6  # C1 at the knee: slope 1 on both sides
    left = (cg.shoulder(np.array([knee]), knee, white) - cg.shoulder(np.array([knee - eps]), knee, white)) / eps
    right = (cg.shoulder(np.array([knee + eps]), knee, white) - cg.shoulder(np.array([knee]), knee, white)) / eps
    assert left[0] == pytest.approx(1.0, abs=1e-4) and right[0] == pytest.approx(1.0, abs=1e-4)


def test_white_balance_with_luminance_preservation_keeps_gray_luminance():
    spec, luts = cg.normalize(grade([{'type': 'white_balance', 'gains': [1.3, 1.0, 0.7], 'preserve_luminance': True}]))
    gray = np.array([[0.5, 0.5, 0.5]])
    out = cg.evaluate(spec, luts, gray)
    linear_in, linear_out = gray**2.4, out**2.4
    weights = np.array(cn.LUMA_709)
    assert (linear_out @ weights)[0] == pytest.approx((linear_in @ weights)[0], abs=1e-9)
    assert out[0, 0] > out[0, 1] > out[0, 2]  # Warmer, with the declared gains.


def test_identity_and_zero_strength_compile_to_identity(tmp_path):
    for name, spec in [
        ('exposure-zero', grade([{'type': 'exposure', 'stops': 0}])),
        ('strength-zero', grade([CDL], strength=0)),
    ]:
        receipt = compile_run(tmp_path, spec, size=17, name=name)
        assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
        assert receipt['result']['compiled_is_identity'] is True
        assert receipt['result']['accuracy']['delta_e2000']['max'] < 1e-6


def test_accuracy_self_report_meets_plan_thresholds(tmp_path):
    spec = grade(
        [
            {'type': 'exposure', 'stops': 0.5},
            {'type': 'white_balance', 'gains': [1.1, 1.0, 0.85], 'preserve_luminance': True},
            CDL,
        ]
    )
    receipt = compile_run(tmp_path, spec, size=65)
    accuracy = receipt['result']['accuracy']
    assert accuracy['points'] == 4096 and 'off the LUT grid' in accuracy['point_set']
    assert accuracy['delta_e2000']['median'] < 0.5 and accuracy['delta_e2000']['max'] < 2.0
    assert receipt['result']['applied_to_media'] is False and receipt['result']['look_selection'] == 'NOT_PROVIDED'


def test_embedded_lut_uses_verified_bytes_and_mix(tmp_path, monkeypatch):
    invert = 1.0 - cn.identity_table(5)
    cube = tmp_path / 'invert.cube'
    cube.write_text(cn.cube_text(invert, 'invert'), encoding='utf-8')
    spec, luts = cg.normalize(grade([{'type': 'lut', 'source': ref(cube), 'interpolation': 'trilinear', 'mix': 0.5}]))
    assert np.allclose(cg.evaluate(spec, luts, np.random.default_rng(1).random((50, 3))), 0.5, atol=1e-12)
    original_source = rt.source

    def swap_after_hash(value, *args, **kwargs):
        result = original_source(value, *args, **kwargs)
        cube.write_text(cn.cube_text(cn.identity_table(5), 'swapped'), encoding='utf-8')
        return result

    reference = ref(cube)
    patch_kernel(monkeypatch, 'source', swap_after_hash)
    with pytest.raises(ContractError, match='SOURCE_HASH_MISMATCH'):
        cg.normalize(grade([{'type': 'lut', 'source': reference, 'interpolation': 'tetrahedral'}]))


@pytest.mark.parametrize(
    'ops,strength,error',
    [
        ([{'type': 'exposure', 'stops': 5}], None, 'COLOR_GRADE_VALUE_OUT_OF_RANGE: stops'),
        ([{'type': 'white_balance', 'gains': [1, 1], 'preserve_luminance': True}], None, 'COLOR_GRADE_TRIPLE_REQUIRED'),
        (
            [{'type': 'cdl', 'slope': [1, 1, 1], 'offset': [0, 0, 0], 'power': [0, 1, 1], 'saturation': 1}],
            None,
            'power',
        ),
        ([{'type': 'vignette'}], None, 'COLOR_GRADE_OP_UNSUPPORTED'),
        ([{'type': 'curves'}], None, 'COLOR_GRADE_CURVE_REQUIRED'),
        (
            [{'type': 'curves', 'master': [[0, 0], [0.5, 0.6], [0.4, 0.7], [1, 1]]}],
            None,
            'COLOR_GRADE_CURVE_X_NOT_INCREASING',
        ),
        ([{'type': 'curves', 'red': [[0.1, 0], [1, 1]]}], None, 'COLOR_GRADE_CURVE_DOMAIN_INCOMPLETE: red'),
        ([{'type': 'curves', 'blue': [[0, 0], [1, 1.2]]}], None, 'COLOR_GRADE_VALUE_OUT_OF_RANGE: blue'),
        ([{'type': 'hsl', 'bands': {'teal': {'hue': 5}}}], None, 'COLOR_GRADE_HSL_BANDS_INVALID'),
        ([{'type': 'hsl', 'bands': {'green': {}}}], None, 'COLOR_GRADE_HSL_BAND_EMPTY: green'),
        ([{'type': 'hsl', 'bands': {'blue': {'hue': 45}}}], None, 'COLOR_GRADE_VALUE_OUT_OF_RANGE: blue.hue'),
        (
            [{'type': 'hsl', 'bands': {'orange': {'saturation': 2.5}}}],
            None,
            'COLOR_GRADE_VALUE_OUT_OF_RANGE: orange.saturation',
        ),
        ([{**ROLLOFF, 'knee': 0.4}], None, 'COLOR_GRADE_VALUE_OUT_OF_RANGE: knee'),
        ([{**ROLLOFF, 'headroom_stops': 0}], None, 'COLOR_GRADE_VALUE_OUT_OF_RANGE: headroom_stops'),
        ([{**ROLLOFF, 'mode': 'luminance'}], None, 'COLOR_GRADE_ROLLOFF_MODE_UNSUPPORTED'),
        ([{'type': 'highlight_rolloff', 'knee': 0.8, 'headroom_stops': 1}], None, 'MISSING_FIELDS'),
        ([{'type': 'exposure', 'stops': 1, 'extra': 1}], None, 'UNKNOWN_FIELDS'),
        ([{'type': 'exposure', 'stops': 1}], 1.5, 'COLOR_GRADE_STRENGTH_OUT_OF_RANGE'),
        ([], None, 'COLOR_GRADE_OPS_INVALID'),
        ([{'type': 'exposure', 'stops': 1}], None, 'COLOR_GRADE_ID_INVALID'),  # id 'look#1' below
    ],
)
def test_grade_validation(tmp_path, ops, strength, error):
    gid = 'look#1' if error == 'COLOR_GRADE_ID_INVALID' else 'fixture'
    receipt = compile_run(tmp_path, grade(ops, strength, gid=gid))
    assert receipt['status'] == 'FAILED' and error in receipt['error']
    assert not (tmp_path / 'run' / 'grade.cube').exists()


def test_cube_titles_round_trip_through_the_parser_used_by_lut_apply():
    with pytest.raises(ContractError, match='LUT_TITLE_INVALID'):
        cn.cube_text(cn.identity_table(2), 'look#1')  # '#' starts a comment when the cube is read back
    info, rows = cn.parse_cube_text(cn.cube_text(cn.identity_table(2), 'warm look v2 (s=0.6)'))
    assert info['size'] == 2 and len(rows) == 8


def test_cdl_export_only_when_exactly_representable(tmp_path):
    receipt = compile_run(tmp_path, grade([{'type': 'exposure', 'stops': 1}, CDL]), exports=['cube', 'cc'])
    assert receipt['status'] == 'FAILED' and 'COLOR_GRADE_CDL_NOT_REPRESENTABLE' in receipt['error']
    assert not (tmp_path / 'run' / 'grade.cube').exists()
    ok = compile_run(tmp_path, grade([CDL]), exports=['cube', 'cc'], name='cdl')
    assert ok['status'] == 'SUCCEEDED' and 'without clamping' in ok['result']['files']['cc']['semantics']
    text = (tmp_path / 'cdl' / 'grade.cc').read_text(encoding='utf-8')
    assert '<Slope>1.1 1 0.9</Slope>' in text and '<Saturation>0.85</Saturation>' in text


# --- curves and hsl -----------------------------------------------------------


def test_pchip_matches_scipy_and_never_overshoots():
    rng = np.random.default_rng(3)
    values = np.linspace(0, 1, 1001)
    for _ in range(100):
        x = np.unique(np.concatenate([[0.0, 1.0], rng.random(rng.integers(0, 7))]))
        y = rng.random(len(x))
        curve = cn.pchip(x, y, values)
        assert np.allclose(cn.pchip(x, y, x), y, atol=1e-12)  # passes through every control point
        k = np.clip(np.searchsorted(x, values, side='right') - 1, 0, len(x) - 2)
        low, high = np.minimum(y[k], y[k + 1]), np.maximum(y[k], y[k + 1])
        assert ((curve >= low - 1e-12) & (curve <= high + 1e-12)).all()  # no overshoot between nodes
        rising = np.sort(y)
        assert (np.diff(cn.pchip(x, rising, values)) >= -1e-12).all()  # monotone data stays monotone
    scipy = pytest.importorskip('scipy.interpolate')
    for _ in range(50):
        x = np.unique(np.concatenate([[0.0, 1.0], rng.random(rng.integers(0, 7))]))
        y = rng.random(len(x))
        assert np.abs(cn.pchip(x, y, values) - scipy.PchipInterpolator(x, y)(values)).max() < 1e-12


def test_curves_apply_master_before_channels_and_identity_is_exact(tmp_path):
    lift = [[0, 0.1], [1, 1]]
    crush_red = [[0, 0], [0.5, 0.25], [1, 1]]
    spec, luts = cg.normalize(grade([{'type': 'curves', 'master': lift, 'red': crush_red}]))
    rgb = np.array([[0.0, 0.0, 0.0], [0.4, 0.4, 0.4], [1.0, 1.0, 1.0]])
    out = cg.evaluate(spec, luts, rgb)
    master = cn.pchip([0, 1], [0.1, 1], rgb[:, 0])
    assert np.allclose(out[:, 1], master) and np.allclose(out[:, 2], master)
    assert np.allclose(out[:, 0], cn.pchip([0, 0.5, 1], [0, 0.25, 1], master))
    identity = compile_run(
        tmp_path, grade([{'type': 'curves', 'master': [[0, 0], [1, 1]], 'green': [[0, 0], [0.5, 0.5], [1, 1]]}])
    )
    assert identity['status'] == 'SUCCEEDED' and identity['result']['compiled_is_identity'] is True


def test_hsl_bands_partition_hue_and_protect_neutrals():
    hues = np.linspace(0, 359.999, 3601)
    weights = cg.hsl_weights(hues)
    assert np.allclose(weights.sum(axis=1), 1.0) and (weights >= 0).all()
    for column, (name, center) in enumerate(cg.HSL_BANDS):
        assert cg.hsl_weights(np.array([center]))[0, column] == pytest.approx(1.0)
    everything = {name: {'hue': 25, 'saturation': 1.8, 'lightness': 20} for name, _ in cg.HSL_BANDS}
    spec, luts = cg.normalize(grade([{'type': 'hsl', 'bands': everything}]))
    grays = np.linspace(0, 1, 11)[:, None].repeat(3, axis=1)
    assert np.abs(cg.evaluate(spec, luts, grays) - grays).max() < 1e-9


def _lch(rgb):
    lab = cn.lab_from_rgb01(np.atleast_2d(rgb))[0]
    return lab[:, 0], np.hypot(lab[:, 1], lab[:, 2]), np.degrees(np.arctan2(lab[:, 2], lab[:, 1])) % 360


def test_hsl_edits_lch_in_the_selected_band_only():
    skin = np.array([[224, 172, 140]]) / 255  # hexcone hue ~23 deg: mostly orange, some red
    l0, c0, h0 = _lch(skin)
    spec, luts = cg.normalize(grade([{'type': 'hsl', 'bands': {'red': {'hue': 10}, 'orange': {'hue': 10}}}]))
    l1, c1, h1 = _lch(cg.evaluate(spec, luts, skin))
    assert l1 == pytest.approx(l0, abs=1e-6) and c1 == pytest.approx(c0, abs=1e-6)
    assert (h1 - h0) % 360 == pytest.approx(10, abs=1e-6)  # cross-faded weights sum to one
    green = np.array([[0.2, 0.6, 0.2]])
    spec, luts = cg.normalize(grade([{'type': 'hsl', 'bands': {'green': {'saturation': 0.5, 'lightness': -5}}}]))
    l2, c2, h2 = _lch(cg.evaluate(spec, luts, green))
    lg, cg_, hg = _lch(green)
    assert c2 == pytest.approx(cg_ * 0.5, abs=1e-6) and l2 == pytest.approx(lg - 5, abs=1e-6)
    assert h2 == pytest.approx(hg, abs=1e-6)
    far = np.array([[0.8, 0.1, 0.1], [0.1, 0.2, 0.8]])  # red and blue sit outside the green cross-fade
    assert np.abs(cg.evaluate(spec, luts, far) - far).max() < 1e-9


def test_hsl_is_continuous_across_the_neutral_ramp():
    spec, luts = cg.normalize(grade([{'type': 'hsl', 'bands': {'aqua': {'hue': 30, 'saturation': 2}}}]))
    line = np.linspace(0, 1, 4001)[:, None] * np.array([[-0.2, 0.05, 0.08]]) + 0.5  # gray toward aqua
    _, chroma, _ = _lch(line)
    ramp = line[chroma <= 14]  # covers the 2..12 C* ramp; beyond it gamut clipping meets the steep gamma toe
    assert len(ramp) > 1000
    assert np.abs(np.diff(cg.evaluate(spec, luts, ramp), axis=0)).max() < 0.002


def test_curves_and_hsl_report_compile_error_and_bake_clf(tmp_path):
    ops = [
        {'type': 'curves', 'master': [[0, 0], [0.25, 0.2], [0.75, 0.8], [1, 1]]},
        {'type': 'hsl', 'bands': {'orange': {'saturation': 1.2}, 'green': {'saturation': 0.6, 'hue': 15}}},
    ]
    receipt = compile_run(tmp_path, grade(ops), size=65, exports=['cube', 'clf'])
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    assert receipt['result']['files']['clf']['mode'] == 'baked-compiled-cube'
    error = receipt['result']['accuracy']['delta_e2000']
    assert error['median'] < 0.05 and error['max'] < 1.5
    refused = compile_run(tmp_path, grade(ops[:1]), exports=['cube', 'cc'], name='cc')
    assert refused['status'] == 'FAILED' and 'COLOR_GRADE_CDL_NOT_REPRESENTABLE' in refused['error']


# --- exchange files against OpenColorIO, when installed ------------------------


def _ocio_apply(path, points, cdl_style=None):
    ocio = pytest.importorskip('PyOpenColorIO')
    transform = ocio.FileTransform(src=str(path), interpolation=ocio.INTERP_TETRAHEDRAL)
    if cdl_style:
        transform.setCDLStyle(getattr(ocio, cdl_style))
    buffer = points.astype(np.float32).copy()
    ocio.Config.CreateRaw().getProcessor(transform).getDefaultCPUProcessor().applyRGB(buffer)
    return buffer


def test_exports_evaluate_identically_in_opencolorio(tmp_path):
    pytest.importorskip('PyOpenColorIO')
    look = tmp_path / 'look.cube'
    look.write_text(
        cn.cube_text(np.clip(cn.identity_table(9) ** np.array([0.9, 1.0, 1.1]), 0, 1), 'look'), encoding='utf-8'
    )
    points = np.random.default_rng(7).random((2000, 3))
    chain = grade(
        [
            {'type': 'exposure', 'stops': 0.5},
            {'type': 'white_balance', 'gains': [1.08, 1.0, 0.9], 'preserve_luminance': True},
            CDL,
            {'type': 'lut', 'source': ref(look), 'interpolation': 'tetrahedral'},
        ]
    )
    receipt = compile_run(tmp_path, chain, exports=['cube', 'clf'])
    assert receipt['result']['files']['clf']['mode'] == 'parametric'
    spec, luts = cg.normalize(chain)
    analytic = cg.evaluate(spec, luts, points)
    assert np.abs(_ocio_apply(receipt['result']['files']['clf']['path'], points) - analytic).max() < 1e-4
    cdl = compile_run(tmp_path, grade([CDL]), exports=['cube', 'cc'], name='cdl')
    spec, luts = cg.normalize(grade([CDL]))
    analytic = cg.evaluate(spec, luts, points)
    assert np.abs(_ocio_apply(cdl['result']['files']['cc']['path'], points, 'CDL_ASC') - analytic).max() < 1e-4
    srgb_chain = grade(
        [
            {'type': 'exposure', 'stops': 0.7},
            {'type': 'white_balance', 'gains': [1.05, 1.0, 0.93], 'preserve_luminance': False},
            CDL,
        ],
        interpretation='srgb-sdr-display',
    )
    srgb = compile_run(tmp_path, srgb_chain, exports=['cube', 'clf'], name='srgb')
    assert srgb['result']['files']['clf']['mode'] == 'parametric'
    assert 'monCurveFwd' in Path(srgb['result']['files']['clf']['path']).read_text(encoding='utf-8')
    spec, luts = cg.normalize(srgb_chain)
    assert (
        np.abs(_ocio_apply(srgb['result']['files']['clf']['path'], points) - cg.evaluate(spec, luts, points)).max()
        < 1e-4
    )
    baked = compile_run(tmp_path, grade([CDL], strength=0.6), exports=['cube', 'clf'], name='baked')
    assert baked['result']['files']['clf']['mode'] == 'baked-compiled-cube'
    via_clf = _ocio_apply(baked['result']['files']['clf']['path'], points)
    via_cube = _ocio_apply(baked['result']['files']['cube']['path'], points)
    assert np.abs(via_clf - via_cube).max() < 1e-4


# --- color-lut-apply strength and end-to-end measurement ----------------------

needs_media = pytest.mark.skipif(not cm.available(), reason='FFmpeg/ffprobe required')


def lut_apply(tmp_path, video, cube, name, **extra):
    request = {
        'operation': 'color-lut-apply',
        'source': ref(video),
        'input_color': {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'verified-metadata'},
        'interpolation': 'tetrahedral',
        **({'lut': ref(cube)} if cube is not None else {}),
        **extra,
    }
    return rt.run(request, tmp_path / name, rt.Tools())


def profile(tmp_path, video, name):
    request = {
        'operation': 'color-profile-scan',
        'source': ref(video),
        'start': 0,
        'end': 1,
        'samples': {'mode': 'times', 'times': [0.5]},
        'analysis_size': [48, 32],
        'input_color': {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'verified-metadata'},
        'palette_colors': 1,
        'max_samples': 1,
    }
    receipt = rt.run(request, tmp_path / name, rt.Tools())
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    return receipt['result']['aggregate']


@needs_media
def test_lut_strength_derives_a_bound_cube_and_blends_on_media(tmp_path):
    png = cm.image(tmp_path / 'chart.png', [((200, 30, 30), 0.5), ((30, 40, 200), 0.5)])
    video = cm.encode_sdr(png, tmp_path / 'chart.mp4', seconds=1)
    invert = tmp_path / 'invert.cube'
    invert.write_text(cn.cube_text(1.0 - cn.identity_table(17), 'invert'), encoding='utf-8')
    full = lut_apply(tmp_path, video, invert, 'full')
    assert full['status'] == 'SUCCEEDED' and 'strength' not in full['result']
    assert (tmp_path / 'full' / 'selected.cube').read_bytes() == invert.read_bytes()
    half = lut_apply(tmp_path, video, invert, 'half', strength=0.5)
    assert half['status'] == 'SUCCEEDED', half.get('error')
    applied = half['result']['strength']['applied_cube']
    assert applied['sha256'] == hashlib.sha256(Path(applied['path']).read_bytes()).hexdigest()
    # identity + 0.5 * (invert - identity) == 0.5 everywhere: the chart becomes flat mid gray.
    stats = profile(tmp_path, tmp_path / 'half' / 'graded.mp4', 'measure-half')
    assert stats['chroma']['mean'] < 2.0 and abs(stats['luma']['p50'] - 0.5) < 3 / 255
    bad = lut_apply(tmp_path, video, invert, 'bad', strength=0)
    assert bad['status'] == 'FAILED' and 'LUT_STRENGTH_OUT_OF_RANGE' in bad['error']


@needs_media
def test_compile_apply_measure_round_trip_matches_analytic_exposure(tmp_path):
    png = cm.image(tmp_path / 'gray.png', [((100, 100, 100), 1)])
    video = cm.encode_sdr(png, tmp_path / 'gray.mp4', seconds=1)
    compiled = compile_run(tmp_path, grade([{'type': 'exposure', 'stops': 1}]), size=65, name='compile')
    applied = lut_apply(tmp_path, video, compiled['result']['files']['cube']['path'], 'apply')
    assert applied['status'] == 'SUCCEEDED', applied.get('error')
    stats = profile(tmp_path, tmp_path / 'apply' / 'graded.mp4', 'measure')
    expected_code = min(1.0, (100 / 255) ** 2.4 * 2) ** (1 / 2.4)
    expected_lab = cn.lab_from_rgb01(np.array([[expected_code] * 3]))[0][0]
    measured = np.array([stats['lab_mean'][k] for k in 'Lab'])
    assert float(cn.ciede2000(measured, expected_lab)[0]) < 1.5
    assert math.isclose(stats['luma']['p50'], expected_code, abs_tol=2.5 / 255)


def _y_plane_10bit(video, width, height):
    import subprocess

    raw = subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', str(video), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'yuv420p10le', '-'],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(raw[: width * height * 2], dtype='<u2').reshape(height, width)


@needs_media
def test_ten_bit_source_keeps_ten_bit_precision_through_the_lut(tmp_path):
    import subprocess
    from PIL import Image

    width, height = 1024, 16
    ramp = Image.new('I;16', (width, height))
    ramp.putdata([round(x * 65535 / (width - 1)) for _ in range(height) for x in range(width)])
    ramp.save(tmp_path / 'ramp.png')
    source = tmp_path / 'ramp10.mp4'
    subprocess.run(
        [
            'ffmpeg',
            '-v',
            'error',
            '-y',
            '-loop',
            '1',
            '-framerate',
            '25',
            '-t',
            '0.4',
            '-i',
            tmp_path / 'ramp.png',
            '-vf',
            'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le,'
            + cm.frame_tags(colorspace='bt709', color_primaries='bt709', color_trc='bt709', color_range='tv'),
            '-c:v',
            'libx264',
            '-qp',
            '0',
            '-preset',
            'ultrafast',
            *cm.SDR_TAGS,
            '-color_range',
            'tv',
            source,
        ],
        check=True,
    )
    # A 10x contrast stretch around mid gray magnifies the working precision: an 8-bit intermediate
    # leaves ~34-code steps in the 10-bit output, a 10-bit path ~9-code steps (measured 33 vs 14 max).
    stretch = tmp_path / 'stretch.cube'
    stretch.write_text(cn.cube_text(np.clip((cn.identity_table(65) - 0.45) * 10, 0, 1), 'stretch'), encoding='utf-8')
    receipt = lut_apply(tmp_path, source, stretch, 'ten')
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    result = receipt['result']
    assert result['bit_depth'] == {
        'source': 10,
        'lut_working_format': 'gbrp10le',
        'output': 10,
        'basis': 'source pixel format; no 8-bit intermediate for 10-bit sources',
    }
    assert result['video']['pix_fmt'] == 'yuv420p10le'
    assert len(np.unique(_y_plane_10bit(source, width, height)[height // 2])) > 800
    columns = _y_plane_10bit(result['video']['path'], width, height).astype(float).mean(axis=0)
    inside = (columns > 120) & (columns < 880)
    assert inside.sum() > 60
    assert np.abs(np.diff(columns[inside])).max() < 22


@needs_media
def test_srgb_tagged_media_runs_end_to_end_under_the_srgb_interpretation(tmp_path):
    png = cm.image(tmp_path / 'gray.png', [((100, 100, 100), 1)])
    video = cm.encode_sdr(png, tmp_path / 'srgb.mp4', seconds=1, transfer='iec61966-2-1')
    srgb_color = {'space': 'srgb-sdr', 'range': 'limited', 'basis': 'verified-metadata'}
    compiled = compile_run(
        tmp_path, grade([{'type': 'exposure', 'stops': 1}], interpretation='srgb-sdr-display'), size=65, name='compile'
    )
    refused = lut_apply(tmp_path, video, compiled['result']['files']['cube']['path'], 'as-bt709')
    assert refused['status'] == 'FAILED' and 'COLOR_METADATA_CONFLICT: color_transfer' in refused['error']
    applied = lut_apply(tmp_path, video, compiled['result']['files']['cube']['path'], 'apply', input_color=srgb_color)
    assert applied['status'] == 'SUCCEEDED', applied.get('error')
    assert applied['result']['output_color']['observed']['color_transfer'] == 'iec61966-2-1'
    request = {
        'operation': 'color-profile-scan',
        'source': ref(applied['result']['video']['path']),
        'start': 0,
        'end': 1,
        'samples': {'mode': 'times', 'times': [0.5]},
        'analysis_size': [48, 32],
        'input_color': srgb_color,
        'palette_colors': 1,
        'max_samples': 1,
    }
    receipt = rt.run(request, tmp_path / 'measure', rt.Tools())
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    assert 'sRGB piecewise EOTF' in receipt['result']['interpretation']
    stats = receipt['result']['aggregate']
    expected_code = _to_code(_to_linear(100 / 255, 'srgb') * 2, 'srgb')
    expected_lab = cn.lab_from_rgb01(np.array([[expected_code] * 3]), 'srgb')[0][0]
    measured = np.array([stats['lab_mean'][k] for k in 'Lab'])
    assert float(cn.ciede2000(measured, expected_lab)[0]) < 1.5
    bt1886_lab = cn.lab_from_rgb01(np.array([[expected_code] * 3]), 'bt1886')[0][0]
    assert abs(measured[0] - expected_lab[0]) < abs(measured[0] - bt1886_lab[0])  # measured under sRGB, not gamma 2.4


def _rgb_at(video, frames):
    import subprocess

    picks = '+'.join('eq(n,%d)' % f for f in frames)
    raw = subprocess.run(
        [
            'ffmpeg',
            '-v',
            'error',
            '-i',
            str(video),
            '-vf',
            f"select='{picks}',scale=in_color_matrix=bt709:in_range=tv:out_range=pc,format=rgb24",
            '-fps_mode',
            'passthrough',
            '-f',
            'rawvideo',
            '-',
        ],
        check=True,
        capture_output=True,
    ).stdout
    size = len(raw) // len(frames)
    return [
        np.frombuffer(raw[k * size : (k + 1) * size], dtype=np.uint8).reshape(-1, 3).mean(axis=0)
        for k in range(len(frames))
    ]


@needs_media
def test_layers_apply_in_order_to_exact_frame_ranges(tmp_path):
    png = cm.image(tmp_path / 'dark.png', [((48, 48, 48), 1)])
    video = cm.encode_sdr(png, tmp_path / 'dark.mp4', seconds=3)  # 75 frames
    brighten, invert = tmp_path / 'up.cube', tmp_path / 'invert.cube'
    identity = cn.identity_table(33)
    brighten.write_text(cn.cube_text(np.clip(identity**2.4 * 2, 0, 1) ** (1 / 2.4), 'up'), encoding='utf-8')
    invert.write_text(cn.cube_text(1.0 - identity, 'invert'), encoding='utf-8')
    layers = [{'lut': ref(brighten), 'ranges': [[0, 25]]}, {'lut': ref(invert), 'ranges': [[20, 50]], 'strength': 1}]
    receipt = lut_apply(tmp_path, video, None, 'layers', layers=layers)
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    result = receipt['result']
    assert [l['frames'] for l in result['layers']] == [25, 30]
    readback = {row['frame']: row for row in result['readback']['frames']}
    assert 50 in readback and readback[50]['active_layers'] == []  # one frame outside every range
    assert all(row['delta_e2000_median'] <= 3.0 for row in readback.values())
    up = float(np.clip((48 / 255) ** 2.4 * 2, 0, 1) ** (1 / 2.4) * 255)
    expected = {0: up, 19: up, 20: 255 - up, 24: 255 - up, 25: 255 - 48, 49: 255 - 48, 50: 48, 74: 48}
    measured = _rgb_at(result['video']['path'], list(expected))
    for (frame, value), rgb in zip(expected.items(), measured, strict=True):
        assert abs(rgb.mean() - value) < 3, (frame, rgb, value)


def test_layer_strength_is_applied_once_in_the_readback_prediction(tmp_path):
    png = cm.image(tmp_path / 'dark.png', [((48, 48, 48), 1)])
    video = cm.encode_sdr(png, tmp_path / 'dark.mp4', seconds=1)
    invert = tmp_path / 'invert.cube'
    invert.write_text(cn.cube_text(1.0 - cn.identity_table(33), 'invert'), encoding='utf-8')
    receipt = lut_apply(
        tmp_path, video, None, 'half', layers=[{'lut': ref(invert), 'ranges': [[0, 25]], 'strength': 0.5}]
    )
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    measured = _rgb_at(receipt['result']['video']['path'], [12])[0]
    assert abs(measured.mean() - (48 + 0.5 * (255 - 2 * 48))) < 3, measured


def test_layer_readback_predicts_with_the_requested_interpolation(tmp_path):
    png = cm.image(tmp_path / 'mid.png', [((128, 128, 128), 1)])
    video = cm.encode_sdr(png, tmp_path / 'mid.mp4', seconds=1)
    corner = np.zeros((2, 2, 2, 3))
    corner[1, 1, 1] = 1.0  # non-affine: mid-gray is ~0.125 trilinear but ~0.5 tetrahedral
    cube = tmp_path / 'corner.cube'
    cube.write_text(cn.cube_text(corner, 'corner'), encoding='utf-8')
    receipt = lut_apply(
        tmp_path, video, None, 'trilinear', interpolation='trilinear', layers=[{'lut': ref(cube), 'ranges': [[0, 25]]}]
    )
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    measured = _rgb_at(receipt['result']['video']['path'], [12])[0]
    assert measured.mean() < 64, measured  # trilinear, not the tetrahedral ~128


def test_readback_grades_unaveraged_pixels_of_wide_fine_detail(tmp_path):
    from PIL import Image

    stripes = np.zeros((64, 512, 3), dtype=np.uint8)
    stripes[:, 1::2] = 235  # one-pixel columns; area-averaging before the LUT would predict a brightened mid-gray
    png = tmp_path / 'stripes.png'
    Image.fromarray(stripes).save(png)
    video = cm.encode_sdr(png, tmp_path / 'stripes.mp4', seconds=1)
    up = tmp_path / 'up.cube'
    up.write_text(cn.cube_text(np.clip(cn.identity_table(33) ** 2.4 * 4, 0, 1) ** (1 / 2.4), 'up2'), encoding='utf-8')
    receipt = lut_apply(tmp_path, video, None, 'stripes', layers=[{'lut': ref(up), 'ranges': [[0, 25]]}])
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    readback = receipt['result']['readback']  # each pixel predicted, then 8x8 block means compared
    assert readback['block'] == 8 and readback['block_stride'] == 1 and readback['blocks_per_frame'] == 64 * 8


def _noisy_sdr(tmp_path, sigma=8, width=1024, height=288, frames=24):
    """A warm gradient with per-pixel noise that changes every frame, like a low-light sensor's."""
    import subprocess

    rng = np.random.default_rng(3)
    base = np.linspace(0.15, 0.85, width)[None, :, None] * np.ones((height, 1, 3)) * np.array([1.0, 0.9, 0.8])
    raw = b''.join(
        (np.clip(base + rng.normal(0, sigma / 255, base.shape), 0, 1) * 255 + 0.5).astype(np.uint8).tobytes()
        for _ in range(frames)
    )
    out = tmp_path / 'noisy.mp4'
    subprocess.run(
        [
            'ffmpeg',
            '-v',
            'error',
            '-y',
            '-f',
            'rawvideo',
            '-pix_fmt',
            'rgb24',
            '-s',
            f'{width}x{height}',
            '-r',
            '24',
            '-i',
            '-',
            '-vf',
            'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,'
            'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv',
            '-c:v',
            'libx264',
            '-crf',
            '12',
            '-color_primaries',
            'bt709',
            '-color_trc',
            'bt709',
            '-colorspace',
            'bt709',
            '-color_range',
            'tv',
            str(out),
        ],
        input=raw,
        check=True,
        timeout=120,
    )
    return out


def _warm_cube(tmp_path):
    cube = tmp_path / 'warm.cube'
    cube.write_text(
        cn.cube_text(np.clip(cn.identity_table(33) * np.array([1.08, 1.0, 0.9]) + [0.01, 0, -0.01], 0, 1), 'warm'),
        encoding='utf-8',
    )
    return cube


@needs_media
def test_layer_readback_compares_block_means_so_sensor_noise_is_not_counted(tmp_path):
    receipt = lut_apply(
        tmp_path, _noisy_sdr(tmp_path), None, 'noisy', layers=[{'lut': ref(_warm_cube(tmp_path)), 'ranges': [[0, 12]]}]
    )
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    readback = receipt['result']['readback']
    # Point-sampled single pixels measured above the gate of 3 here: the output encode smooths the noise.
    assert readback['block'] == 8 and all(row['delta_e2000_median'] < 1.5 for row in readback['frames'])


@needs_media
def test_layer_readback_still_catches_a_wrong_render(tmp_path, monkeypatch):
    import color_numerics

    interpolate = color_numerics.interpolate
    monkeypatch.setattr(
        color_numerics, 'interpolate', lambda *a, **k: interpolate(*a, **k) * 0.85
    )  # predict 15% darker
    receipt = lut_apply(
        tmp_path, _noisy_sdr(tmp_path), None, 'wrong', layers=[{'lut': ref(_warm_cube(tmp_path)), 'ranges': [[0, 12]]}]
    )
    assert receipt['status'] == 'FAILED' and 'COLOR_LAYER_READBACK_MISMATCH' in receipt['error'], receipt.get('error')


@pytest.mark.parametrize(
    'change,error',
    [
        (lambda r: r.update(lut=r['layers'][0]['lut']), 'COLOR_LUT_OR_LAYERS_REQUIRED'),
        (lambda r: r.update(strength=0.5), 'COLOR_LAYER_STRENGTH_BELONGS_TO_LAYER'),
        (lambda r: r['layers'][0].update(ranges=[[10, 5]]), 'COLOR_LAYER_RANGE_OUTSIDE_OR_UNSORTED'),
        (lambda r: r['layers'][0].update(ranges=[[0, 10], [5, 20]]), 'COLOR_LAYER_RANGE_OUTSIDE_OR_UNSORTED'),
        (lambda r: r['layers'][0].update(ranges=[[0, 26]]), 'COLOR_LAYER_RANGE_OUTSIDE_OR_UNSORTED'),
        (lambda r: r['layers'][0].update(ranges=[[0, 1.5]]), 'COLOR_LAYER_RANGE_INVALID'),
        (lambda r: r.update(layers=[]), 'COLOR_LAYERS_INVALID'),
    ],
)
@needs_media
def test_layer_validation(tmp_path, change, error):
    png = cm.image(tmp_path / 'g.png', [((90, 90, 90), 1)])
    video = cm.encode_sdr(png, tmp_path / 'g.mp4', seconds=1)  # 25 frames
    cube = tmp_path / 'id.cube'
    cube.write_text(cn.cube_text(cn.identity_table(5), 'id'), encoding='utf-8')
    request = {
        'operation': 'color-lut-apply',
        'source': ref(video),
        'input_color': {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'verified-metadata'},
        'interpolation': 'tetrahedral',
        'layers': [{'lut': ref(cube), 'ranges': [[0, 25]]}],
    }
    change(request)
    receipt = rt.run(request, tmp_path / 'run', rt.Tools())
    assert receipt['status'] == 'FAILED' and error in receipt['error']


@pytest.mark.parametrize('size', [(8192, 32), (4096, 16), (1920, 1080), (64, 8), (8, 8)])
def test_readback_block_grid_is_never_empty(size):
    import color_ops

    block, stride, rows, cols = color_ops._block_grid(*size)
    assert rows and cols and rows[-1] < size[1] // block and cols[-1] < size[0] // block
    assert len(rows) * len(cols) * block * block <= max(color_ops.READBACK_PIXEL_BUDGET, block * block)

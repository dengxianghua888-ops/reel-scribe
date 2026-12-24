"""Shared test environment checks for the top-level test tree.

Real-font regressions need Noto Sans CJK. They are not skipped when it is
missing: if any selected test needs it, collection stops with one failure that
says how to install or point to the font, instead of many scattered failures.
Deselect them explicitly with ``-m "not cjk_font"`` to run the rest.
"""

import os
from pathlib import Path
import shutil
import subprocess

import pytest

FONT_ENV = 'EDITING_TEST_CJK_FONT'
FONT_NAME = 'NotoSansCJK-Regular.ttc'
KNOWN_LOCATIONS = (
    Path('/usr/share/fonts/opentype/noto') / FONT_NAME,  # Debian / Ubuntu fonts-noto-cjk
    Path('/usr/share/fonts/noto-cjk') / FONT_NAME,  # Fedora / Arch
    Path('/usr/share/fonts/google-noto-cjk') / FONT_NAME,
    Path.home() / 'Library' / 'Fonts' / FONT_NAME,  # macOS user install
    Path('/Library/Fonts') / FONT_NAME,
    Path('/opt/homebrew/share/fonts') / FONT_NAME,
)
INSTALL_HINT = (
    'Noto Sans CJK (' + FONT_NAME + ') is required by the selected real-font tests.\n'
    '  Debian/Ubuntu: sudo apt-get install fonts-noto-cjk\n'
    '  macOS:         brew install --cask font-noto-sans-cjk\n'
    '  Elsewhere:     set ' + FONT_ENV + '=/absolute/path/to/' + FONT_NAME + '\n'
    'Or deselect these tests explicitly with: -m "not cjk_font"'
)


def locate_cjk_font():
    """Return the Noto Sans CJK regular collection, or None. An explicit variable must be valid."""
    configured = os.environ.get(FONT_ENV)
    if configured:
        path = Path(configured)
        if not (path.is_absolute() and path.is_file()):
            raise pytest.UsageError(FONT_ENV + ' must name an existing absolute font file: ' + configured)
        return path
    for path in KNOWN_LOCATIONS:
        if path.is_file():
            return path
    if shutil.which('fc-match'):
        try:
            found = subprocess.run(
                ['fc-match', '-f', '%{file}', 'Noto Sans CJK SC:style=Regular'],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            found = ''
        if found and Path(found).name == FONT_NAME and Path(found).is_file():
            return Path(found)
    return None


def pytest_configure(config):
    config.addinivalue_line('markers', 'cjk_font: needs the real Noto Sans CJK font (see tests/conftest.py)')


def _needs_font(item):
    return 'cjk_font' in getattr(item, 'fixturenames', ()) or item.get_closest_marker('cjk_font') is not None


@pytest.hookimpl(tryfirst=True)  # before -m deselection, so "not cjk_font" sees fixture users too
def pytest_collection_modifyitems(session, config, items):
    for item in items:
        if _needs_font(item):
            item.add_marker('cjk_font')


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session):
    needing = [item for item in session.items if _needs_font(item)]
    if needing and locate_cjk_font() is None:
        raise pytest.UsageError('%d selected tests need the CJK font.\n%s' % (len(needing), INSTALL_HINT))


@pytest.fixture(scope='session')
def cjk_font():
    path = locate_cjk_font()
    assert path is not None, INSTALL_HINT  # unreachable after collection; kept for direct fixture use
    return path

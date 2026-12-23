#!/usr/bin/env python3
"""HTML component rendering through a pinned HyperFrames (architecture v2 R1.10).

The renderer is an optional dependency, installed with
  (cd tools/html-render && npm ci --ignore-scripts)
and always run offline: telemetry, update checks and auto-install are switched off, the
browser and FFmpeg paths are given explicitly, and the proxy points nowhere, so a component
that reaches for the network fails instead of rendering differently. HyperFrames keeps edit
history inside the project (.hyperframes/) and copies of project files in its home cache, so
each render works on a temporary copy with its cache, history, config and state directories
inside the same temporary area: the component source and the user's home stay untouched.

Component rules (checked before every render, and by CI without Node):
  - CSS @keyframes or WAAPI only; no GSAP (fetched from a CDN by default, and not under an
    open-source licence);
  - no external URLs in src, href or url(); fonts are files in the project, never local()
    system fonts, which differ between machines;
  - the root carries data-composition-id and either data-no-timeline or a __timelines
    registration; every other timed element (data-start) has class "clip";
  - HyperFrames lint must report no errors and no warnings.
"""

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from contract_core import sha256
from process_core import exec_tool

ROOT = Path(__file__).resolve().parents[1]
PINNED = '0.9.58'
OFFLINE = {
    'HYPERFRAMES_NO_TELEMETRY': '1',
    'DO_NOT_TRACK': '1',
    'HYPERFRAMES_NO_UPDATE_CHECK': '1',
    'HYPERFRAMES_NO_AUTO_INSTALL': '1',
    'HYPERFRAMES_NO_OPTIONAL_INSTALL': '1',
    'HYPERFRAMES_SKIP_SKILLS': '1',
    'HTTPS_PROXY': 'http://127.0.0.1:9',
    'HTTP_PROXY': 'http://127.0.0.1:9',
    'https_proxy': 'http://127.0.0.1:9',
    'http_proxy': 'http://127.0.0.1:9',
    'NO_PROXY': 'localhost,127.0.0.1',
    'no_proxy': 'localhost,127.0.0.1',
}
BROWSERS = ('/opt/pw-browsers/chromium_headless_shell',)
EXTERNAL = re.compile(
    r'''(?:src|href)\s*=\s*["']\s*(?:https?:)?//|url\(\s*["']?\s*(?:https?:)?//|@import\s+["']?(?:https?:)?//''', re.I
)
REFERENCE = re.compile(r'''(?:src|href)\s*=\s*["']([^"'#]+)["']|url\(\s*["']?([^"')]+)["']?\s*\)''', re.I)


class RenderError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def check_composition(project):
    """Rule violations in a component project (index.html plus its files); empty when clean."""
    project = Path(project)
    page = project / 'index.html'
    if not page.is_file():
        return ['index.html missing']
    html = page.read_text(encoding='utf-8')
    problems = []
    if EXTERNAL.search(html):
        problems.append('external URL: components must not load from the network')
    if re.search(r'gsap', html, re.I):
        problems.append('GSAP: use CSS @keyframes or WAAPI')
    if re.search(r'local\(', html):
        problems.append('local() font: ship the font file with the component; system fonts differ between machines')
    root = re.search(r'<[^>]*data-composition-id="[^"]+"[^>]*>', html)
    if root is None:
        problems.append('no element with data-composition-id')
    elif 'data-no-timeline' not in root.group(0) and '__timelines' not in html:
        problems.append('root has neither data-no-timeline nor a __timelines registration')
    for tag in re.findall(r'<[^>]*\sdata-start="[^"]*"[^>]*>', html):
        if 'data-composition-id' in tag:
            continue
        classes = re.search(r'class="([^"]*)"', tag)
        if not classes or 'clip' not in classes.group(1).split():
            problems.append('timed element without class "clip": ' + tag[:60])
    for groups in REFERENCE.findall(html):
        ref = (groups[0] or groups[1]).strip()
        if not ref or ref.startswith(('data:', '#')) or re.match(r'^[a-z]+:', ref, re.I):
            continue
        if not (project / ref).resolve().is_file():
            problems.append('missing local file: ' + ref)
    return problems


def cli(root=ROOT):
    configured = os.environ.get('EDITING_HTML_RENDER_CLI')
    path = (
        Path(configured)
        if configured
        else Path(root) / 'tools' / 'html-render' / 'node_modules' / 'hyperframes' / 'bin' / 'hyperframes.mjs'
    )
    return path if path.is_file() else None


def browser():
    configured = os.environ.get('EDITING_HTML_BROWSER')
    candidates = (
        ([configured] if configured else [])
        + list(BROWSERS)
        + [shutil.which(n) for n in ('chrome-headless-shell', 'chromium')]
    )
    return next((Path(c) for c in candidates if c and Path(c).exists()), None)


def media_tools(tools=None):
    """The FFmpeg and FFprobe a render hands to HyperFrames: the Tools paths when given, else the runtime's own
    lookup (EDITING_FFMPEG / EDITING_FFPROBE, then PATH)."""
    if tools is not None:
        return tools.ffmpeg, tools.ffprobe
    return (
        os.environ.get('EDITING_FFMPEG') or shutil.which('ffmpeg'),
        os.environ.get('EDITING_FFPROBE') or shutil.which('ffprobe'),
    )


def available(root=ROOT, tools=None):
    """HyperFrames, a headless browser, Node and the FFmpeg/FFprobe the render will use (configured or on PATH)."""
    return bool(
        cli(root)
        and browser()
        and shutil.which('node')
        and all(path and Path(path).is_file() for path in media_tools(tools))
    )


def _env(tools, scratch):
    """Offline switches, explicit tool paths, and every place HyperFrames writes moved into scratch."""
    scratch = Path(scratch)
    places = {
        'HYPERFRAMES_CACHE_DIR': 'cache',
        'HYPERFRAMES_HISTORY_ROOT': 'history',
        'HYPERFRAMES_CONFIG_DIR': 'config',
        'HYPERFRAMES_FONT_CACHE_DIR': 'fonts',
        'HYPERFRAMES_EXTRACT_CACHE_DIR': 'extract',
        'XDG_CACHE_HOME': 'xdg-cache',
        'XDG_STATE_HOME': 'xdg-state',
        'XDG_CONFIG_HOME': 'xdg-config',
    }
    for folder in places.values():
        (scratch / folder).mkdir(parents=True, exist_ok=True)
    return {
        **os.environ,
        **OFFLINE,
        **{k: str(scratch / v) for k, v in places.items()},
        'HYPERFRAMES_BROWSER_PATH': str(browser()),
        'PRODUCER_HEADLESS_SHELL_PATH': str(browser()),
        'HYPERFRAMES_FFMPEG_PATH': tools.ffmpeg,
        'HYPERFRAMES_FFPROBE_PATH': tools.ffprobe,
    }


def render(project, output, fps, tools, workers=1, root=ROOT, container='mp4'):
    """Render a component project offline to MP4, or to MOV (ProRes 4444 with alpha) for layers that sit over
    picture. Returns the output identity and the renderer identity."""
    if container not in ('mp4', 'mov') or Path(output).suffix.lower() != '.' + container:
        raise RenderError(f'HTML_RENDER_CONTAINER: {container} output needs a .{container} path')
    problems = check_composition(project)
    if problems:
        raise RenderError('COMPONENT_RULES: ' + '; '.join(problems))
    if not available(root, tools):
        raise RenderError('HTML_RENDERER_UNAVAILABLE: install with (cd tools/html-render && npm ci --ignore-scripts)')
    entry = cli(root)
    package = json.loads((entry.parent.parent / 'package.json').read_text(encoding='utf-8'))
    if package.get('version') != PINNED:
        raise RenderError(f'HTML_RENDERER_VERSION: found {package.get("version")}, pinned {PINNED}')
    with tempfile.TemporaryDirectory(prefix='html-render-') as scratch:
        copy = Path(scratch) / 'project'
        shutil.copytree(project, copy, ignore=shutil.ignore_patterns('.hyperframes'))
        return _render_copy(
            copy, Path(output), fps, tools, workers, entry, _env(tools, Path(scratch) / 'state'), container
        )


def _render_copy(project, output, fps, tools, workers, entry, env, container='mp4'):
    # Through exec_tool: cancellation and timeout stop the whole process group, browser included.

    lint = exec_tool(['node', str(entry), 'lint', '.', '--json'], cwd=project, env=env, timeout=120, check=False)
    try:
        report = json.loads(lint.stdout)
    except ValueError as exc:
        raise RenderError('HTML_LINT_UNREADABLE: ' + lint.stderr[-300:]) from exc
    if report.get('errorCount') or report.get('warningCount'):
        findings = '; '.join(
            f'{f.get("code")}' for f in report.get('findings', []) if f.get('severity') in ('error', 'warning')
        )
        raise RenderError('HTML_LINT: ' + findings)
    output.parent.mkdir(parents=True, exist_ok=True)
    run = exec_tool(
        [
            'node',
            str(entry),
            'render',
            '.',
            '-o',
            str(output),
            '-f',
            str(fps),
            '-w',
            str(workers),
            '--no-browser-gpu',
            '--quiet',
            '--format',
            container,
        ],
        cwd=project,
        env=env,
        timeout=1800,
        check=False,
    )
    if run.returncode != 0 or not output.is_file():
        raise RenderError('HTML_RENDER_FAILED: ' + (run.stderr or run.stdout)[-400:])
    version = exec_tool([str(browser()), '--version'], timeout=30, check=False).stdout.strip()
    return {
        'video': {'path': str(output), 'sha256': sha256(output)},
        'renderer': {
            'name': 'hyperframes',
            'version': PINNED,
            'browser': version or str(browser()),
            'node': exec_tool(['node', '--version'], timeout=30, check=False).stdout.strip(),
            'offline': True,
            'workers': workers,
            'container': container,
        },
    }

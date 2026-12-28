"""The server against the official MCP Python SDK client (test-only dependency ``mcp``)."""

import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

mcp = pytest.importorskip('mcp')
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='needs FFmpeg')


def with_session(work_root, scenario, **env):
    """Run ``scenario(session, initialized)``; the SDK checks every result against its output schema."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith('EDITING_') and k != 'DEEPSEEK_API_KEY'}
    clean.update(env, EDITING_SKILL_WORK_ROOT=str(work_root), PYTHONDONTWRITEBYTECODE='1')
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT / 'scripts/mcp_server.py')], env=clean)

    async def main():
        async with stdio_client(server) as (read, write), mcp.ClientSession(read, write) as session:
            started = await session.initialize()
            await scenario(session, started)

    asyncio.run(asyncio.wait_for(main(), 90))


def test_initialize_and_the_three_base_tools(tmp_path):
    async def scenario(session, started):
        assert started.protocol_version == '2025-11-25' and started.instructions is None
        tools = {t.name: t for t in (await session.list_tools()).tools}
        assert set(tools) == {'diagnose_installation', 'list_skills', 'run_operation'}
        assert all(t.output_schema['type'] == 'object' for t in tools.values())
        listed = await session.call_tool('list_skills', {})
        assert not listed.is_error and listed.structured_content['entries']
        found = await session.call_tool('diagnose_installation', {})
        assert not found.is_error and found.structured_content['schema']
        refused = await session.call_tool('run_operation', {'request': {}, 'work_dir': '/outside'})
        assert refused.is_error and 'NEW_WORK_DIR_UNDER_CONFIGURED_ROOT_REQUIRED' in refused.content[0].text

    with_session(tmp_path, scenario, EDITING_SKILL_TOOL_EXPOSURE='atomic')


def test_every_grouped_tool_lists_and_refuses_an_empty_call_with_a_reason(tmp_path):
    async def scenario(session, started):
        tools = [t for t in (await session.list_tools()).tools if (t.meta or {}).get('editing/group')]
        assert len(tools) > 50
        for tool in tools:
            result = await session.call_tool(tool.name, {})
            assert result.is_error, tool.name
            error = result.structured_content['error']
            assert error['code'] == 'TOOL_ARGUMENT_REQUIRED' and len(error['message']) > 25, tool.name

    with_session(tmp_path, scenario, EDITING_MCP_GROUPS='all')
    assert list(tmp_path.iterdir()) == []


@needs_ffmpeg
def test_success_failure_progress_and_cancellation_of_grouped_tools(tmp_path):
    runs, clip = tmp_path / 'runs', tmp_path / 'a.mp4'
    runs.mkdir()
    subprocess.run(
        ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=2', '-pix_fmt', 'yuv420p', str(clip)],
        check=True,
    )

    async def scenario(session, started):
        messages = []

        async def progress(count, total, message):
            messages.append(message)

        done = await session.call_tool('media_inspect', {'source': {'path': str(clip)}}, progress_callback=progress)
        assert not done.is_error and done.structured_content['status'] == 'SUCCEEDED'
        assert messages[0].startswith('Started') and 'Executing operation' in messages
        frames = await session.call_tool('frame_extract', {'source': {'path': str(clip)}, 'times': [0.5]})
        assert not frames.is_error, frames.structured_content
        picture = next(o['path'] for o in frames.structured_content['outputs'] if o['path'].endswith('.png'))
        assert (runs / picture).is_file()
        late = await session.call_tool('frame_extract', {'source': {'path': str(clip)}, 'times': [99]})
        assert late.is_error and late.structured_content['error']['code']
        with pytest.raises(Exception):  # noqa: B017 - the SDK's own timeout, after which it cancels the call
            await session.call_tool('media_qc', {'media': {'path': str(clip)}}, read_timeout_seconds=0.0001)
        again = await session.call_tool('media_inspect', {'source': {'path': str(clip)}})
        assert not again.is_error, 'the session goes on after a cancelled call'

    with_session(runs, scenario, EDITING_MCP_GROUPS='inspect')


def test_the_slim_entry_arrives_as_server_instructions(tmp_path):
    config = tmp_path / 'config.json'
    config.write_text('{"schema": "harness-config/1", "slim_entry": true}', encoding='utf-8')

    async def scenario(session, started):
        text = (ROOT / 'registry/entry-slim.md').read_text(encoding='utf-8')
        assert started.instructions.startswith(text) and str(ROOT) in started.instructions[len(text) :]
        names = [t.name for t in (await session.list_tools()).tools]
        assert names[-1] == 'route_request'
        result = await session.call_tool(
            'route_request', {'utterance': '第二段换个镜头，其他别动', 'work_exists': True}
        )
        assert not result.is_error and result.structured_content['next'] == 'read'
        assert result.structured_content['read'][0]['id'] == 'raven-local-revision'
        assert result.structured_content['library_root'] == str(ROOT)

    with_session(tmp_path, scenario, EDITING_HARNESS_CONFIG=str(config), EDITING_SKILL_TOOL_EXPOSURE='atomic')

"""Live smoke test for KiCadTool.

Requires a running KiCad 9+ with the API server enabled
(Preferences -> Plugins -> "Enable KiCad API server") and a board open.
Skips itself when kicad-python isn't installed or KiCad can't be reached, so
it's safe to collect in CI.

Run explicitly with::

    pytest chia/pcb/kicad/test/test_kicad_tool_live.py -v
"""

import pytest

kipy = pytest.importorskip("kipy", reason="kicad-python not installed")

from chia.pcb.kicad.kicad_tool import KiCadTool


@pytest.fixture(scope="module")
def kicad_reachable():
    """Skip the whole module if a live KiCad IPC endpoint isn't available."""
    try:
        kipy.KiCad().get_version()
    except Exception as exc:  # no server / no GUI / socket refused
        pytest.skip(f"No reachable KiCad IPC endpoint: {exc}")


def _make_tool(**kwargs):
    # No task_options -> the tool's Ray actor lands on the local node, which is
    # where a developer's KiCad GUI is running.
    return KiCadTool("kicad_test", **kwargs)


def test_run_script_returns_version(kicad_reachable):
    tool = _make_tool()
    try:
        out = tool.run_kicad_script("result = kicad.get_version()")
        assert "result=" in out
    finally:
        tool.stop()


def test_script_stdout_is_captured(kicad_reachable):
    tool = _make_tool()
    try:
        out = tool.run_kicad_script("print('hello from kipy')")
        assert "hello from kipy" in out
    finally:
        tool.stop()


def test_exceptions_are_returned_not_raised(kicad_reachable):
    tool = _make_tool()
    try:
        out = tool.run_kicad_script("raise ValueError('boom')")
        assert out.startswith("ERROR:")
        assert "boom" in out
    finally:
        tool.stop()


def test_read_only_blocks_mutation_calls(kicad_reachable):
    tool = _make_tool(read_only=True)
    try:
        out = tool.run_kicad_script("board.save()")
        assert out.startswith("Error: tool is read-only")
    finally:
        tool.stop()


def test_timeout_returns_error(kicad_reachable):
    tool = _make_tool(timeout_seconds=1)
    try:
        out = tool.run_kicad_script("import time; time.sleep(5)")
        assert "timed out" in out
    finally:
        tool.stop()

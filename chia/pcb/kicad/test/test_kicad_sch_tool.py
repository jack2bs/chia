"""Tests for KiCadSchTool.

Unlike test_kicad_tool_live.py, these need no running KiCad — kicad_sch_api
edits files on disk — so they run wherever the library is installed. Skips
itself if kicad-sch-api isn't present.

    pytest chia/pcb/kicad/test/test_kicad_sch_tool.py -v
"""

import os

import pytest

pytest.importorskip("kicad_sch_api", reason="kicad-sch-api not installed")

from chia.pcb.kicad import KiCadSchTool


def test_create_add_and_save(tmp_path):
    sch_path = str(tmp_path / "test.kicad_sch")
    tool = KiCadSchTool("sch_test", sch_path=sch_path, title="Test")
    try:
        out = tool.run_sch_script(
            "sch.components.add(lib_id='Device:R', reference='R1', value='10k', "
            "position=(100, 100))\n"
            "sch.save(sch_path)\n"
            "result = len(list(sch.components.all()))"
        )
        assert "result=1" in out
        assert os.path.isfile(sch_path), "schematic file should have been written"
    finally:
        tool.stop()


def test_state_persists_across_calls(tmp_path):
    tool = KiCadSchTool("sch_persist", sch_path=str(tmp_path / "p.kicad_sch"), title="P")
    try:
        tool.run_sch_script("sch.components.add(lib_id='Device:R', reference='R1')")
        out = tool.run_sch_script("result = [c.reference for c in sch.components.all()]")
        assert "R1" in out, "component added in a prior call should still be present"
    finally:
        tool.stop()


def test_exceptions_are_returned_not_raised(tmp_path):
    tool = KiCadSchTool("sch_err", sch_path=str(tmp_path / "e.kicad_sch"))
    try:
        out = tool.run_sch_script("raise ValueError('boom')")
        assert out.startswith("ERROR:")
        assert "boom" in out
    finally:
        tool.stop()


def test_read_only_blocks_save(tmp_path):
    tool = KiCadSchTool("sch_ro", sch_path=str(tmp_path / "ro.kicad_sch"), read_only=True)
    try:
        out = tool.run_sch_script("sch.save(sch_path)")
        assert out.startswith("Error: tool is read-only")
    finally:
        tool.stop()

"""KiCad integration for CHIA.

Exposes a running KiCad instance to agents over MCP via the kicad-python
(``kipy``) IPC bindings. See :class:`chia.pcb.kicad.kicad_tool.KiCadTool`.
"""

from chia.pcb.kicad.kicad_tool import KiCadTool
from chia.pcb.kicad.kicad_sch_tool import KiCadSchTool

__all__ = ["KiCadTool", "KiCadSchTool"]

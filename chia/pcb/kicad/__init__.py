"""KiCad integration for CHIA.

Exposes a running KiCad instance to agents over MCP via the kicad-python
(``kipy``) IPC bindings. See :class:`chia.pcb.kicad.kicad_tool.KiCadTool`.
"""

from chia.pcb.kicad.kicad_tool import KiCadTool

__all__ = ["KiCadTool"]

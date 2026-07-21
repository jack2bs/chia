from __future__ import annotations

import contextlib
import io
import os
import threading
from typing import Dict, Optional

from chia.base.tools.ChiaTool import ChiaTool


class KiCadSchTool(ChiaTool):
    """MCP tool that runs agent-authored ``kicad-sch-api`` scripts on a schematic.

    Unlike :class:`KiCadTool` (which drives a *running* KiCad GUI over the IPC
    socket), this operates on a ``.kicad_sch`` file **directly on disk** via the
    ``kicad_sch_api`` (``ksa``) library — no KiCad instance needs to be running.
    That makes it a good fit for headless schematic authoring.

    Like :class:`KiCadTool`, it exposes a single escape-hatch tool,
    ``run_sch_script``, rather than one wrapper per library call: ``ksa`` is a
    stateful object graph (``Schematic -> components / wires / labels / ...``)
    whose natural unit of work is a multi-step edit, so letting the agent write
    that as one Python snippet gives full coverage with nothing to maintain.

    The ``Schematic`` object is created (or loaded from ``sch_path``) lazily in
    the tool-server process and **persists across calls**, so the agent can
    build the schematic up incrementally over many snippets. Edits live in
    memory until the agent calls ``sch.save(sch_path)``.

    Args (via ``setup``):
        sch_path: path to the ``.kicad_sch`` to load and/or save to. If it does
            not exist and ``create_if_missing`` is True, a new schematic named
            ``title`` is created in memory (save it to this path when done).
        title: name for a newly-created schematic.
        create_if_missing: create a fresh schematic when ``sch_path`` is absent.
        read_only: best-effort screen that rejects snippets referencing save/
            export/backup calls. Advisory, not a sandbox.
        timeout_seconds: bound on how long one snippet may run.
    """

    _MUTATION_MARKERS = (
        ".save(",
        ".save_as(",
        ".backup(",
        ".export_",
    )

    def setup(
        self,
        sch_path: Optional[str] = None,
        title: str = "Schematic",
        create_if_missing: bool = True,
        read_only: bool = False,
        timeout_seconds: int = 120,
    ):
        self.sch_path = sch_path
        self.title = title
        self.create_if_missing = create_if_missing
        self.read_only = read_only
        self.timeout_seconds = timeout_seconds
        # kicad_sch_api module + the live Schematic. Created lazily in the
        # actor process and dropped from pickled state (the Schematic holds
        # non-trivial parser state we don't want to ship over Ray).
        self._ksa = None
        self._sch = None

        self.mcp.add_tool(self.run_sch_script, name=f"{self.name}_run_sch_script")

    # ----- schematic lifecycle --------------------------------------------

    def _schematic(self):
        """Return ``(ksa, sch)``, loading/creating the schematic on first use."""
        if self._sch is not None:
            return self._ksa, self._sch

        import kicad_sch_api as ksa

        self._ksa = ksa
        if self.sch_path and os.path.isfile(self.sch_path):
            self._sch = ksa.load_schematic(self.sch_path)
        elif self.create_if_missing:
            self._sch = ksa.create_schematic(self.title)
        else:
            raise FileNotFoundError(
                f"schematic not found: {self.sch_path!r} (and create_if_missing "
                "is False)"
            )
        return self._ksa, self._sch

    def __getstate__(self):
        state = super().__getstate__()
        state["_ksa"] = None
        state["_sch"] = None
        return state

    # ----- MCP-exposed method ---------------------------------------------

    def run_sch_script(self, code: str) -> str:
        """Execute a Python snippet against the schematic using kicad_sch_api.

        These names are pre-bound in the snippet:

          - ``ksa``      -- the ``kicad_sch_api`` module
          - ``sch``      -- the live Schematic (persists across calls)
          - ``sch_path`` -- the configured ``.kicad_sch`` path (save target)
          - ``result``   -- ``None``; assign to it to return a value

        Stdout is captured and returned, followed by ``result`` if set. Build
        incrementally and persist with ``sch.save(sch_path)``. Example::

            r = sch.components.add(lib_id="Device:R", reference="R1",
                                   value="10k", position=(100, 100))
            sch.add_label("VCC", position=(100, 90))
            sch.save(sch_path)
            result = len(sch.components.all())

        Args:
            code (str): Python source to execute in the tool process with full
                access to ``kicad_sch_api`` via the bound ``sch`` object.
        """
        if self.read_only:
            hit = next((m for m in self._MUTATION_MARKERS if m in code), None)
            if hit is not None:
                return (
                    f"Error: tool is read-only; script references '{hit}', which "
                    "would persist/export the schematic. Remove it or configure "
                    "the tool with read_only=False."
                )

        ksa, sch = self._schematic()
        namespace = {"ksa": ksa, "sch": sch, "sch_path": self.sch_path, "result": None}
        buf = io.StringIO()
        outcome: Dict[str, object] = {}

        def _run():
            try:
                with contextlib.redirect_stdout(buf):
                    exec(code, namespace)  # noqa: S102 - intentional escape hatch
                outcome["ok"] = True
            except Exception as exc:
                outcome["error"] = f"{type(exc).__name__}: {exc}"

        worker = threading.Thread(target=_run, daemon=True)
        worker.start()
        worker.join(self.timeout_seconds)
        if worker.is_alive():
            return f"Error: script timed out after {self.timeout_seconds}s"

        if "error" in outcome:
            tail = buf.getvalue()
            return f"ERROR: {outcome['error']}" + (f"\n{tail}" if tail else "")

        output = buf.getvalue()
        if namespace["result"] is not None:
            output += ("\n" if output else "") + f"result={namespace['result']!r}"
        return output or "(no output)"

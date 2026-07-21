from __future__ import annotations

import contextlib
import io
import threading
from typing import Dict, Optional

from chia.base.tools.ChiaTool import ChiaTool


class KiCadTool(ChiaTool):
    """MCP tool for driving a running KiCad over the IPC API (``kipy``).

    Exposes a small set of **curated, high-level board operations** plus a
    ``run_kicad_script`` **escape hatch**:

      - ``list_footprints`` / ``place_footprint`` / ``place_footprints`` —
        read and (re)position footprints on a 19.05 mm-style grid.
      - ``set_board_outline`` — draw a rectangular Edge.Cuts outline.
      - ``save_board`` — persist the board.
      - ``autoroute`` — bridge to the Freerouting autorouter (.dsn -> .ses).
      - ``run_kicad_script`` — execute arbitrary ``kipy`` Python for anything
        the curated tools don't cover (full API coverage, nothing to maintain).

    The curated tools exist because a bare code-exec escape hatch makes the
    agent reinvent coordinate math and the ``kipy`` object model on every call;
    named operations with typed args are far more reliable for the common cases,
    while the escape hatch keeps the long tail reachable.

    **Placement.** ``kipy`` talks to a *running* KiCad 9+ GUI over an IPC socket
    (enable it in KiCad via Preferences -> Plugins -> "Enable KiCad API
    server"). The tool actor must therefore run on the machine hosting that
    KiCad. Pin it with a custom Ray resource, e.g.::

        KiCadTool("kicad", task_options={"resources": {"kicad": 1.0}})

    and give that node the ``kicad`` resource in your cluster.yaml.

    **Safety.** ``run_kicad_script`` executes arbitrary Python in the tool
    process. ``read_only=True`` applies a best-effort static screen that rejects
    snippets referencing KiCad mutation/commit calls; it is advisory, not a
    sandbox. ``timeout_seconds`` bounds how long a snippet may run.
    """

    # Substrings that indicate a board-mutating or commit call. Best-effort
    # only: this is a screen to catch accidental writes in read-only mode, not
    # a security boundary.
    _MUTATION_MARKERS = (
        "update_items",
        "create_items",
        "remove_items",
        "push_commit",
        "begin_commit",
        ".save(",
        ".save_as(",
        ".commit(",
    )

    def setup(
        self,
        socket_path: Optional[str] = None,
        read_only: bool = False,
        timeout_seconds: int = 120,
    ):
        """Register tools and store config.

        ``name``/``task_options`` are consumed by the auto-generated
        ``__init__`` (see ChiaTool.__init_subclass__), which runs
        ``ChiaTool.__init__`` before this and ``__post_init__`` after, so
        ``self.name`` and ``self.mcp`` are already available here and there is
        no need to call either explicitly.
        """
        self.socket_path = socket_path
        self.read_only = read_only
        self.timeout_seconds = timeout_seconds
        # Live IPC client. Created lazily inside the actor process (never on the
        # driver) because it holds a socket that cannot be pickled; dropped in
        # __getstate__ so Ray can still serialize the tool.
        self._kicad = None

        n = self.name
        # Curated board operations.
        self.mcp.add_tool(self.list_footprints, name=f"{n}_list_footprints")
        self.mcp.add_tool(self.place_footprint, name=f"{n}_place_footprint")
        self.mcp.add_tool(self.place_footprints, name=f"{n}_place_footprints")
        self.mcp.add_tool(self.set_board_outline, name=f"{n}_set_board_outline")
        self.mcp.add_tool(self.save_board, name=f"{n}_save_board")
        self.mcp.add_tool(self.autoroute, name=f"{n}_autoroute")
        # Escape hatch for the long tail.
        self.mcp.add_tool(self.run_kicad_script, name=f"{n}_run_kicad_script")

    # ----- connection ------------------------------------------------------

    def _client(self):
        """Return a live ``kipy.KiCad`` client, (re)connecting as needed.

        Runs in the tool-server (actor) process, so this is where the socket is
        first opened. Pings the existing client and reconnects if KiCad was
        restarted since the last call.
        """
        try:
            if self._kicad is not None:
                self._kicad.get_version()  # cheap liveness probe
                return self._kicad
        except Exception:
            self._kicad = None

        from kipy import KiCad

        if self.socket_path:
            self._kicad = KiCad(socket_path=self.socket_path)
        else:
            self._kicad = KiCad()
        return self._kicad

    def __getstate__(self):
        # Drop the socket so Ray can pickle the tool (mirrors ChiaTool base,
        # which drops the actor handle).
        state = super().__getstate__()
        state["_kicad"] = None
        return state

    # ----- helpers ---------------------------------------------------------

    def _writable_guard(self) -> Optional[str]:
        if self.read_only:
            return "Error: tool is read-only; configure read_only=False to edit the board."
        return None

    @staticmethod
    def _find_footprint(board, reference: str):
        for fp in board.get_footprints():
            if fp.reference_field.text == reference:
                return fp
        return None

    # ----- curated board operations ---------------------------------------

    def list_footprints(self) -> str:
        """List the footprints on the open board as
        ``REF<tab>VALUE<tab>x_mm<tab>y_mm<tab>rot`` lines.

        Use this to learn the references the schematic import produced before
        placing them.
        """
        from kipy.util import to_mm

        board = self._client().get_board()
        rows = []
        for fp in board.get_footprints():
            pos = fp.position
            rows.append(
                f"{fp.reference_field.text}\t{fp.value_field.text}\t"
                f"{to_mm(pos.x):.3f}\t{to_mm(pos.y):.3f}\t{fp.orientation.degrees:g}"
            )
        return "\n".join(rows) if rows else "(no footprints on board)"

    def place_footprint(
        self, reference: str, x_mm: float, y_mm: float, rotation_deg: float = 0.0
    ) -> str:
        """Move footprint ``reference`` to (``x_mm``, ``y_mm``) and rotate it.

        Coordinates are the footprint origin in board millimetres; rotation is
        in degrees counter-clockwise. The footprint must already exist on the
        board (imported from the schematic).

        Args:
            reference (str): footprint reference, e.g. ``"SW1"`` or ``"U1"``.
            x_mm (float): X position in mm.
            y_mm (float): Y position in mm.
            rotation_deg (float): orientation in degrees (default 0).
        """
        guard = self._writable_guard()
        if guard:
            return guard
        from kipy.geometry import Vector2
        from kipy.board_types import Angle

        board = self._client().get_board()
        fp = self._find_footprint(board, reference)
        if fp is None:
            return f"Error: no footprint with reference {reference!r} on the board."
        fp.position = Vector2.from_xy_mm(x_mm, y_mm)
        fp.orientation = Angle.from_degrees(rotation_deg)
        board.update_items([fp])
        return f"placed {reference} at ({x_mm}, {y_mm}) mm, rotation {rotation_deg}°"

    def place_footprints(self, placements: list) -> str:
        """Batch-place many footprints in ONE call (efficient for a key matrix).

        ``placements`` is a list of objects, each with keys ``reference``,
        ``x_mm``, ``y_mm``, and optional ``rotation_deg`` (default 0), e.g.::

            [{"reference": "SW1", "x_mm": 9.5, "y_mm": 9.5},
             {"reference": "SW2", "x_mm": 28.6, "y_mm": 9.5, "rotation_deg": 0}]

        All found footprints are updated in a single commit. Returns how many
        were placed and lists any references not found.
        """
        guard = self._writable_guard()
        if guard:
            return guard
        from kipy.geometry import Vector2
        from kipy.board_types import Angle

        board = self._client().get_board()
        index = {fp.reference_field.text: fp for fp in board.get_footprints()}
        changed, missing = [], []
        for p in placements:
            ref = p.get("reference")
            fp = index.get(ref)
            if fp is None:
                missing.append(ref)
                continue
            fp.position = Vector2.from_xy_mm(float(p["x_mm"]), float(p["y_mm"]))
            fp.orientation = Angle.from_degrees(float(p.get("rotation_deg", 0.0)))
            changed.append(fp)
        if changed:
            board.update_items(changed)
        msg = f"placed {len(changed)} footprint(s)"
        if missing:
            msg += f"; {len(missing)} reference(s) not found: {missing[:10]}"
        return msg

    def set_board_outline(
        self,
        width_mm: float,
        height_mm: float,
        origin_x_mm: float = 0.0,
        origin_y_mm: float = 0.0,
    ) -> str:
        """Draw a rectangular board outline on the Edge.Cuts layer.

        The rectangle spans ``width_mm`` x ``height_mm`` with its top-left
        corner at (``origin_x_mm``, ``origin_y_mm``). This adds a new outline;
        it does not remove any existing Edge.Cuts geometry, so call it once.
        """
        guard = self._writable_guard()
        if guard:
            return guard
        from kipy.geometry import Vector2
        from kipy.board_types import BoardRectangle, BoardLayer

        board = self._client().get_board()
        rect = BoardRectangle()
        rect.top_left = Vector2.from_xy_mm(origin_x_mm, origin_y_mm)
        rect.bottom_right = Vector2.from_xy_mm(
            origin_x_mm + width_mm, origin_y_mm + height_mm
        )
        rect.layer = BoardLayer.BL_Edge_Cuts
        board.create_items([rect])
        return (
            f"drew {width_mm} x {height_mm} mm outline on Edge.Cuts "
            f"at ({origin_x_mm}, {origin_y_mm})"
        )

    def save_board(self, path: Optional[str] = None) -> str:
        """Save the open board. With ``path``, saves a copy there
        (``save_as``); otherwise saves in place.
        """
        guard = self._writable_guard()
        if guard:
            return guard
        board = self._client().get_board()
        if path:
            board.save_as(path, overwrite=True)
            return f"saved board to {path}"
        board.save()
        return "saved board"

    def autoroute(
        self, dsn_path: str, output_ses_path: Optional[str] = None, ignore_nets: str = ""
    ) -> str:
        """Route a Specctra ``.dsn`` with the Freerouting autorouter.

        This bridges to Freerouting (https://github.com/freerouting/freerouting):
        it reads ``dsn_path`` and writes a routed ``.ses`` session file. It does
        NOT touch the live board — KiCad 9 has no headless Specctra exchange, so
        you export the ``.dsn`` from KiCad (File -> Export -> Specctra DSN) and
        re-import the resulting ``.ses`` (File -> Import -> Specctra Session)
        yourself.

        Freerouting must be reachable: set the ``FREEROUTING_JAR`` environment
        variable to the freerouting ``.jar`` (a Java runtime must be on PATH).

        Args:
            dsn_path (str): input Specctra ``.dsn`` exported from KiCad.
            output_ses_path (str): output ``.ses`` (defaults next to the .dsn).
            ignore_nets (str): comma-separated nets to leave unrouted (e.g.
                ``"GND,VCC"``).
        """
        import os
        import shutil
        import subprocess

        if not os.path.isfile(dsn_path):
            return f"Error: .dsn file not found: {dsn_path}"
        jar = os.environ.get("FREEROUTING_JAR")
        if not jar or not os.path.isfile(jar):
            return (
                "Error: set FREEROUTING_JAR to the freerouting jar path "
                "(download from github.com/freerouting/freerouting; needs Java)."
            )
        java = shutil.which("java")
        if java is None:
            return "Error: 'java' not found on PATH (Freerouting needs a Java runtime)."

        ses = output_ses_path or (os.path.splitext(dsn_path)[0] + ".ses")
        cmd = [java, "-jar", jar, "-de", dsn_path, "-do", ses]
        if ignore_nets.strip():
            cmd += ["-inc", ignore_nets.strip()]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            return "Error: freerouting timed out after 1800s"
        tail = (proc.stdout or "")[-800:]
        if not os.path.isfile(ses):
            return (
                f"Error: freerouting produced no .ses (rc={proc.returncode}).\n"
                f"{tail or proc.stderr[:800]}"
            )
        return f"routed {dsn_path} -> {ses} (rc={proc.returncode})\n{tail}"

    # ----- escape hatch ----------------------------------------------------

    def run_kicad_script(self, code: str) -> str:
        """Execute a Python snippet against the running KiCad instance.

        The snippet runs with these names already bound:

          - ``kicad``  -- a connected ``kipy.KiCad`` client
          - ``board``  -- ``kicad.get_board()``, or ``None`` if no board is open
          - ``result`` -- ``None``; assign to it to return a value

        Anything printed to stdout is captured and returned, followed by
        ``result`` if you set it. Use kipy's fetch -> mutate ->
        ``board.update_items([...])`` cycle for edits, and ``board.save()`` to
        persist. Example::

            fps = board.get_footprints()
            result = [f"{fp.reference}\\t{fp.value}" for fp in fps]

        Args:
            code (str): Python source to execute. Runs in the tool process with
                full access to the ``kipy`` API via the bound ``kicad`` client.
        """
        if self.read_only:
            hit = next((m for m in self._MUTATION_MARKERS if m in code), None)
            if hit is not None:
                return (
                    f"Error: tool is read-only; script references '{hit}', which "
                    "may mutate or persist the board. Remove it or configure the "
                    "tool with read_only=False."
                )

        kicad = self._client()
        try:
            board = kicad.get_board()
        except Exception:
            board = None  # no board open; scripts that don't need one still run

        namespace = {"kicad": kicad, "board": board, "result": None}
        buf = io.StringIO()
        outcome: Dict[str, object] = {}

        def _run():
            try:
                with contextlib.redirect_stdout(buf):
                    exec(code, namespace)  # noqa: S102 - intentional escape hatch
                outcome["ok"] = True
            except Exception as exc:  # surface the traceback-ish message to the agent
                outcome["error"] = f"{type(exc).__name__}: {exc}"

        # Run in a worker thread so a hung IPC call can't wedge the tool forever.
        # We can't force-kill the thread, but join(timeout) lets us return.
        # Only this thread touches the (non-thread-safe) client, and we join
        # before the next call, so there is no concurrent access.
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

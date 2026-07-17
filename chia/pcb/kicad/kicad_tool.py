from __future__ import annotations

import contextlib
import io
import threading
from typing import Dict, Optional

from chia.base.tools.ChiaTool import ChiaTool


class KiCadTool(ChiaTool):
    """MCP tool that runs agent-authored ``kipy`` scripts against a running KiCad.

    This deliberately exposes a *single* escape-hatch tool, ``run_kicad_script``,
    rather than a curated wrapper per kicad-python call. ``kipy`` is a stateful
    object graph (``KiCad -> Board -> Footprint/Net/Track/...``) whose natural
    unit of work is a fetch -> mutate -> commit cycle; letting the agent write
    that cycle as one Python snippet gives complete coverage of the library with
    nothing to maintain, and keeps the whole mutation atomic within one call
    (which suits the stateless-HTTP MCP transport).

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

        self.mcp.add_tool(self.run_kicad_script, name=f"{self.name}_run_kicad_script")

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

    # ----- MCP-exposed method ---------------------------------------------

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

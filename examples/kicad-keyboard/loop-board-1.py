"""kicad-keyboard loop (stage 2): a Claude Code agent lays out the PCB.

This is the board-layout counterpart to ``loop-schem-1.py`` (which builds the
schematic). It drives a **running KiCad** over the IPC API via ``KiCadTool``
(chia/pcb/kicad), exposing the ``kicad_run_kicad_script`` MCP tool, and asks the
agent to place and lay out the DZ60 board from the footprints imported from the
schematic, guided by ``dz60_spec.md``.

Why this stage needs a running KiCad (and a manual step), unlike stage 1:

    kicad-sch-api edits schematic files headlessly, but there is **no headless
    "Update PCB from Schematic"** in KiCad — `kicad-cli pcb` only does
    drc/export/render, and the IPC API can't import a netlist. Getting the
    footprints + nets onto the board is therefore a GUI action you run once
    before this loop. After that, the IPC API is fully capable of the *layout*
    (reading/moving footprints, drawing the board outline, routing), which is
    what this loop automates.

Preconditions (all on this machine — see cluster.yaml, head-only and native):

  * The cluster is up:  ``chia up examples/kicad-keyboard/cluster.yaml``
  * KiCad 9+ is running with Preferences -> Plugins -> "Enable KiCad API
    server", with the keyboard PROJECT open and its board (.kicad_pcb) open in
    the PCB editor.
  * You have run **Tools -> Update PCB from Schematic** (F8) once, so the
    board holds the footprints and ratsnest from the stage-1 schematic. (If the
    board is empty, the agent will say so — it cannot import the netlist for
    you.)
  * The Claude Code CLI is authenticated for the Ray workers (see the README /
    CLAUDE_CODE_OAUTH_TOKEN note).

Human in the loop: after each agent turn the loop pauses and asks for a
follow-up. Type one to continue the SAME claude session (full prior context and
the layout so far), or press Enter to finish. Run this in a terminal.

Run:  ``python examples/kicad-keyboard/loop-board-1.py``
"""

from __future__ import annotations

import os
from pathlib import Path

from chia.base.ChiaFunction import get
from chia.models.claude import ClaudeCodeLLM
from chia.pcb.kicad import KiCadTool

# --- configuration ---------------------------------------------------------

HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "dz60_spec.md"

# The board the agent lays out and saves. Override with KICAD_KEYBOARD_BOARD.
# Defaults to the .kicad_pcb sibling of the stage-1 schematic's project.
BOARD_PATH = os.environ.get(
    "KICAD_KEYBOARD_BOARD",
    str(Path.home() / "Documents" / "KiCad" / "KiCad-Projects" / "Keyboard" / "Keyboard.kicad_pcb"),
)

# KiCadTool("kicad", ...) registers these MCP tools (curated + escape hatch):
TOOL_BASENAME = "kicad"

# Live agent trace (watch with: tail -f examples/kicad-keyboard/logs/claude_code_*.log)
LOG_DIR = str(HERE / "logs")

LLM_MODEL = "claude-opus-4-8"

SYSTEM_MESSAGE = (
    "You are an expert PCB layout engineer driving a live KiCad 9 instance over "
    "an MCP tool set backed by KiCad's IPC API (kicad-python). You have curated "
    "tools — `kicad_list_footprints`, `kicad_place_footprint`, "
    "`kicad_place_footprints` (batch), `kicad_set_board_outline`, "
    "`kicad_save_board`, and `kicad_autoroute` (Freerouting bridge) — plus a "
    "`kicad_run_kicad_script` escape hatch that runs arbitrary kipy Python "
    "(`kicad`/`board`/`result` pre-bound) for anything the curated tools do not "
    "cover. PREFER the curated tools; use the escape hatch only for the long "
    "tail. Work in small, verified steps."
)

TASK_TEMPLATE = """\
Lay out the PCB for the keyboard described in the specification below, in the \
KiCad board currently open on this machine. This is board LAYOUT only — the \
logical design already exists in the schematic.

How to work:
- Explore first with `kicad_list_footprints` to see what the schematic import \
produced (references, values, current positions).
- If there are NO footprints, the netlist has not been imported. Say so plainly \
— you cannot import it via the API. The user must run KiCad's "Update PCB from \
Schematic" (F8) first.
- Then do the LAYOUT with the curated tools:
  * Place the switch matrix with `kicad_place_footprints` (ONE batch call) on \
the 19.05 mm grid at the spec section-4 coordinates \
(switch center = ((x + w/2)*19.05, (y + 0.5)*19.05) mm).
  * Place the MCU, USB (top edge), crystal, decoupling, reset, and lighting \
parts with `kicad_place_footprint`, logically near what they connect to.
  * Draw the outline with `kicad_set_board_outline` as the GH60 rectangle \
(~285 x 95 mm) from spec section 2.
  * Persist with `kicad_save_board`.
  * Routing (optional): `kicad_autoroute` bridges to Freerouting, but note it \
consumes a Specctra .dsn and emits a .ses — KiCad 9 has no headless Specctra \
exchange, so the .dsn export / .ses import are manual KiCad steps. Skip routing \
unless asked.
- AVOID OVERLAPS as you place, and pay attention to specific layers — two \
different layer groups catch two different kinds of collision:
  * **Courtyards** (`F.CrtYd` front and `B.CrtYd` back) define each footprint's \
mechanical keep-out: if two components' courtyards intersect, the parts \
physically overlap. Check BOTH sides — a bottom-side hot-swap socket can collide \
with a top-side part directly above it, and that only shows up when you compare \
front and back courtyards.
  * **Copper** (`F.Cu`/`B.Cu`) and **paste** (`F.Paste`/`B.Paste`) layers define \
ELECTRICAL overlap: pads that overlap there are shorted / have merged solder \
joints. Treat any copper or paste overlap between pads that are not on the same \
net as an error to fix.
  Read footprint/pad geometry (e.g. `fp.bounding_box`, pad shapes, and the \
courtyard graphics via `kicad_run_kicad_script`) to detect intersections, and \
nudge placements until courtyards no longer intersect and no unrelated pads \
share copper/paste.
- Use `kicad_run_kicad_script` only for things the curated tools don't cover \
(e.g. mounting holes, reading nets, inspecting per-layer geometry). Issue ONE \
tool call per turn and wait for its result — the MCP transport drops parallel \
calls on one session.
- Every [CONFIRM] item that affects layout (exact outline dimensions, \
mounting-hole coordinates, USB connector footprint) is a decision you must make \
AND report; do not choose silently.

Finish with a short summary: what you placed/routed, which [CONFIRM] items you \
decided and how, and anything you left for a later turn.

=== DZ60 SPECIFICATION ===
{spec}
"""


# --- main ------------------------------------------------------------------

def main():
    spec = SPEC_PATH.read_text()
    task = TASK_TEMPLATE.format(spec=spec)

    # Runs on the head (this Mac) via the "kicad" resource; the IPC tool must be
    # co-located with the running KiCad GUI whose socket it connects to.
    kicad = KiCadTool(TOOL_BASENAME, task_options={"resources": {"kicad": 1}})
    try:
        # resume_session=True keeps every prompt() on ONE claude session, so
        # each follow-up turn sees the full prior conversation. Reuse this same
        # llm instance across turns: get() harvests the session transcript back
        # onto it between calls (see _session_tracked in chia/models/claude.py).
        llm = ClaudeCodeLLM(
            model=LLM_MODEL,
            system_message=SYSTEM_MESSAGE,
            timeout_seconds=3600,  # board layout is a long agent run
            dangerously_skip_permissions=True,  # autonomous: allow MCP tool use
            resume_session=True,   # all turns share one conversation
            log_stream=True,       # stream-json + verbose (default)
            log_dir=LOG_DIR,       # write the live event trace here...
            log_all=True,          # ...mirroring every event as it arrives
        )

        print(f"Watch the agent live:  tail -f {LOG_DIR}/claude_code_*.log")

        # Turn 1 sends the full spec + task; later turns send only your text,
        # since the session already holds the spec and everything laid out so far.
        message = task
        turn = 0
        while True:
            turn += 1
            print(f"\n=== Turn {turn}: dispatching (target: {BOARD_PATH}) ... ===")
            result = get(
                llm.prompt.options(resources={"llm": 1}).chia_remote(llm, message, [kicad])
            )
            print(f"\nTurn {turn} finished: success={result.success}, rc={result.returncode}")
            if result.result:
                print("--- agent response ---")
                print(result.result)

            # Human in the loop: continue the SAME session, or finish.
            try:
                message = input(
                    "\n[human] Follow-up to continue the same session, "
                    "or press Enter to finish: "
                ).strip()
            except EOFError:
                message = ""  # non-interactive stdin -> finish after one turn
            if not message:
                print("Finishing.")
                break
    finally:
        kicad.stop()


if __name__ == "__main__":
    main()

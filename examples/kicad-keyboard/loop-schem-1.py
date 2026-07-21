"""kicad-keyboard loop: a Claude Code agent implements the DZ60 schematic.

What this does:

  1. Deploys a ``KiCadSchTool`` (chia/pcb/kicad) onto the head node — this Mac —
     exposing the ``kicad_sch_run_sch_script`` MCP tool. That tool edits a
     ``.kicad_sch`` file on disk via the ``kicad_sch_api`` (``ksa``) library.
  2. Prompts a ``ClaudeCodeLLM`` agent with the DZ60 specification
     (``dz60_spec.md``) and the task of implementing the SCHEMATIC through that
     tool, saving it to ``SCH_PATH``.

Unlike the KiCad IPC route, ``kicad_sch_api`` writes the schematic file
directly — so **KiCad does not need to be running**, and there is no project to
open beforehand. The tool creates the schematic in memory if the file doesn't
exist yet, and the agent saves it to SCH_PATH.

Human in the loop: after each agent turn the loop pauses and asks you for a
follow-up. Type one to send it back into the SAME claude session (the agent
keeps all prior context and the schematic built so far), or press Enter to
finish. This is an interactive script — run it in a terminal.

Preconditions (all on this machine — see cluster.yaml, head-only and native):

  * The cluster is up:  ``chia up examples/kicad-keyboard/cluster.yaml``
  * KiCad 9+ is installed (for its stock symbol libraries, e.g. ``Device:R``).
  * The Claude Code CLI is installed and authenticated for the Ray workers
    (see the README note on CLAUDE_CODE_OAUTH_TOKEN — the CLI runs in an
    SSH-launched Ray process that can't read the macOS login Keychain).

Run:  ``python examples/kicad-keyboard/loop.py``
"""

from __future__ import annotations

import os
from pathlib import Path

from chia.base.ChiaFunction import get
from chia.models.claude import ClaudeCodeLLM
from chia.pcb.kicad import KiCadSchTool

# --- configuration ---------------------------------------------------------

HERE = Path(__file__).resolve().parent
SPEC_PATH = HERE / "dz60_spec.md"

# Where the agent saves the schematic. Override with KICAD_KEYBOARD_SCH.
SCH_PATH = os.environ.get(
    "KICAD_KEYBOARD_SCH",
    str(Path.home() / "Documents" / "KiCad" / "KiCad-Projects" / "Keyboard" / "Keyboard.kicad_sch"),
)

# The MCP tool name the agent will see: KiCadSchTool("kicad_sch", ...) registers
# "<name>_run_sch_script".
TOOL_BASENAME = "kicad_sch"
TOOL_FN = f"{TOOL_BASENAME}_run_sch_script"

# Live agent trace. With log_dir + log_all, ClaudeCodeLLM mirrors every event
# (thinking, responses, tool calls, tool results) to a file as it arrives, so
# you can watch the agent reason in real time from another terminal:
#     tail -f examples/kicad-keyboard/logs/claude_code_*.log
# The prompt runs on the head node (this Mac), so the file is local.
LOG_DIR = str(HERE / "logs")

LLM_MODEL = "claude-opus-4-8"

SYSTEM_MESSAGE = (
    "You are an expert electronics engineer authoring a KiCad schematic. Your "
    f"only actuator is the MCP tool `{TOOL_FN}`, which executes a Python snippet "
    "against the kicad-sch-api library. Inside each snippet the names `ksa` (the "
    "kicad_sch_api module), `sch` (a live Schematic that persists across calls), "
    "and `sch_path` (the save target) are pre-bound; assign to `result` to "
    "return a value and use print() for progress. Work in small, verified steps."
)

TASK_TEMPLATE = """\
Implement the SCHEMATIC for the keyboard described in the specification below, \
using ONLY the `{tool_fn}` tool. This is schematic capture only — no PCB layout.

How to work:
- The tool edits a .kicad_sch file on disk through kicad_sch_api; KiCad need \
not be running. `sch` persists across your calls, so build it up incrementally.
- Explore first: e.g. `result = ksa.__version__`, \
`result = [c.reference for c in sch.components.all()]`, or use \
`ksa.search_symbols(...)` / `ksa.get_symbol_info(...)` to confirm a lib_id and \
its pins before placing a part.
- Add parts with `sch.components.add(lib_id=..., reference=..., value=..., \
position=(x, y))`, connect with `sch.add_wire_between_pins(...)`, \
`sch.wires.add(...)`, and name nets with `sch.add_label(...)`.
- Issue ONE tool call per turn and wait for its result before the next — the \
MCP transport drops parallel calls on one session.
- Capture the full logical design: the ATmega32U4 and its support (crystal, \
decoupling, reset), USB-C, the switch matrix — one diode per switch in COL2ROW \
orientation, wired to the row/column nets named in the spec — and the per-key \
RGB subsystem (an IS31FL3733 on I2C driving one RGB LED per key, per spec §3.5). \
The spec (section 4) defines a single fixed layout of 63 keys; implement the \
complete MCU/USB subsystem and the full 63-key matrix on 5 rows x 14 columns \
(you choose a valid row/col assignment — the spec does not require the stock \
QMK map).
- Every item the spec marks [CONFIRM] (exact crystal value, VID, RGB LED part, \
USB-C connector part) is a decision you must make AND report; do not choose \
silently.
- Save periodically and at the end with:  sch.save(sch_path)

Finish with a short summary: what you built, which [CONFIRM] items you decided \
and how, component/net counts, and anything you scaled down.

=== DZ60 SPECIFICATION ===
{spec}

=== Steps ===
1. Start by finding Digikey links for all of the components you will need by \
   searching the web. Create a spreadsheet with links to each of the components. \
   You should find the hotswap sockets but not the mechanical switches \
   themselves when selecting components. For capacitors and resistors please \
   select 0805 sized components. Please opt for hand-solderable, but small \
   packages for each other component. Please select the cheapest option that \
   meets our needs in each case, but only choose components that are in stock \
   and can be purchased in quantities of 1. Additionally, prefer packages or \
   components that are available in the available KiCad component libraries.

2. Make the schematic. Use global labels instead of net labels and ensure \
   they are oriented correctly. You can use the internet to find the datasheet \
   for the microcontroller (Atmel atmega32u4) which may have info you need.

"""


# --- main ------------------------------------------------------------------

def main():
    spec = SPEC_PATH.read_text()
    task = TASK_TEMPLATE.format(tool_fn=TOOL_FN, spec=spec)

    # Runs on the head (this Mac) via the "kicad" resource; the schematic tool
    # is file-based so it doesn't need a running KiCad, only the local filesystem.
    kicad_sch = KiCadSchTool(
        TOOL_BASENAME,
        sch_path=SCH_PATH,
        title="Keyboard",
        task_options={"resources": {"kicad": 1}},
    )
    try:
        # resume_session=True keeps every prompt() on ONE claude session, so
        # each follow-up turn sees the full prior conversation. Reuse this same
        # llm instance across turns: get() harvests the session transcript back
        # onto it between calls (see _session_tracked in chia/models/claude.py),
        # and the CLI resumes via --resume on turns after the first.
        llm = ClaudeCodeLLM(
            model=LLM_MODEL,
            system_message=SYSTEM_MESSAGE,
            timeout_seconds=3600,  # schematic capture is a long agent run
            dangerously_skip_permissions=True,  # autonomous: allow MCP tool use
            resume_session=True,   # all turns share one conversation
            log_stream=True,       # stream-json + verbose (default)
            log_dir=LOG_DIR,       # write the live event trace here...
            log_all=True,          # ...mirroring every event as it arrives
        )

        print(f"Watch the agent live:  tail -f {LOG_DIR}/claude_code_*.log")

        # Turn 1 sends the full spec + task; later turns send only your text,
        # since the session already holds the spec and everything built so far.
        message = task
        turn = 0
        while True:
            turn += 1
            print(f"\n=== Turn {turn}: dispatching (target: {SCH_PATH}) ... ===")
            result = get(
                llm.prompt.options(resources={"llm": 1}).chia_remote(llm, message, [kicad_sch])
            )
            print(f"\nTurn {turn} finished: success={result.success}, rc={result.returncode}")
            if result.result:
                print("--- agent response ---")
                print(result.result)
            if os.path.isfile(SCH_PATH):
                print(f"(schematic on disk: {SCH_PATH})")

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

        if not os.path.isfile(SCH_PATH):
            print(f"\nWARNING: no schematic found at {SCH_PATH} — agent may not have saved.")
    finally:
        kicad_sch.stop()


if __name__ == "__main__":
    main()

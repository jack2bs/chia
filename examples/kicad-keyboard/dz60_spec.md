# DZ60RGB 60% Keyboard PCB — Design Specification

This document specifies a **DZ60RGB-class 60% mechanical keyboard PCB** in enough
detail to drive an agent that designs the board in KiCad (through the KiCad
tools in `chia/pcb/kicad`).

The DZ60RGB (KBDfans / DZTECH, maintained in QMK as `dztech/dz60rgb`) is a
GH60-compatible, 60% **hot-swap** PCB built around an ATmega32U4, USB-C, a 5×14
switch matrix with per-switch diodes, and **per-key RGB** driven by an
IS31FL3733 LED-matrix controller. This spec targets a faithful, buildable
equivalent (the 63-key arrow layout, §4) — not a byte-exact clone of the
proprietary KBDfans gerbers.

> **Provenance of every number below.** Facts tagged **[QMK]** are taken
> verbatim from the DZ60RGB v2 `keyboard.json`/`config.h` in the QMK firmware
> repo (`keyboards/dztech/dz60rgb`) and are authoritative. Facts tagged **[STD]**
> are fixed keyboard-industry standards (key pitch, stabilizer sizes, GH60 form
> factor). Facts tagged **[CONFIRM]** are typical of this class of board but are
> *not* pinned down by an open source and must be treated as assumptions the
> agent should surface, not invent silently (exact crystal, RGB LED count,
> connector part numbers, hot-swap socket footprint, and mounting-hole
> coordinates fall here).

---

## 1. Intent & scope

- **Goal:** a 60% (GH60 form-factor) hot-swap keyboard PCB that enumerates as a
  USB HID keyboard, scans a 5×14 switch matrix, drives per-key RGB, and runs QMK
  on an ATmega32U4.
- **In scope:** schematic (MCU subsystem, USB, matrix + diodes, reset, per-key
  RGB via an IS31FL3733) and board layout (hot-swap switch grid on a 19.05 mm
  pitch, per-key RGB LEDs, stabilizer cutouts, mounting holes, edge/USB
  placement).
- **Out of scope:** firmware (QMK already supports this board), case/plate
  design, and exact reproduction of KBDfans' silkscreen/branding.

---

## 2. Form factor & mechanical  [STD]

- **Layout class:** 60% (GH60-compatible): no function row and no dedicated nav
  cluster, but this build **includes an arrow cluster** in the bottom-right
  (see §4). Single fixed layout — not the DZ60 multi-layout superset.
- **Key pitch:** 1u = **19.05 mm** (0.75"). Switch grid is **15u × 5u**.
- **Switch-area envelope:** 15u × 5u = **285.75 mm × 95.25 mm**. Target the
  standard GH60 outline (~**285 mm × 94.5–95 mm**) so the board drops into any
  GH60 case. **[STD]**
- **PCB thickness:** **1.6 mm** standard.
- **Switch mounting:** **hot-swap** — Kailh MX hot-swap sockets, one per switch
  position, on the **bottom** side. The switch footprint is the socket land
  pattern (two socket pads offset from the switch pin positions), not bare
  solder pads. Exact Kailh socket footprint is **[CONFIRM]**.
- **Switch orientation:** south-facing (LED/notch toward the front edge) so the
  per-key RGB LED sits in the switch's north opening and clears the socket.
  **[CONFIRM]**
- **Mounting holes:** GH60 case screw pattern (multiple M2 holes around the
  perimeter and interior). Exact coordinates are **[CONFIRM]** — derive from a
  GH60 reference outline; do not fabricate positions.
- **USB connector:** board-edge, centered on the **top edge**, USB **Type-C**
  on rev 3.0 (earlier revs were mini/micro-USB). **[CONFIRM]** for exact
  connector footprint/part.

---

## 3. Electrical architecture

### 3.1 Microcontroller  [QMK]
- **MCU:** `atmega32u4` (5 V, 16 MHz class, native USB).
- **Bootloader:** `atmel-dfu` (Atmel factory DFU). No separate USB-serial chip.
- **Clock:** ATmega32U4 native-USB designs require a stable clock; assume a
  **16 MHz external crystal** with two load caps unless told otherwise.
  **[CONFIRM]**
- **Decoupling / power:** standard ATmega32U4 USB reference wiring — per-VCC
  0.1 µF decoupling, `UCAP` 1 µF to ground, `AVCC` via ferrite/filter, `UVCC`
  from USB `VBUS` (bus-powered, 5 V). **[CONFIRM]**

### 3.2 USB
- **Type:** USB full-speed device, **bus-powered** from `VBUS` (5 V).
- **Data:** `D+`/`D-` to the ATmega32U4 `D+`/`D-` pins, 22 Ω series resistors
  typical, ESD protection on the data lines recommended. **[CONFIRM]**

### 3.3 Switch matrix  [QMK]
- **Dimensions:** **5 rows × 14 columns** (70 grid positions; this build
  populates **63** — the fixed arrow layout of §4).
- **Diode direction:** `COL2ROW` — i.e. each switch has a diode with its
  cathode toward the **row** line (current flows column → switch → diode →
  row). Use one diode per switch (1N4148 / SOD-123 or through-hole equivalent).
- **Row pins (5):** `F5, F4, F1, B3, B2`
- **Column pins (14):** `C7, F7, F6, F0, B0, B1, B4, D7, D6, D4, D5, D3, D2, B7`
- Every physical key = one hot-swap switch footprint at a matrix (row, col) node
  with its series diode. (Per §4, the row/col *assignment* per key is functional
  — any valid mapping — so these pins are the authoritative reference, not a
  hard requirement.)

### 3.4 Reset
- **Boot/reset:** hardware `RESET` line with a momentary **reset pushbutton**
  (on the back of the PCB). QMK bootmagic also allows entering the bootloader by
  holding a key (Space+B) at plug-in. **[QMK]** feature `bootmagic` is enabled.

### 3.5 Per-key RGB lighting  [QMK]
- **Driver:** one **IS31FL3733** LED-matrix controller (12×16 = 192 channels =
  up to 64 RGB LEDs), controlled over **I2C**. I2C address straps set to
  GND/GND (`IS31FL3733_I2C_ADDRESS_GND_GND`). **[QMK]**
- **LEDs:** one RGB LED per switch — **63** (one per key in §4), each LED's R/G/B
  wired to three IS31FL3733 current-sink channels in its CSx/SWy matrix.
  Exact LED part (e.g. a 4-pin RGB in a 3535/5050 package) is **[CONFIRM]**.
- **Bus/power:** IS31FL3733 on the ATmega32U4 I2C pins (`SCL`/`SDA`) with pull-ups
  and its own decoupling; LED power from the 5 V rail with adequate bulk
  capacitance. A hardware `SDB` (shutdown) tie/`IISET` current-set resistor per
  the IS31FL3733 datasheet. **[CONFIRM]** for exact passives.
- This replaces the DZ60 (solder) board's single-channel backlight + WS2812
  underglow; the DZ60RGB uses the IS31-driven per-key RGB matrix instead.

### 3.6 Enabled QMK features (informative)  [QMK]
`bootmagic`, `extrakey` (media/consumer keys), `mousekey`, `nkro` (N-key
rollover), `rgb_matrix` (per-key RGB). These are firmware capabilities; the PCB
must provide the I2C bus to the IS31FL3733, the per-key RGB LED matrix, and the
full switch matrix wiring to support them.

---

## 4. Physical key layout (single fixed "arrow" layout, 63 keys)

This build targets **one** concrete 60%-with-arrows layout (a DZ60
`LAYOUT_60_ansi`-with-arrow-cluster variant) — not the multi-layout superset.
Rows 0–2 are standard ANSI **[STD]**; rows 3–4 are the arrow layout **[user]**
specified below. No overlapping/alternate switch positions: every position is
populated exactly once.

Coordinates are in key units (u); origin top-left, +x right, +y down. A key at
`(x, y)` with width `w` has its **switch center** at
`((x + w/2)·19.05, (y + 0.5)·19.05)` mm. **[STD]** for the mm mapping.

Per-row keys as `name(x, w)` (all `y` = the row index; all `h` = 1u):

- **Row 0 (y=0) — 14 keys:** `` ` ``(0,1) 1(1,1) 2(2,1) 3(3,1) 4(4,1) 5(5,1)
  6(6,1) 7(7,1) 8(8,1) 9(9,1) 0(10,1) -(11,1) =(12,1) **Backspace(13, 2)**.
- **Row 1 (y=1) — 14 keys:** **Tab(0, 1.5)** Q(1.5,1) W(2.5,1) E(3.5,1) R(4.5,1)
  T(5.5,1) Y(6.5,1) U(7.5,1) I(8.5,1) O(9.5,1) P(10.5,1) [(11.5,1) ](12.5,1)
  **\\(13.5, 1.5)**.
- **Row 2 (y=2) — 13 keys:** **Caps(0, 1.75)** A(1.75,1) S(2.75,1) D(3.75,1)
  F(4.75,1) G(5.75,1) H(6.75,1) J(7.75,1) K(8.75,1) L(9.75,1) ;(10.75,1)
  '(11.75,1) **Enter(12.75, 2.25)**.
- **Row 3 (y=3) — 13 keys:** **LShift(0, 2.25)** Z(2.25,1) X(3.25,1) C(4.25,1)
  V(5.25,1) B(6.25,1) N(7.25,1) M(8.25,1) ,(9.25,1) .(10.25,1)
  **RShift-slash(11.25, 1.75)** **Up(13, 1)** **Del(14, 1)**.
- **Row 4 (y=4) — 9 keys:** **Ctrl(0, 1.25)** **Win(1.25, 1.25)**
  **Alt(2.5, 1.25)** **Space(3.75, 6.25)** **Fn(10, 1)** **Ctrl(11, 1)**
  **Left(12, 1)** **Down(13, 1)** **Right(14, 1)**.

Total: **63 keys**; extent width **15.00u**, height **5.00u** — consistent with
§2. (Each row sums to 15u.)

**The RShift-slash key** at `(11.25, 1.75)` is a single ordinary 1.75u switch.
Its "tap = `/`, hold = Shift, Shift+tap = `?`" behavior is a QMK **mod-tap**
(firmware only) — there is nothing special about it in hardware; place it like
any other key.

**Matrix assignment.** These are *physical* positions. The per-key (row, col)
assignment onto the 5 rows / 15 columns of §3.3 is left to the implementer (any
valid mapping); this spec does **not** require a specific key-to-matrix map.

---

## 5. Stabilizers  [STD]

PCB-mount (screw-in or clip-in) Cherry-style stabilizers. Add a 2-hole
stabilizer footprint, correctly spaced, centered on every key ≥ 2u:

| Key            | Width | Stabilizer |
|----------------|-------|------------|
| Backspace      | 2u    | 2u stab    |
| Left Shift     | 2.25u | 2u stab    |
| Enter (ANSI)   | 2.25u | 2u stab    |
| Spacebar       | 6.25u | 6.25u stab |

These are the only keys ≥ 2u in the §4 layout. The right-shift/slash key is
1.75u and needs **no** stabilizer. Stabilizer wire spacing follows the Cherry MX
standard for each size. **[STD]**

---

## 6. Layout: single, fixed

This build targets the **single fixed layout in §4** — no multi-layout
superset, no overlapping or alternate switch positions. Each of the 63 switch
positions is populated exactly once. (The physical DZ60 supports ~29 layout
variants on one PCB; that flexibility is intentionally out of scope here.)

---

## 7. Netlist / wiring rules (summary)

1. Each switch (hot-swap socket): one terminal to its **column** net, the other
   through its **diode** (cathode to **row**, per `COL2ROW`) to the **row** net.
2. Rows `F5,F4,F1,B3,B2` and columns
   `C7,F7,F6,F0,B0,B1,B4,D7,D6,D4,D5,D3,D2,B7` land on the corresponding
   ATmega32U4 GPIO. **[QMK]**
3. **Per-key RGB:** ATmega32U4 I2C (`SCL`/`SDA`, with pull-ups) → IS31FL3733;
   each key's RGB LED wired to three IS31FL3733 CSx/SWy channels; LED anodes/
   power on 5 V with bulk + per-LED decoupling. IS31 `SDB`/`IISET` per datasheet.
4. USB `VBUS`→5 V rail, `D+/D-`→MCU with series resistors, `GND` common.
5. Reset button across `RESET`↔`GND`. Crystal + load caps on `XTAL1/XTAL2`.

---

## 8. Acceptance criteria (what "done" means for the agent)

1. Schematic: ATmega32U4 correctly powered from USB, clocked, with reset; a
   matrix of the 63 switches (§4) each with a series diode in `COL2ROW`
   orientation, on 5 rows × 14 columns; one IS31FL3733 on I2C driving a per-key
   RGB LED (63 LEDs).
2. Board: 63 hot-swap switch footprints on a 19.05 mm grid matching the §4
   coordinates, a per-key RGB LED at each, stabilizer footprints per §5, USB-C
   on the top edge, GH60 outline and mounting holes (§2).
3. Electrical rules check (KiCad ERC) passes with no unconnected mandatory pins.
4. Design rules check (KiCad DRC) passes for the chosen fab constraints.
5. Any **[CONFIRM]** item that the agent had to decide (crystal value, VID, RGB
   LED part, Kailh hot-swap socket footprint, USB-C connector part, exact
   mounting-hole coordinates) is **reported explicitly** in its summary rather
   than silently chosen.

---

## 9. Known-good reference identity  [QMK]

```
keyboard_name : dztech/dz60rgb (v2)
processor     : atmega32u4
bootloader    : atmel-dfu
matrix        : 5 rows × 14 cols, COL2ROW
row_pins      : F5 F4 F1 B3 B2
col_pins      : C7 F7 F6 F0 B0 B1 B4 D7 D6 D4 D5 D3 D2 B7
rgb_matrix    : IS31FL3733 (I2C, addr GND/GND), per-key RGB, 63 LEDs
mounting      : Kailh MX hot-swap sockets
```

---

## Sources

- QMK firmware — `dztech/dz60rgb` v2 `keyboard.json` + `config.h` (authoritative
  MCU/matrix/pins/USB/RGB driver):
  https://github.com/qmk/qmk_firmware/tree/master/keyboards/dztech/dz60rgb
- KBDfans DZ60RGB hot-swap PCB (the referenced board / layout):
  https://kbdfans.com/products/dz60rgb-hot-swap-custom-keyboard-pcb
- Lumissil IS31FL3733 (RGB LED-matrix driver) datasheet — for the RGB subsystem.
- QMK firmware — DZ60 (solder) `keyboard.json`, for the earlier reference:
  https://github.com/qmk/qmk_firmware/tree/master/keyboards/dz60
- KBDfans DZ60 product pages (revisions, USB-C, layouts):
  https://kbdfans.com/products/dz60rgb-ansi-mechanical-keyboard-pcb ,
  https://mechanicalkeyboards.com/products/kbdfans-dz60-v3-60-mechanical-keyboard-pcb
- Drop DZ60 Type-C 60% PCB (rev 3.0, form factor):
  https://drop.com/buy/dz60-type-c-60-pcb-rev-3
- lugh.ch DZ60 build (PCB-mount stabs, ATmega32U4, reset, layout options):
  https://lugh.ch/building-the-dz60-mechanical-keyboard.html
- GH60 open-source PCB & 60% form-factor dimensions (~285 × 95 mm):
  https://github.com/komar007/gh60 , https://geekhack.org/index.php?topic=97669.0

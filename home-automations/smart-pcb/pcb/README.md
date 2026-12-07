# Rollo board (smart PCB)

The board every [smart PCB](..) product uses: the motor Rollo and the [valve head](../../diy-valve-head). It was designed for the Rollo, so its name and the sizes below come from there.

One board for the motor Rollo, lying on the sled in [`../../motor-rollo/rollo.scad`](../../motor-rollo/rollo.scad). It has an ESP32-H2 chip with a chip antenna, the charger, battery protection, motor driver and a 3.3 V regulator. The goal is the lowest cost at JLCPCB: every part comes from their library, Basic wherever one exists. The cell's spring-plate tab solders straight to it; the motor has two short wires to solder pads, and the cell's far end a plus lead.

**Status:** schematic in [`rollo_board.kicad_sch`](rollo_board.kicad_sch), layout in [`rollo_board.kicad_pcb`](rollo_board.kicad_pcb), fully routed. ERC and DRC are clean, with schematic parity. **Don't order it yet:** see the list at the end. Nothing built or tested on hardware. [`rollo_board.stl`](rollo_board.stl) is the board with its parts for the housings (see below).

## Size and where it sits

The board is **48.7 × 17 × 0.8 mm**, the size `rollo.scad` sets with `pcb_l` and `pcb_w` (`part="pcb_outline"` exports the outline). Its underside lies 5.4 mm above the tube's axis. Below, x runs from the antenna edge and y from the centre line, with +y the side away from the antenna (the sled's +Y).

| x (mm) | What is under the board | Parts allowed |
|---|---|---|
| 0–3.4 | Nose, outside the aluminium tube | USB-C 2 mm off-centre towards +y, sunk into a 9.24 × 6.7 mm notch in the board; antenna in the −y corner with no copper pour or vias around it |
| 3.4–44 | Coupler and motor, 0.6 mm below the board | **Top only:** at most 1.3 mm tall within ±7.5 mm, 2 mm within ±6.5 mm (the tube is higher in the middle). The USB-C stands 1.56 mm above the board and 0.8 mm below it, to x = 7.8 |
| 44–48.7 | Small bay behind the motor | Top as above. Bottom: only the motor's solder pads (J2) |

West of the ESP32-H2, R5/R6 (the 22 Ω USB resistors) sit next to the USB-C at x = 10.3, and the crystal Y1 with L1, C1 and C2 sits south-west of the chip (x ≈ 10, y −1 to −4), between the 3V3 via of pins 30/31 and the antenna line. That order (USB pins north-west, crystal south-west, antenna south) is the only one in which the chip's west pins fan out on two layers without crossings.

The status LEDs sit on top beside the red charge LED D1 (x = 34.1, y = +4.4): white D2 (0603) at x = 35.7, y = +4.7, and green D3 (0805) at x = 37.6, y = +4.7, so one light window over that spot shows all three. Their 100 Ω resistors R19 and R20 are below them. BOOT (SW1) is at x = 41.65.

The motor's rear face sits at x = 42.2. Two short wires from its tabs come through the window in the sled wall behind it into the bay and are soldered to J2's pads (M1, M2) on the board's underside at x = 45; swapping them reverses the motor, as does `ROLLO_REVERSE` in the firmware. The spring-plate tab (cell minus) lies on J3's big pad at the rear edge; the plus lead from the button plate goes to J4 beside it.

## Parts

All parts are JLCPCB/LCSC parts; the LCSC number is in each symbol's and footprint's `LCSC` field. **B** = Basic, **P** = Preferred (no setup fee either), **E** = Extended (one setup fee per part type per order).

| Block | Part | LCSC | Lib | Notes |
|---|---|---|---|---|
| MCU | ESP32-H2FH4 (QFN32) | C22470214 | E | Pinout from the datasheet v1.3, table 2-1 |
| Crystal | SX20Y032000B61T011, 32 MHz, 6 pF, 10 ppm, 2016 | C20623602 | E | 6.8 pF load caps (C1, C2), 24 nH in series on XTAL_P (L1, C74301, E) |
| RF match | 1.5 pF (C21, C22), 2.4 nH (L21) | C1552, C370211 | P, E | Start values from the Espressif guidelines; they need tuning |
| Antenna | Walsin RFECA3216060A1T, 3.1 × 1.6 × 0.6 mm | C127620 | E | $0.06 instead of $1.10 for the Johanson. R22 (0 Ω) from its second terminal to GND tunes it |
| Regulator | XC6206P332MR (SOT-23) | C5446 | B | 1 µA quiescent, 200 mA |
| Charger | TP4054 (SOT-23-5), 2.4 kΩ on PROG | C32574 | P | About 420 mA (I = 1000 V / R). Red LED (C2286, B) while charging |
| Protection | DW01A (Slkor), HJ8205 (SOT-23-6) | C42380662, C20069150 | E, P | `GND` is P−, `BATN` is the cell's minus. DW01A draws 0.7 µA |
| Motor driver | AD116 (SOT-23-6) | C7463412 | E | 1.1 A, 1.8–6 V, standby under 10 µA. $0.05 instead of $2 for the DRV8833 |
| USB-C | G-Switch GT-USB-7014C, mid-mount (sinks 1.6 mm) | C963373 | E | 5.1 kΩ on CC1/CC2, 22 Ω in D+/D−. Footprint drawn from the datasheet's recommended layout; the notch is part of the board outline |
| Button | TS-1088-AR02016, 3.9 × 3 × 2 mm | C720477 | B | BOOT (GPIO 9) |
| Status LEDs | White 0603 KT-0603W (D2), green 0805 KT-0805G (D3), 100 Ω each (R19, R20) | C2290, C2297, C25076 | B | Each from 3V3 through its resistor into a pin that pulls low to light it: D2 on GPIO 8, D3 on GPIO 9, which BOOT shares, so pressing BOOT lights D3 too. Neither pulls its pin down, so the strapping pull-ups still work, and off they draw nothing. About 2–5 mA each at 3.3 V (white and green need 2.6–3.1 V) |
| Passives | 0402 resistors and capacitors, 10 µF 0603 | C25744, C25741, C26083, C25882, C11702, C25076, C25905, C25092, C17168, C1525, C52923, C1576, C19702 | B (6.8 pF and 2.4 kΩ: P) | |
| Not assembled | J2 motor pads (underside), J3/J4 cell pads | | | Bare copper, soldered by hand |

**Silkscreen:** labels at everything soldered by hand: M1/M2 on the underside, BAT+/BAT−, and BOOT. Every part's reference designator is on the top silkscreen too, for soldering by hand: 0.8 mm text where it fits, 0.6–0.7 mm in the crowded spots (C2, C11, C16, D3, R12, R18, R19, R20, U2, U3, Y1), all with 0.15 mm strokes. R15's didn't fit after the status LEDs moved in. `production/place_silk_refs.py` placed them (run it with KiCad's Python); the minimum silk text height in the board setup is 0.6 mm for that. D2, D3, R19 and R20 have no silkscreen outlines (they would overlap D1, R15, Q1 and each other): their footprints are copies of KiCad's with the outline removed, `*_NoSilk` in `rollo_board.pretty`.

**3D models:** KiCad 10 ships no model for the ESP32-H2's QFN footprint, so the board uses the same-size QFN model. The antenna and the USB-C have simple block models in `rollo_board.3dshapes`: `.wrl` for the 3D viewer and `.step` boxes of the same shape for the STL export (written by hand, since KiCad's STL export only takes STEP).

**STL:** `rollo_board.stl` is the board with all parts, in mm, origin at the USB-C edge on the centre line: x along the board, +y the side away from the antenna, z = 0 the board's underside (top at 0.8). The USB-C reaches z = −0.8 and 2.36. Re-export it after changing the layout:

```bash
/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli pcb export stl --subst-models --user-origin 100x100mm -f -o rollo_board.stl rollo_board.kicad_pcb
```

**Setup fees:** 8 Extended part types (ESP32-H2, crystal, antenna, two inductors, DW01A, AD116, USB-C). Every other part is Basic or Preferred.

## Charging

The USB-C faces the wall through an opening in the sled's nose. When the blind is hung, the bracket is 1 mm from the nose, so no plug fits. To charge, lift the blind out of its brackets and pull the key with its hex rod out of the nose, then plug in. The sled stays in the tube.

## Pins

| GPIO | Net | |
|---|---|---|
| 10, 11 | AD116 AIN, BIN | As AIN1/AIN2 in `firmware/main/board.h`. 100 kΩ pull-downs keep the motor off during boot. Both low: off, both high: brake |
| 1 | Battery level | ADC1_CH0. The firmware doesn't read it yet |
| 9 | BOOT button and green status LED D3 | Strapping pin, 10 kΩ pull-up. The firmware pulls it low to light D3 and doesn't read BOOT meanwhile |
| 8 | White status LED D2 | Strapping pin with a 10 kΩ pull-up; high is needed for download mode. The LED hangs from 3V3, so it can't pull the pin down |
| 26, 27 | USB D−, D+ | |
| 0, 4, 23, 24 | Free | The AD116 has no sleep or fault pin. The firmware's sleep pin (GPIO 4) now drives nothing, which is harmless |

## Open before ordering

- **Keep the solder joints low.** The bay under J2 is 2.6 mm deep, and the cell pads on top have to stay within 1.3 mm of the board.
- **No reset or serial pads.** Flash and read logs over the USB-C. If the firmware ever disables USB, hold BOOT while connecting the battery to get into download mode.
- **The radio is the biggest risk.** The antenna's datasheet wants an 8 × 3 mm empty area at the board edge; here it gets about 4 × 4 mm, about 2.3 mm from the USB-C's shell legs, with only 3.4 mm of board outside the tube. Tune C21/L21/C22 and R22, or at least check the range, before building it in.
- **The AD116 has no current limit.** The DRV8833's 1 A limit is gone, and the AD116 only has thermal protection. The firmware runs the motor by time, so a stall at the end stop lasts until the timer runs out.
- **The XC6206 gives 200 mA.** That covers the H2 (its radio peaks well below that), but it is half what Espressif's generic guideline asks for. If the H2 browns out while transmitting, use a bigger LDO.
- **Check the USB-C footprint** against the GT-USB-7014C drawing (pad row 6.7–7.8 mm from the edge, legs at ±5.62 mm, 2.1 and 6.1 mm from the edge, notch 9.24 × 6.7 mm). The notch's inner corners come out rounded from the router (about 0.5 mm); the body clears that.
- **Check the pinouts against the datasheets** of the parts you get: TP4054 (1 CHRG, 2 GND, 3 BAT, 4 VCC, 5 PROG), HJ8205 (1 S1, 2 D, 3 S2, 4 G2, 5 D, 6 G1), AD116 (1 BOUT, 2 GND, 3 BIN, 4 AIN, 5 VCC, 6 AOUT), the crystal (pins 1 and 3 the crystal, 2 and 4 ground) and the antenna (pad 1 feed).
- **Review the routing in KiCad.** Hand-routed and locked: the USB-C fanout and D+/D− pair (D− crosses under D+ through two vias), CC1/CC2, VBUS, the west side of the ESP32-H2 with the crystal, the antenna line, and the motor outputs AO1/AO2, which run along the bottom and top edges on B.Cu so they don't cut the ground plane through the protection circuit. Freerouting 2.2.4 routed the rest; 12 extra vias stitch the top ground pour to the bottom plane. The bottom plane is still cut by several power traces, so check the ground return around U2/U3/Q1.
- **The crystal is close to the antenna line.** XTAL_P runs about 0.9 mm from the ANT trace between U1 and C21. Check the RF match and the crystal's frequency on the first boards.
- **Supply voltage:** the H2 wants 3.0–3.6 V. Below about 3.3 V on the cell the LDO's output drops under that, so the firmware should stop the motor and sleep before then.
- **Firmware:** read the battery level on GPIO 1.
- **The status LEDs run on little headroom.** White and green need 2.6–3.1 V, leaving 0.2–0.7 V across the 100 Ω resistors at 3.3 V, and less when the cell drops below about 3.4 V. Check they are bright enough at the lowest cell voltage the firmware allows; a smaller resistor (Basic 0402s go down to 22 Ω) makes them brighter.
- **Production files** for ordering the board and building it by hand are in [`production/`](production): Gerbers with the stencil layer, an LCSC parts list and a placement plan. Order it as 2 layers, 0.8 mm thick, smallest trace 0.15 mm, smallest hole 0.3 mm.

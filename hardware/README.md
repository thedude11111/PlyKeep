## Open recorder tray

[Print the full-size A4 sheet](tray.pdf) · [Editable SVG](tray.svg) · [Wiring and runtime](../docs/sidecar.html) · [Parts](../docs/parts.md)

This **184 × 196 mm tabletop tray** keeps the recorder, battery and USB joints together without modifying the chessboard. The cables lift out when you undo the ties. Both devices lift straight off, so remove them before moving the tray.

![Plan with the battery on the left, Pi on the right and two cable routes between them](tray.svg)

### Check the actual fit first

Print at **Actual size / 100%** on A4 portrait. Measure the 100 mm bar and both sides of the 25 mm square between line centres. If any measurement differs by more than 0.5 mm, check printer scaling. With the battery disconnected, try everything on paper.

| Device | Published outer dimensions | Placement |
| --- | --- | --- |
| [HOCO J102](https://hocotech.com/product/power/portable-chargers/power-banks/power-bank-j102-cool-figure-pd20w-qc3-0-10000mah/) or [J102A](https://hocotech.com/product/power/portable-chargers/power-banks/power-bank-j102a-cool-figure-pd20w-qc3-0-20000mah/) | 149 × 70 × 17 mm or 149 × 71 × 28 mm | Left, display up, USB-A end down |
| [Pi Zero 2 W in the official Zero Case](https://www.raspberrypi.com/products/raspberry-pi-zero-case/) | [78.8 × 37.17 × 15.07 mm](https://datasheets.raspberrypi.com/case/raspberry-pi-zero-case-with-gpio-mechanical-drawing.pdf) | Right, lid up, ports facing left |

The devices have 61 mm between them. Try both micro-USB plugs side by side. The [two socket centres](https://pip.raspberrypi.com/documents/RP-008358-DS) are only 12.6 mm apart. Check that both plugs seat fully without touching or levering a socket. Leave a loose power loop on the table below the tray. The plug locations and cable curves on the sheet are illustrative. If the leads resist the bends, leave them free.

### Make and use it

1. Use a 3 mm polycarbonate sheet with four non-slip feet at least 5 mm high, two soft reusable ties about 10 × 150 mm, and optional adhesive rubber stops. Allow space under the tray for the ties. Mark **A or B** on a straight section of the board lead and **C** on the power lead. Skip a pair if it falls under a plug, moulded boot or bend.
2. Remove all devices. Cut the outline with 6 mm corner radii. For each selected slot, the two 4 mm holes have centres 12 mm apart. Join them into a 4 × 16 mm opening and smooth the edges. A plastics shop can cut these from the paper plan. All dashed shapes are guides. The SVG includes text and placement marks, so use it as a hand template.
3. Place the stops on the tray, leaving space around buttons, vents, the microSD card and connectors. Pass each tie up one slot, over a straight cable and down the other slot. Close underneath. Allow slack by the Pi, avoid pinching the leads and keep the bank free of pressure. Check that moving the loose lead gently leaves the Pi plugs still.
4. Keep the tray **at least 1 m from the board** on a stable nonmetal surface. Follow the [DGT placement advice](https://www.digitalgametechnology.com/faq/home-use-e-boards/why-does-the-position-of-the-pieces-on-screen-not-match-with-the-actual-position-on-the-board). Connect the DGT cable through the [OTG adapter](https://www.raspberrypi.com/products/micro-usb-male-to-usb-a-female-cable/) to **USB** before supplying power through **PWR IN**. [Pi connection order](https://www.raspberrypi.com/documentation/computers/getting-started.html#raspberry-pi-zero-usb-devices)
5. Test a short game, then a full session including a long idle spell. Check connectors and temperature. Shut down the Pi before unplugging. Let the bank cool and recharge it separately on a nonflammable surface. Retire a damaged, swollen, leaking or overheating bank. [Power bank safety](https://www.productsafety.gov.au/consumers/be-safe-around-the-home/safely-use-batteries-and-technology/power-banks-guide)

The SVG and one-page PDF agree on the footprints, six optional slots, twelve drill centres and both scale marks. Physical fit, cable retention, cooling, runtime and sensor performance remain untested. Check the exact devices before cutting.

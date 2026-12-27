## Parts for portable recording

### Android phone

Start with the board, an Android phone that supports USB host mode and a data cable. A phone can run the recorder without powering every accessory. Check [USB permission, recording and battery use](android.md) with the hardware you intend to use.

### Optional Pi recorder

The [Pi setup guide](pi.md) covers a separate recorder that can stay at the table. This design still needs physical verification. Check what you have before buying parts.

| Part | What to check |
| --- | --- |
| Raspberry Pi Zero 2 W | Use a compatible case. The optional indicator and button need headers and lid clearance. |
| microSD card and reader | Use a reliable card with space for the OS, games, snapshots and updates. Start with a blank card. |
| Board cable | The Zero needs a USB host adapter on its **USB** socket. Use a data lead that fits the board. |
| Power supply | Start with the [recommended mains supply](https://www.raspberrypi.com/products/micro-usb-power-supply/) on **PWR IN**. See the [Zero 2 W specifications](https://www.raspberrypi.com/products/raspberry-pi-zero-2-w/). |
| Portable power | Check continuous output at the required voltage under load, idle cutoff and battery reserve. Use a compatible, undamaged supply and follow the manufacturer's safety instructions. |
| Wi-Fi | Configure a trusted 2.4 GHz network to retrieve games. Local capture can continue offline. |

### Power and placement

Connect the board before starting the Pi. Keep the equipment beside the chessboard and provide slack at the plugs. The [tray template](../hardware/README.md) gives dimensions for one reference case and bank. Measure your parts separately. A Pi 3B+ needs a different case and can take a USB-A lead directly.

Use the [runtime worksheet](sidecar.html#runtime) and the [bench sheet](bench.html) to test a long idle interval, recording, battery reserve and clean shutdown. Treat an estimate as a planning aid. Save a backup away from the recorder before relying on a new setup.

### Optional extras

- For a visible recording light, see the [indicator instructions](../deploy/indicator/README.md).
- For a clock and shutdown button, see [offline controls](offline-controls.md).

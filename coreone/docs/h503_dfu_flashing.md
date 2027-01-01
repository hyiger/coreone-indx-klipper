# H503 extension board — legacy USB DFU investigation

> **Unverified procedure for the original port. Stop before any write.**
> On a Core One with INDX, leave the extension board on Prusa's firmware.
> Use the [INDX installation guide](INSTALL.md) for the main board.

## Before considering recovery

The original experiment used the H503's ROM USB DFU interface. Detecting that interface
does not verify the H503 product state or prove that the factory image can be restored.
A generic RDP level is insufficient for this check.

Follow the [H503 safety requirements](OWNERS_GUIDE.md#h503-safety). **Stop if the board's
Open product state is unconfirmed or you lack a verified, restorable factory backup.**
The project's product-state check uses an SWD probe. This USB-only procedure has no
equivalent verified check, so it cannot be used to authorize a write.

The `usb` and `autoboot` images overwrite the factory bootloader. Reloading the application
alone cannot restore it. See [return to stock](OWNERS_GUIDE.md#4-return-to-stock-prusa-firmware)
for the distinction between the bootloader and the application.

## Hardware notes from the original investigation

These notes refer to the MK4-xBuddyExtension rev06 schematic, sheets 1, 3, 4 and 8.

- The extension is powered ONLY from the main board: J5 `PWR_VIN` 24V → TPS1663
  eFuse → AP63200 buck → 5V → TLV740 LDO → 3V3. **USB-C J13 cannot power it**
  (the USB sheet only *sources* VBUS out via an EN/OC switch = the `usb_power` reg).
- `TP1` = BOOT0 with a 10k pulldown (R5). BOOT0 is sampled **only at reset/power-on**.
- J9 pad 1 is the 3.3 V reference. The nearby ground pads make an accidental short possible.
- D16 indicates the 3.3 V rail.
- The ROM bootloader resides in system memory, separate from the factory bootloader in flash.

The schematic identifies these signals. Physical placement of the test points is unverified.

| TP | net | | TP | net |
|---|---|---|---|---|
| TP1 | BOOT0 | | TP2 | nRESET |
| TP23 | V_5V | | TP3 | SWCLK |
| TP24 | V_3V3 | | TP4 | SWDIO |

## What the experiment established

The original setup used the main board's PG2 output to control extension-board power.
Restarting the main board can interrupt that power. The ROM device was identified by USB
ID `0483:df11`. Enumeration alone tells you neither which firmware is in flash nor whether
the device can be recovered. The earlier assumptions about repeatable updates and guaranteed
recovery have not been verified.

# Your filaments and spools

The printer knows which material is in each tool, and that's all it needs. Everything on this page is
optional except the [last part](#when-a-print-stops-because-of-its-filament), which says what to do
when a print stops because of its filament.

- [Loading filament](#loading-filament)
- [Choose your own spools: Filament DB](#choose-your-own-spools-filament-db)
- [Scan a spool: NFC reader](#scan-a-spool-nfc-reader)
- [When a print stops because of its filament](#when-a-print-stops-because-of-its-filament)

The commands on this page are typed into a
[command window](INSTALL_SSH.md#opening-a-command-window) connected to the Raspberry Pi.

## Loading filament

1. Push the filament into an empty tool until it stops. The printer asks what it is, on its own
   screen, in Dockside, and in Mainsail.
2. Choose the material. The printer picks up the tool, heats it, and asks you to push the filament
   up to the drive gears.
3. Watch the nozzle, then answer whether filament came out in the right color. If it didn't, push the
   filament in further and press **Feed again**.

Your answer to the last question matters. The sensor in the tool sees that filament is there, but
not whether it reaches the nozzle.

If you start something else before you answer the first question, such as a print or loading
another tool, the printer asks again when that's done. **Not now** makes it stop asking.

## Choose your own spools: Filament DB

[Filament DB](https://github.com/hyiger/filament-db) keeps track of your filaments and spools. With
it, the printer also asks for the brand and the color, and each tool shows the spool that's in it:

<img src="pictures/screen-vendor.png" alt="What brand is the PLA?" width="380">

Filament DB is already on the Raspberry Pi if you used the card image, but it's switched off. It
stores its data in your own database (MongoDB Atlas). It answers only on the Raspberry Pi, not on
your home network. Dockside has a **Filament DB** page for it.

### Switch it on

You need the **connection string** of your database, which starts with `mongodb+srv://`. In Atlas,
allow your home network's address under **Network Access** if you haven't yet. Then run:

    ~/klipper/coreone/host/filament-db.sh on

Paste the connection string when it asks. It isn't shown, and it's stored where only your account can
read it. The first start downloads Filament DB, about 70 MB.

The other commands start the same way, with `~/klipper/coreone/host/`:

| Command | What it does |
|---|---|
| `filament-db.sh state` | Says whether Filament DB is running |
| `filament-db.sh off` | Switches it off and keeps the connection string |
| `filament-db.sh connect` | Asks for another connection string |
| `filament-db.sh forget` | Switches it off and deletes the connection string |

After you change the connection string, no filaments are shown until Filament DB has restarted with
the new one. If that takes longer than two minutes, switch it off and on.

*If you didn't use the card image*, install it once, and restart Moonraker while the printer is idle:

    sudo ~/klipper/coreone/host/filament-db.sh install
    sudo systemctl restart moonraker

### Subtract what a print used

The printer can record each print in Filament DB, which subtracts the filament from your spools. This
is off until you switch it on, on Dockside's Filament DB page.

- **What's recorded:** the grams each tool fed, including purges, when a print finishes or is
  canceled. The amount is calculated from the length of filament, so weigh a spool now and then to
  correct it.
- **Which tools count:** only tools whose spool you picked from Filament DB or scanned. If you change
  a tool's spool during a print, that tool is left out. A spool that runs out is recorded with what
  it fed if you cancel the print instead of loading new filament, or if a backup tool takes over.
  With a backup tool, leave the empty tool alone until the print is over: if you push new filament
  into it sooner, that tool is left out.
- **Which prints count:** only prints that started while recording was on.
- **To undo it:** delete the record in Filament DB. The grams go back to the spool.

The printer never adds spools or filaments to Filament DB.

If Filament DB doesn't answer at the end of a print, the record waits for up to a week and is sent
when it does. It only goes to the database that was connected when the print started. If the printer
can't tell whether a record arrived, it doesn't send it twice. It tells you to check the weights of
the spools instead.

### Who can change it

Any device that can control the printer can also switch Filament DB on or off, change the connection
string, and switch recording. By default, that's every device on your home network. Nobody can read
the connection string back from the printer. Dockside's view-only page (`/dockside/look`) offers none
of this.

If you run Moonraker with `-v`, it writes every request to `moonraker.log`, and a connection string
sent from Dockside would end up there. Dockside refuses to send one in that case. Use
`filament-db.sh connect` instead.

*If you run Filament DB yourself* and start the bridge with `--url`: after you change
`connection.env`, restart Filament DB first and then the bridge.

## Scan a spool: NFC reader

Some spools have an [OpenPrintTag](https://openprinttag.org), a sticker with a chip that says which
filament it is. With an NFC reader on the Raspberry Pi, you hold the spool to the reader instead of
choosing the material, brand, and color.

**What to buy:** the **ACS ACR1552U** USB reader. No other reader is supported, and many cheap ones
can't read this kind of tag (NFC-V, or ISO 15693) at all.

**Spools without a tag:** the desktop version of Filament DB can write one to a blank **ICODE SLIX2**
sticker, using the same reader. The printer itself never writes to a tag.

### Set it up

1. Plug the reader into a USB port of the Raspberry Pi. Put it where you can hold a spool to it, and
   don't leave a spool lying on it.
2. Install it. This downloads about 170 kB:

       sudo ~/klipper/coreone/host/nfc-reader.sh install

3. Test it. Run this and hold a spool to the reader. It shows what's on the tag, and the printer does
   nothing. Press Ctrl-C to stop.

       ~/klipper/coreone/host/nfc-reader.sh test

*If you didn't use the card image*, also run `sudo ~/klipper/coreone/host/filament-db.sh install`.
Filament DB itself can stay switched off.

To remove the reader later, run `sudo ~/klipper/coreone/host/nfc-reader.sh remove`.

### Use it

1. Push the filament into an empty tool. The printer asks what it is:

   <img src="pictures/screen-offer-reader.png" alt="Hold the spool to the reader, or choose the material" width="380">

2. Hold the tag to the reader for about two seconds.
3. The printer shows the filament. If it's right, press **Load**. Nothing moves or heats up before
   that.

   <img src="pictures/screen-scanned.png" alt="The scanned filament, with the button Load" width="380">

| What it says | What it means |
|---|---|
| "This spool isn't in the inventory." | Filament DB doesn't have this spool, or is switched off. You can still load it. The tool gets the material, brand, and color from the tag, but prints won't be subtracted from a spool |
| "No settings for PCTG" (or another material) | Choose the material whose temperatures fit. The tool still gets the scanned spool |
| "That spool is already in tool 5." | The printer has this spool noted for another tool |
| "The printer couldn't read the tag." | Take the spool away, then hold it to the reader again, closer and without moving it |
| "That isn't an OpenPrintTag" | Choose the filament by hand |
| Nothing | The printer only takes a scan while it's asking. If the spool was already on the reader when you plugged the reader in, take it away and hold it there again. `nfc-reader.sh test` says whether the reader is found |

If you push filament into two tools, the scan is for the tool that the question names. Wait until the
printer shows the filament before you go on to the next tool.

Each spool needs its own tag number. If two spools in Filament DB have the same one, the printer
loads the filament but doesn't pick a spool, so the print isn't recorded on either.

## When a print stops because of its filament

Three short beeps mean that a print has stopped and needs you.

### The filament ran out

The printer unloads what's left and asks for new filament. Follow the questions, and the print goes
on. If you set a backup for this tool, the printer switches to the backup and keeps printing.

To set a backup, load the same filament into a tool that the file doesn't use. Open the file in
Dockside, tap the tool that might run out, and under **If T0 runs out** choose the backup. It counts for
that print only. If the backup is empty when it's needed, or loaded with a different material, the
printer asks for new filament instead.

### "Tool 7's filament is stuck"

<img src="pictures/screen-stuck.png" alt="Tool 7's filament is stuck" width="380">

The extruder is pulling hard, but the filament hardly moves. **Turn the spool by hand:**

- **It doesn't turn freely:** the filament is caught on the spool or in the tube. Free it, close the
  message, and resume the print.
- **It turns freely:** the nozzle is probably partly clogged, and the print will soon stop again.
  Cancel it, then run a cold pull (**Care** > **Maintenance** > **Cold pull** in Dockside).

### "Tool 7 isn't feeding"

<img src="pictures/screen-no-filament.png" alt="Tool 7 isn't feeding" width="380">

The extruder turns, but no filament comes out. It may have snapped, been ground down by the gears, or
never reached them. Press **Load again**. If the end of the filament is chewed up, trim it first.

### Switch these two checks on

Both use the load cell in the head, and **both are off after the installation** because they've only
been used with a few filaments. To switch them on, open `printer.cfg` in Mainsail (**Machine**) and add
this below the lines that start with `[include`:

    [indx_stuck_filament]
    enable: True

[INDX.md](INDX.md#stuck-filament) describes how they work and how to check that the limits suit your
filaments.

# Two SeismoVerse PCs: why nothing arrived, and the fix (2.6.0) - plus recording sample rates

Date: 2026-12-06. Built on local branch `release/data-server-2.4.0`, not pushed.

## What the user saw

With 2.5.0 on two PCs: "it is connecting but not showing the IP addresses; it shows the packets
being sent, but no packets are received on the second PC" (screenshot of the second PC).

## What was found (read-only: this PC's log, settings and network; the second PC's screenshot)

| # | Finding | Effect |
|---|---------|--------|
| 1 | This PC (192.168.1.102 on Wi-Fi, VPN 10.8.0.137) had **192.168.1.1:1567** as its only "Send to a computer". 192.168.1.1 is this PC's **default gateway - the Wi-Fi router**, not the second PC. | Every block went to the router and was dropped. Block Tx counted them as sent. |
| 2 | The second PC's log: "GCF server off ... **GCF receiver off**"; its Sources list has no "Receive :1567" row. | Its port 1567 was closed: nothing there would have taken the data either. |
| 3 | This PC's log: "GCF server housekeeping failed" **every second** since the morning (`struct.error: 'i' format requires -2147483648 <= number <= 2147483647` in gcf.encode_block). One channel's samples / steps did not fit 32 bits. | The failure repeated every second (the piece was never dropped), no status blocks went out, and the 5 MB logs rotated every ~2 hours (earlier events lost). |
| 4 | Found while testing the fix: on Windows, a UDP datagram to a port where nothing listens makes Windows report "connection reset" on the next receive, and Python's proactor loop then **stops reading that socket for good** (reproduced: 0 of 3 datagrams received afterwards). | A GCF server stops hearing requests, a receiver stops getting data, after one datagram to a closed port (a PC with Receive off). Also hit the GCF instrument link until its 60 s restart. |
| 5 | Nothing showed which SeismoVerse PCs exist or their addresses; the user had to know the other PC's IP. | The router's address was typed instead. |

## What 2.6.0 changes

1. **Find SeismoVerse PCs** (Send and Receive tabs): every running SeismoVerse answers on UDP
   **15670** (also with Send and Receive off; never the GCF port, so the earlier viewer on the same
   PC is not disturbed). The list shows address, computer name, Send / Receive on or off,
   stations; **Send to this PC** / **Ask this PC for its data** adds it with the right port.
2. **The other PC is asked**: if its Receive (or Send) is off, it shows "SeismoVerse on PC-1
   (192.168.1.102) wants to send all its data to this PC. Receive it?" - **Yes** switches it on.
   Nothing is switched on without that Yes; a No is not asked again for 30 minutes.
3. **Wrong addresses are refused** with the reason: this PC, its router (192.168.1.1), a network
   address. A router already in the list shows "this is the ROUTER - select it and click Remove".
4. **Each computer in the Send list is checked** every 15 s: "SeismoVerse on PC-2 - receives",
   "... - its Receive is OFF", "no SeismoVerse answers here".
5. **Blocks that do not fit GCF are skipped** (noted once per channel); one channel can no longer
   stop the others or the status blocks; errors are logged at most once a minute.
6. **UDP sockets never go deaf**: SIO_UDP_CONNRESET / SIO_UDP_NETRESET switched off on every UDP
   socket (GCF server, receiver, find port, GCF instrument link).
7. This PC's addresses are read from Windows (adapters, masks, routers): the local network's
   address is shown first, the VPN's after it.

## Recording sample rates

The earlier viewer's user guide (installed on this PC; read only, nothing decompiled - project rule
and licence) shows what it offers when recording: **Auto Record for High Sample Rates / Low
Sample Rates / Status streams**, with the limit set by **"Sample Rates >="** (its example: 20 sps),
a file length per group, and a stream list sorted by SPS. It does **not** resample: each stream
is recorded at the rate the instrument sends; the rates themselves are set in the digitiser.

SeismoVerse 2.6.0, Recordings > New recording > **Sample rates**:

* **All sample rates** (as before).
* **High sample rates: from N sps** (default 20) - e.g. the 200 sps channels.
* **Low sample rates: below N sps** - e.g. the 5 sps channels.
* **Only these sample rates** - one box per rate the channels have now (e.g. 200, 100, 5 sps).

With "All channels" the recording keeps the choice, also for channels that appear later, and
across restarts. With "Only the channels ticked below" the choice ticks the channels of those
rates. The channel list shows each channel's rate. Files stay byte-for-byte what the instrument
sent.

Not done: a separate file length for low-rate channels (the earlier viewer's per-group
"granularity", e.g. 4-hour files for 5 sps). The export and the viewers' history read recording
files of at most one hour, so longer files need changes there first. Changing the instrument's
own sample rates is not done either: SeismoVerse never sends commands to instruments.

## How to use it

1. Install `build\dist\SeismoVerseSetup.exe` (2.6.0) on **both** PCs.
2. PC 1: Data server > Send: the old 192.168.1.1 line says "this is the ROUTER": select it and
   click **Remove**. Click **Find SeismoVerse PCs**, select the second PC, **Send to this PC**.
3. PC 2: click **Yes** on the question that appears.
4. PC 2's status bar shows **Receive :1567 - 1 computer**; its channels appear in Channels.

# Two SeismoVerse PCs through the Data server (2.5.0)

Date: 2026-12-01 (night). Built on local branch `release/data-server-2.4.0`, not pushed.

## What the user asked

"I don't want to connect SeismoVerse with Scream on another PC. The motto is the Scream
network control and my server connection: connect two SeismoVerse on two PCs, with the same
features as in Scream, through the My Server function that is already in SeismoVerse."

2.4.0 made the sending side (Data server, GCF over UDP) speak the protocol properly, but there
was **no receiving side**: a SeismoVerse PC could send, yet no SeismoVerse PC could accept data
pushed to it. Adding PC 2 to PC 1's "Send to a computer" list sent the data to a port nobody
listened on. (Add source with PC 1's IP:1567 worked only by switching to PC 1's SeedLink server.)

## What it is now

The Data server window works like the earlier viewer's Network Control:

| Earlier viewer | SeismoVerse 2.5.0 |
|----------------|-------------------|
| My Server page | Data server > **Send - GCF over UDP** (as in 2.4.0) |
| My Client page, "Receive UDP data" | Data server > **Receive - GCF over UDP**: tick **Receive data from other computers** |
| My Client, Add UDP Server + GCFPING / GCFSEND:B | Receive > **Ask a computer for its data** (Add / Edit / Remove) |
| My Server, push client | Send > **Send to a computer** (PC 2 just receives) |
| One UDP port for server and client | Send and Receive share port 1567 (one socket) |

## How it works

```
PC 1 (instruments)                                   PC 2
Data server > Send: on, port 1567                    Data server > Receive: on, port 1567

 push: PC 1 lists PC 2 in "Send to a computer"
   every GCF block, numbered (v45 trailer) ------>   GcfReceiver on UDP 1567
                                                      -> channel name from the datagram
 pull: PC 2 lists PC 1 in "Ask a computer..."         -> miniSEED records -> DataHub
   <------ GCFPING, GCFSEND:B (every 20 s)            -> Channels, viewers, recording,
   GCFACKN, then every block ------------------->        PC 2's own servers
   <------ GCFSTOP (x2) when removed / switched off
```

* **Names.** Every datagram's source name now carries the channel's own SEED name:
  `KAND-HN0JZ0/KA.KAND.0J.HNZ/SeismoVerse`. PC 2 shows KA.KAND.0J.HNZ, not XX.KAND.... The site
  names come from PC 1's status blocks. Other GCF senders (a digitiser, the earlier viewer's
  server) are named from the GCF ids (network XX).
* **Samples.** Unchanged (checked sample by sample in the tests). Each channel goes out in
  blocks of up to 2 s starting on whole seconds; up to 1 s at the very start of a stream (or after
  a gap) is not sent.
* **Push and pull together.** Every block is used once (same channel and start time).
* **No loops, no doubles.** A channel PC 2 already gets from its own instrument is not taken from
  the network, so two PCs that send to each other do not send every channel back and forth.
* **One port.** When Send and Receive use the same port, the GCF server answers the requests and
  hands the data and answers to the receiver. When only Receive is on, a computer asking this PC
  for data gets GCFNOSV ("this PC does not send").
* **Why nothing arrives - shown, not guessed.** Data that arrive while Receive is off are noted in
  the Send tab's Control pane. A computer asked for data shows its state: asking, answered -
  waiting for data, receiving, refused (its Send is off), no answer, answered but sends no data.
* **Where it shows.** Receive tab (Computers table: Computer, How, State, Stations, Channels,
  Blocks, Last data; Control), a Sources row **Receive :1567** with one child per computer, a
  status bar field **Receive :1567 - N computers**.
* **Firewall.** The installer's rule allows SeismoVerse.exe inbound for every protocol, so UDP 1567
  can come in on PC 2. Nothing new to set up.

## Limits

* GCF over UDP cannot send lost datagrams again. A PC that must catch up after an outage reads
  PC 1's SeedLink server instead (Add source, PC 1's IP:18000) - or waits for phase 2 (gap
  recovery over TCP, not built).
* Data arrive in counts. Physical units need the instrument's StationXML on PC 2 as well.
* Not tried between two real PCs yet: the tests run two engines on this PC (loopback).

## How to try it

1. Install `build\dist\SeismoVerseSetup.exe` (2.5.0) on both PCs.
2. PC 1 (192.168.0.199): Data server > Send: tick **Send all data to other computers on the
   network (GCF over UDP)**, Apply.
3. PC 2: Data server > Receive: tick **Receive data from other computers (GCF over UDP)**, Apply.
4. Either PC 1: Send > Send to a computer: PC 2's IP > Add, or PC 2: Receive > Ask a computer for
   its data: 192.168.0.199 > Add.
5. PC 2's Receive tab shows PC 1 as **receiving**; its channels appear in Channels.

## Code

* `core/gcf_receiver.py` (new): GcfReceiver (own socket or `attach` to the GCF server), asked
  computers (`set_servers`, refresh every 20 s, GCFSTOP x2), names (`seed_name`, status blocks,
  `default_name`), own-source check, status for the window.
* `core/gcf_server.py`: `source_name` with the SEED name; non-request datagrams go to
  `self.receiver`, or a Control note when nothing receives; requests only from short datagrams.
* `core/engine.py`: config `gcf_client`, `_open_receiver` / `_close_receiver` (closed before the
  server changes, so a shared socket is never left behind), status `gcf_client`, retries.
* `ui/server_window.py`: Receive tab; `ui/sources_panel.py`: Receive row; `ui/main_window.py`:
  status bar field.
* Tests: `tests/test_gcf_receiver.py` (8: names, push, pull + stop, states, one port, own channels,
  notes, two engines), `tests/test_ui_shell.py` (Receive tab, Sources row, status bar).

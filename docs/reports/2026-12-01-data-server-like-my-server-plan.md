# Data server vs the earlier viewer's "My Server" - what fails, how it works, plan (2026-12-01)

Asked: some features of the Data server ("My Server" in the earlier viewer) do not work; check
where, explain how it should work, compare every network feature of the earlier viewer (UDP and
the rest) and give a plan. Use REA on the earlier viewer if needed. Nothing changed, nothing
pushed.

How it was checked: this program's code and logs; a run of SeismoVerse's GCF server on a
loopback test port with made-up data (no instrument contacted); real instrument datagrams
already in tests/data/fortimus_udp.bin; the earlier viewer's own documentation installed on this
PC (Users Guide MAN-SWA-0001 issue M, help pages My_Server, My_Client, Network_Control_Window,
Block_Transfer_and_BRP, Stream_Buffer) and the maker's public DM24 MkIII and DCM manuals
(protocol chapter). The earlier viewer's program was not decompiled or opened with REA: the
project's standing rule and its licence (see memory.md, 2026-11-23), and it was not needed -
the maker publishes the protocol. The one detail still unknown (below, 3.4) can be captured
black-box.

## 1. What does not work today, and why

| # | Problem | Seen where | Effect |
|---|---|---|---|
| 1 | **The GCF server was never switched on.** Every status line since 23 Nov says "GCF server off"; two computers were added by hand (192.168.1.103, 192.168.0.113 - this PC is 192.168.0.199) but "Send all data ... (GCF over UDP)" was never ticked | %LOCALAPPDATA%\SeisZone\logs\seismoverse.log | those computers never got a single block. The window lets you add computers while the server is off and only says "waiting" in the list |
| 2 | **Packets are not in the earlier viewer's format.** SeismoVerse sends a bare GCF block (e.g. 424 bytes). The earlier viewer's servers and the instruments send the block followed by the Scream protocol trailer: version byte, block number, source name (Fortimus: 1024 + 65 = 1089 bytes, version 45) | loopback test; fortimus_udp.bin | a real earlier-viewer client cannot number the blocks; at best it shows data without gap detection, at worst it ignores the packets. Never tested with the earlier viewer as receiver (memory.md) |
| 3 | **GCFSEND is not acknowledged**, and replies have no closing zero byte (the protocol uses zero-terminated text: `GCFACKN\0`). GCFNOSV is used for "too many clients" instead of "server shutting down" | loopback test; maker's manual | the earlier viewer's Control pane shows no GCFACKN after GCFSEND:B |
| 4 | **No gap recovery.** The earlier viewer, on a missing block number, opens a TCP connection to the same port (1567) and asks for the missing blocks. SeismoVerse has no TCP listener there and no GCF history | Users Guide 7.4; code | data lost on the network stays lost (only SeedLink clients get backfill today) |
| 5 | **Broadcast addresses fail.** Typing 255.255.255.255 or 192.168.0.255 is accepted, but Windows refuses the send (WinError 10013: the socket was not opened for broadcast); only a debug log line | test on this PC | nothing is sent |
| 6 | **No multicast** (sending to a group, or answering the earlier viewer's automatic search on 239.193.15.67) | code | the earlier viewer's "Auto-detect instruments" never finds SeismoVerse |
| 7 | **SeismoVerse as a receiver**: it can only pull. It cannot receive data that another server pushes to it, cannot join a multicast group and cannot recover GCF gaps | code | a server set to "push" to this PC is not received |

## 2. The earlier viewer's network features, side by side

Network Control window = My Server + My Client + Server Buffer; one port for everything ("Port
used for all network communications", default 1567, UDP and TCP).

| Earlier viewer | What it does | SeismoVerse today | Plan |
|---|---|---|---|
| My Server: Transmit data from local Com Ports | re-sends serial data | no serial ports | not needed |
| My Server: Transmit data from Network | re-sends data received over the network | sends everything it receives (all sources) | keep |
| sps transmitted block limit (0 = status only) | leaves out higher rates | "Channels up to" | add "0 = status only" |
| Allow remote control access | terminal / configuration of digitisers through the server | - | **not planned** (security; SeismoVerse has no terminal) |
| Clients list: pull clients (GCFSEND, time-out counts down) | removed when the time-out runs out | yes (180 s; the earlier viewer refreshes every 2 min) | show a Time-out column like it (pull: seconds left, push: "None") |
| Clients list: push clients (Add / Edit / Delete) | sends without being asked | Add / Remove | add Edit |
| push to broadcast 255.255.255.255 or a subnet (x.x.x.255) | all computers on the network | fails (problem 5) | open the socket for broadcast |
| push to a multicast group (239.x) | all members of the group | no | phase 3 |
| push to 127.0.0.1 / 127.0.0.255 | another program on this PC (other port) | 127.0.0.1 works | keep |
| Block Tx pane | every block sent: time, stream, client, number | totals only | add a Block Tx list (last 500) |
| Control pane | events | yes | keep |
| Server Buffer (disk; days / weeks / years or MiB / GiB / TiB) | history for client backfill | SeedLink only ("Keep on disk", days) | the same buffer serves GCF recovery (phase 2) |
| Gap recovery (TCP, same port) | a client fetches missing blocks | no (problem 4) | phase 2 |
| My Client: Receive UDP data (push to me) | listens on the port | no | phase 4 |
| My Client: Add UDP Server + GCFPING / GCFSEND:B / GCFSTOP | pull | yes (Add source, IP:1567) | keep |
| My Client: Add TCP Server (raw / BRP, e.g. port 10001 / 10002) | serial-to-network boxes, 6TD | yes ("GCF over TCP") | keep |
| My Client: multicast server (Connect / Disconnect, GCFSEND to the group) | EAM, NAM, Affinity on the local network | no | phase 4 |
| My Client: Detect servers (DHCP snooping) | finds the maker's devices by MAC | no | not planned (needs packet capture / admin) |
| My Client: Purge backfill | cancels a large recovery | - | with phase 4 |

SeedLink (TCP 18000) stays the recommended way between SeismoVerse PCs and for SeisComP, Swarm,
ObsPy: it already works, with backfill and the disk buffer.

## 3. The protocol (what a compatible server must do)

### 3.1 Text commands (UDP, one per datagram, zero-terminated)

| Client sends | Server answers | Meaning |
|---|---|---|
| `GCFPING\0` | `GCFACKN\0` | are you there |
| `GCFSEND:B\0` (`GCFSEND\0` = B) | `GCFACKN\0`, then data | send me everything, big-endian; repeated every 2 minutes as keep-alive |
| `GCFSEND:L\0` | `GCFACKN\0`, then data | little-endian (rare; may be refused) |
| `GCFSTOP\0` | `GCFACKN\0` | stop; the client repeats it until acknowledged |
| - | `GCFNOSV\0` | the server is shutting down (sent to all clients) |

Sources: DM24 MkIII manual 8.2.1, DCM manual 3, Users Guide 4.3.2. The instruments answer
without the zero byte; the earlier viewer with it - send it (it is harmless either way).

### 3.2 Data packets (UDP; one GCF block per datagram)

* Version 40 (maker's manual 8.2.2.2): GCF block in 1024 bytes, then 1 byte version 40, 1 byte
  byte order (1 = big), 2 bytes block number, 1 byte name length, 48 bytes source name
  (zero-padded) = 1077 bytes.
* Version 45 (what the user's Fortimus units send, from real datagrams): GCF block in 1024 bytes,
  then 0x2d (45), 3 bytes block number (big-endian, +1 per packet, one counter for all streams
  of the server), 1 byte name length, the name (e.g. "A46D-ACC/Ainstrument/FMUS-A46D"), 0x00,
  filler to 65 bytes = 1089 bytes. The earlier viewer logs these as "v45".
* Version 31 (older): 1024 + version 31, name length, 32-byte name, 2-byte number, byte order.

### 3.3 Gap recovery (TCP, same port as UDP)

Maker's manual 8.2.3: the client opens TCP to the server's port and sends one-byte commands:
`0xFE` -> the oldest block number held (2 bytes); `0xFF` + 2-byte number -> that block in the
packet format above, or `FF FF FF FF` when it is gone; `0xFC` -> version string (length byte +
text); `0xF9` -> "send everything over this TCP connection from now on" (for networks where UDP
is blocked).

### 3.4 Still unknown

The bytes of the version-45 requests (the earlier viewer logs "Request oldest v45" / "Request
block N" with 3-byte numbers). Two clean ways to learn them, no decompiling: (a) a test server on
this PC sends version-45 packets with a block left out on purpose; the earlier viewer, pulling
from it, connects over TCP and its request bytes are logged (needs the earlier viewer started on
this PC - it then also pulls from its 36 instruments as usual; or run it on the second PC);
(b) ask the maker for the protocol document SWA-RFC-SCRM. Version 40 recovery is fully
documented, so phase 2 can start with it.

## 4. Plan

**Phase 1 - the earlier viewer receives SeismoVerse correctly (version 2.4.0, about 1 day)**
1. Packets with the version-45 trailer (exactly like the instruments); version 40 as an option.
   Block padded to 1024 bytes. Name "<system>-<stream>/SeismoVerse/<NET.STA>".
2. `GCFACKN\0` for PING, SEND and STOP; `GCFNOSV\0` to every client when the server stops.
3. Broadcast addresses work (socket opened for broadcast); a subnet address like 192.168.0.255.
4. Data server window: a clear warning when computers are listed but the server is off (that was
   problem 1); Time-out column (pull: seconds left, push: "None"); Edit for a hand-added computer;
   Block Tx list; "0 = status only".
5. Test with the earlier viewer: on the second PC, Add UDP Server 192.168.0.199:1567, GCFPING,
   GCFSEND:B -> data in its Main window and WaveView, Control pane shows GCFACKN; push to the
   second PC. Automated tests with the published formats.

Phase 1 was built the same day as version 2.4.0 (docs/history.md, 2026-12-01 night), with one
change from the list above: version-45 blocks are NOT padded to 1024 bytes - the earlier viewer's
own logs on this PC show instrument blocks of 824 bytes (`$0338`) with the trailer right after
them. Version 40 (documented) does pad to 1024. Step 5 (the test with the earlier viewer) is the
user's, on the second PC.

**Phase 2 - gap recovery and server buffer for GCF (about 2 days)**
1. Every packet sent is kept with its block number (memory ring + the existing disk buffer
   folder, same "Keep on disk" days).
2. A TCP listener on the GCF port: 0xFE, 0xFF, 0xFC, 0xF9 (version 40 documented); version-45
   requests after the capture of 3.4.
3. Test: leave out blocks on purpose; the earlier viewer recovers them ("Received ..." in its
   Control pane) and its files have no gap.

**Phase 3 - multicast (about half a day)**
1. Push to a multicast group (TTL setting).
2. Join 239.193.15.67 and answer the earlier viewer's automatic GCFSEND (switch, default off).

**Phase 4 - SeismoVerse as a receiver like My Client (about 2 days)**
1. "Receive pushed data" on a port (default off; 1567 only when the earlier viewer does not run
   on this PC).
2. GCF gap recovery for GCF-only instruments (IIT R 10.8.0.163, IIT Roorkee 3 10.8.0.121): only
   after the user's OK to test against an instrument; SeedLink on 18000 remains better where
   the instrument offers it.
3. Multicast servers (join / leave, GCFSEND to the group), Purge backfill.

Not planned: remote control access through the server, serial ports, DHCP snooping.

## 5. Right now, without any change

* For another SeismoVerse: use SeedLink - Add source, 192.168.0.199:18000. Works today, with
  backfill.
* For the earlier viewer on another PC: tick "Send all data to other computers on the network
  (GCF over UDP)" and press Apply, then GCFSEND:B from there. Data may or may not be shown
  (problem 2) and nothing lost is recovered; phase 1 fixes that.

Sources: Users Guide MAN-SWA-0001 issue M (installed with the earlier viewer, sections 4.3, 7);
its help pages My_Server, My_Client, Network_Control_Window; DM24 MkIII Operator's Guide
MAN-D24-0004 section 8 (https://www.guralp.com/documents/html/MAN-D24-0004/s8.html); DCM manual
MAN-DCM-0001 sections 3 and 5 (https://www.guralp.com/documents/html/MAN-DCM-0001/s3.html,
https://www.guralp.com/documents/html/MAN-DCM-0001/s5.html); tests/data/fortimus_udp.bin;
docs/reports/2026-11-23-gcf-gap-recovery-findings.md.

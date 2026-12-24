# SeismoVerse user guide

SeismoVerse shows, records and shares live seismic data. This guide is for the person who runs
the station PC. Press **F1** in SeismoVerse (or Help > User guide) to open it again.

On a PC that ran an earlier version of the program, the folders it used before stay in use, so
your sources, settings, recordings and logs stay where they were (section 14).

Contents

1. Install
2. First start
3. Add an instrument (only IP address and port)
4. Kelunji Gecko recorders with a USR-W610
5. The main window
6. The channels table and its colours
7. The waveform view
8. Recording
9. Export a time window
10. The SeedLink server: data for other programs
11. Settings
12. The tray icon
13. Troubleshooting
14. Where SeismoVerse keeps its files
15. Updates

---

## 1. Install

SeismoVerse runs on 64-bit Windows 11 and on Windows 10 version 1809 or newer. Windows 7 and 8
are not supported (setup says so).

1. Run **SeismoVerseSetup.exe**. Windows asks for administrator permission: answer **Yes**.
   Setup needs it only to copy the program to `C:\Program Files\SeismoVerse` (an update stays in
   the folder of the first installation) and to add one
   Windows Firewall rule. SeismoVerse itself always runs with your normal user rights.
2. Choose whether you want a desktop icon. A Start menu icon is always made. If the old Gecko
   SeedLink service is installed, leave **"Stop and disable the old Gecko SeedLink service, so
   your Gecko recorder connects to SeismoVerse"** ticked (see section 13).
3. If SeismoVerse is already running (for an update), setup tells you **"SeismoVerse is running and
   will be closed"**. Click OK. Recordings that were running continue when SeismoVerse starts again.
4. At the end leave **Launch SeismoVerse** ticked and click Finish.

The firewall rule is called **SeismoVerse**. It lets a Kelunji Gecko (port 58772) and other
programs (the SeismoVerse SeedLink server, port 18000) connect to this PC.

**Uninstall** (Windows Settings > Apps > SeismoVerse) removes the program and the firewall rule.
Your recordings, exports, settings and log files are **not** deleted.

## 2. First start

* SeismoVerse opens with an empty Sources list. Add your instruments (section 3). A Kelunji Gecko
  appears by itself once its USR-W610 is set up (section 4).
* Everything you add is saved. Next time SeismoVerse starts it connects to all sources again by
  itself.
* When Windows asks whether SeismoVerse may use the network (the firewall question), allow it for
  the networks you use. The installer has already added a rule, so usually no question comes.
* Only one SeismoVerse runs at a time. Starting it again just brings the open window to the front.

### Activation (only in copies that ask for it)

Some copies of SeismoVerse open a window **Activate SeismoVerse** at the first start:

1. Click **Copy** and send the **PC code** to the person who gave you SeismoVerse.
2. You get an activation file back (its name ends in `.lic`). Save it on this PC, click
   **Open activation file...** and choose it. SeismoVerse then starts.

The file works on this PC only and needs no internet. You need it once: updates and a new installation of
SeismoVerse keep the activation. If a file has an end date, SeismoVerse tells you during the last 14 days;
**Help > Activation...** shows the date and opens a new file. A recording that runs is never stopped by it, and
your recordings and settings are never changed. A new PC needs a new file.

## 3. Add an instrument (only IP address and port)

1. Click **Add source** in the toolbar (or press Ctrl+N).
2. Type the IP address in the first box, for example `10.8.0.182`. Type the port in the **Port**
   box only if it is not the usual SeedLink port: **empty = 18000** (the default). Any other port
   you type, for example `16000` or `18001`, is used exactly as typed. (Typing `10.8.0.182:16000`
   in the address box works too.)
3. Click **Detect**. SeismoVerse asks the instrument what it is: station and network code, site
   name, channels, and its StationXML (instrument response). Over a slow VPN this can take
   a minute or two; the progress lines show what it is doing.
4. Check the result: the display name (you may change it, e.g. KUMARI) and the channels to
   read (all data channels are ticked). Click **Add**.

Examples for our Guralp Fortimus units:

| Unit | SeedLink (recommended) | GCF (Guralp's own protocol) |
|------|------------------------|-----------------------------|
| Kangsabati | `10.8.0.180:18000` | `10.8.0.180:1567` |
| Kangsabati Down | `10.8.0.181:18000` | `10.8.0.181:1567` |
| Kumari | `10.8.0.182:18000` | `10.8.0.182:1567` |

What you type decides how SeismoVerse reads the instrument:

| You type | SeismoVerse reads |
|----------|----------------|
| `10.8.0.182`, Port empty | **SeedLink** (miniSEED) on port **18000**, the default. Only if no SeedLink server answers there does it try GCF on 1567 (and says so). |
| Port `18000` | **SeedLink** only |
| Port `1567` | **GCF** only (Scream protocol) |
| Port `58772` | **Kelunji Gecko** only (see section 4) |
| Any other port, e.g. `16000` | **SeedLink** on that port first (any SeedLink server: SeisComP, ringserver, another digitiser, another SeismoVerse), then a Gecko or GCF on that port |

SeismoVerse recognises every SeedLink server by its answer to HELLO, also those that end their
lines differently or send only one line. If detection finds nothing but you know a SeedLink
server is there, **Add anyway as SeedLink** adds it with the port in the Port box (empty = 18000)
and keeps trying to connect.

* **SeedLink is the best choice:** after a break (VPN down, PC off) the instrument sends the
  missed data again, so recordings have no gaps. SeismoVerse shows **live data first** and fetches
  the missed time in the background over a second connection; the Sources list then says
  "Listening - fetching missed data, 5 h 10 min to go". The first time SeismoVerse reads a station it
  fetches the instrument's **last day** the same way, the newest minutes first (see "Data from before
  the connection" below). **Latency** is always that of the live
  data (a few seconds; SeismoVerse measures it against UTC from internet time servers, so a
  wrong PC clock does not change it).
* **GCF (1567)**: use it if SeedLink is switched off on the instrument.
* You can also add any other SeedLink server on the Internet or your network, for example a
  public data centre server on port 18000.

**Data from before the connection.** After you add an instrument, SeismoVerse shows its live data at
once and fetches what the instrument measured before that, up to **one day** back: first the last
15 minutes, then the hour before, then the rest. An open viewer fills up from right to left. How far
back it can go depends on what the instrument still has:

| Instrument | Where the earlier data come from |
|---|---|
| Any SeedLink server | What the server still holds. Many hold a day or more, some only a few minutes (on Güralp units the size of this buffer is a setting on their web page). |
| Güralp units with a web page (Minimus, Fortimus, Certimus), added with SeedLink **or** GCF | Also from their **memory card**: SeismoVerse asks for exactly what is missing. The unit must record on its card, and its web page (port 80) must be reachable from this PC. |
| Older GCF digitisers and servers that number their blocks (Scream protocol 4.0) | The blocks the server still holds. |
| Kelunji Gecko recorders | The recorder itself sends what it could not send before, if it has an SD card. SeismoVerse cannot ask it for more. |
| Another SeismoVerse PC that sends its data here | Live data from the moment it connects. To get the last day as well, use Add source with that PC's address and port 18000. |

Nothing on the instrument is changed: SeismoVerse only reads. The newest minutes reach a memory card a
little later than they are measured, so a last small piece can appear some minutes after the rest. A
channel that is not recorded on the card, or is recorded there at another sample rate, is not filled
from it; the Log panel says so. When a connection breaks, SeismoVerse goes on where it stopped, also
after it was closed.

If nothing answers, the notes say why (wrong address, VPN not connected, port closed). You can
still click **Add anyway as SeedLink**: SeismoVerse then keeps trying to connect in the
background and starts receiving as soon as the instrument can be reached.

To remove a source, select it in the Sources list and click **Remove**. **Reconnect** drops
the connection and opens it again at once.

## 4. Kelunji Gecko recorders with a USR-W610

A Gecko is connected through its USR-W610 (serial to WiFi/LAN converter). There are two ways, and
both can be used at the same time. The number of Geckos is not limited, and all of them can use
the **same port 58772**.

| | A. SeismoVerse calls the Gecko | B. The Gecko calls this PC |
|---|---|---|
| Set the USR-W610 to | **TCP Server** | **TCP Client** |
| In SeismoVerse | **Add source** with its IP address and port | nothing to add |
| Needs | every W610 has its **own fixed IP address** that this PC can reach | this PC has a **fixed IP address** that the W610 can reach |

**Every Gecko needs its own station name.** Two Geckos with the same name become one station and
their data are mixed. SeismoVerse warns you: "same station name as Gecko ..." on its row in the
Sources list, and in the Log.

### A. Add a Gecko with its IP address and port

Set up the USR-W610 of each Gecko once (in its own web page, see its manual):

| Setting | Value |
|---------|-------|
| Work mode / socket | **TCP Server** |
| Port | **58772** (the same for every Gecko) |
| Its own IP address | fixed, and different for every Gecko, e.g. `192.168.1.51`, `192.168.1.52`, `192.168.1.53` |
| Serial port | as the Gecko's telemetry port is set (the W610 just passes the data through) |

Then, for each Gecko:

1. Click **Add source**. Type its IP address, and `58772` in the **Port** box.
2. Click **Detect**. SeismoVerse shows the serial number, the site and the channels.
3. Look at **Station name** (network, station, location). If another instrument uses the name
   already, a red line says so: type another station name, for example `GK02`.
4. Click **Add**. The Gecko gets a row of its own in the Sources list, with Start, Stop and Remove.

Good to know:

* When the line breaks, SeismoVerse calls the Gecko again by itself. A Gecko with an SD card then
  sends what it could not send.
* If the Gecko is switched off now, **Add anyway as Gecko** adds it; SeismoVerse keeps calling it.
* If a Gecko gets a new IP address, add it again with the new one: SeismoVerse recognises the
  serial number and asks whether to use the new address.
* Several Geckos behind **one** public IP address (one router) need a different outside port each,
  for example 58772, 58773, 58774, set up in the router. Type that port in the Port box.
* Add a Gecko on one PC only. Other PCs get its data from that PC (section 10).
* A USR-W610 from the factory is a TCP Server on port 8899. That port works too.

### B. A Gecko that calls this PC

Set up the USR-W610 once (in its own web page, see its manual):

| Setting | Value |
|---------|-------|
| Work mode / socket | **TCP Client** |
| Server address | the IP address of **this PC** (see below) |
| Server port | **58772** |
| Serial port | as the Gecko's telemetry port is set (the W610 just passes the data through) |

To find this PC's IP address: open a Command Prompt and type `ipconfig`; use the "IPv4
Address" of the network the W610 is on. Give the PC a fixed IP address (or a DHCP
reservation in the router), otherwise the W610 cannot find it after the address changes.

Nothing else is needed on the PC: the firewall rule was made by the installer and SeismoVerse
listens on 58772 whenever it runs. The Gecko then appears in the Sources list under
**Gecko receiver :58772** with its serial number and site name, and its channels (network
SS, station SMR03) appear in the channels table. More Geckos: set up each W610 the same way, each
with its own IP address, and give each Gecko its own station name in **Settings > Gecko receiver >
Naming table** (by serial number).

If the old Gecko SeedLink service of the earlier Gecko setup still runs on this PC, the Gecko
connects to it instead; see **Gecko recorder does not appear / port in use** in section 13.

## 5. The main window

* **Toolbar**: Add source, Remove, Reconnect, Open viewer, Record, Export, Settings, About.
* **Sources** (left): your instruments and servers, the **Gecko receiver** (Geckos connected to
  this PC), **Receive GCF :1567** and **Receive SeedLink :18000** (other SeismoVerse PCs that send
  their data here, one row each) and the **SeedLink server** (programs reading data from
  SeismoVerse). The State column has two colours only:
  * a **green** dot and **Listening**: data arrive (within the last 2 minutes);
  * a **red** dot otherwise: **Stopped** (you stopped it) or **No data** with the reason (for
    example "No data - connecting", "No data - no Gecko connected", "No data - port 58772 is used
    by another program").
* **Start / Stop / Remove** (buttons above the Sources list, also on the right-click menu):
  **Stop** stops receiving on the selected instrument or port (Gecko receiver, Receive GCF,
  Receive SeedLink, SeedLink server); **Start** receives again; both are saved. An instrument
  that sends both GCF and SeedLink is received both ways until you stop one. **Remove** (here or
  in the toolbar) removes the selected instrument, or the selected computer that sends to this PC:
  its channels leave the lists, its data are no longer used, and it is told to stop sending (it
  takes this PC out of its list).
* "**N of M sources receiving**" (above the list and in the status bar) counts every source of
  data: the instruments added here, the Gecko recorders connected to this PC, and the computers
  that send here (GCF and SeedLink). Its tooltip lists each group.
* **Channels** (centre): one row per channel (section 6). Tick channels and click **Open viewer** in
  the toolbar to see them live in a viewer window of their own (section 7).
* **Log** (bottom): what SeismoVerse is doing, also errors and warnings.
* **Status bar**: sources receiving, Gecko links (both ways of section 4), SeedLink server clients, recording state,
  free disk space and the PC clock: "PC clock 19.0 s fast - corrected" means the PC clock is
  wrong, but SeismoVerse uses the correct UTC anyway (to set the PC clock right: Windows Settings >
  Time & language > Date & time > Sync now).
* **Window** menu: open a new viewer, bring an open viewer to the front, close all viewers.

The panels can be moved, closed and opened again from the **View** menu. The window size and
layout are remembered on each PC. **View > Reset window layout** puts the Sources and Log panels
back in their standard places, as on a new PC.

## 6. The channels table and its colours

Columns: **View** (tick the channels you want to see together), Channel (NET.STA.LOC.CHA),
Description, Rate (samples per second), Latest sample (UTC), Latency, Packets, Gaps, Source.

**Latency** is how old the newest sample is: UTC now minus the time stamp of the newest sample.
UTC now comes from internet time servers (checked every 15 minutes), so it is right even when the
PC clock is not; without internet SeismoVerse uses the PC clock. The colour of the row tells you at a glance:

| Colour | Meaning |
|--------|---------|
| Green | receiving: the newest data is fresh (less than about 30 s, or within two packets) |
| Amber | late: no new data for up to 5 minutes |
| Red | no recent data for more than 5 minutes: check the instrument, the VPN or the network |

A slow channel (for example 5 samples per second) sends a packet only every minute or so, so
its latency is naturally larger; SeismoVerse allows for that.

Use the filter box to find channels, **Tick all** / **Untick all** for the listed channels, and
click a column title to sort. To see channels:

* tick them and click **Open viewer** in the toolbar (or Ctrl+Shift+N): a new viewer window with those
  channels;
* **double-click** a channel: a viewer with that channel alone;
* right-click selected channels: **Open in a new viewer**, or **Add to viewer** (an open one);
* **drag** channels from the table into an open viewer;
* in the Sources panel, right-click a source or station: **Open in a viewer**.

## 7. Viewer windows

A viewer is a window of its own (with its own taskbar button, minimize and maximize). Open as
many as you like, with any channels; the same channel can be in several viewers with different
settings. Closing a viewer (X) closes only that viewer, never SeismoVerse. SeismoVerse starts with its
main window alone; tick **Open the viewer windows again that were open when SeismoVerse was
closed** in Settings > Program to have them back at every start.

On the left of every trace a box shows the **site name** on top (for example Nagdhaniba), below
it the **station** (or the label you gave the channel) and the **location.channel**, and last its
**units** (counts, m/s, m/s² or g). The colours follow the
component: **Z green, N red, E sky blue**, others blue. The box
of the channel under the mouse is drawn in full colour.

**History of the last day.** A viewer can show up to **1440 minutes (one day)**, also of times
before SeismoVerse was started:

* SeismoVerse keeps a per-second summary (minimum, maximum) of every channel for the last day and
  saves it when it stops, so a long window shows the whole day also after a restart.
* Older times are read from your **recordings** (in the background; "Reading the recorded
  history..." shows meanwhile): full detail for short windows, and filtered views of long ones.
  Record a station continuously and its whole history can be viewed.
* Data that was received but not recorded can be shown in long windows only, and without a
  filter (the note says so). The live data in memory (Settings: "Live data kept in memory")
  always has full detail.

### The channel column

The boxes on the left show the site name, station, channel and units of every trace. Put the mouse on the **right
edge** of this column (the pointer becomes a double arrow) and **drag it left or right** to make the column narrower or
wider, for example to read a long site name (2.7.8). It never takes more than a third of the window.
**Double-click** the edge for the standard width. Each viewer keeps its own width.

### The bar above the traces

* **Channels**: tick which channels this viewer shows.
* **Time ◂▸ 2 ▸◂**: the time scale in **pixels per second**.
  ◂▸ (or a left click on the number, the Left arrow, Shift+wheel up) expands the traces in time;
  ▸◂ (a right click on the number, the Right arrow, Shift+wheel down) squashes them, up to
  1440 minutes (one day) in the window. The status bar shows the time range on screen. A wider
  window shows more time at the same scale.
* **Amplitude - x1 +**: makes every trace larger or smaller in steps of 2 (click x1 to reset).
  Keys: Up / Down, or the mouse wheel.
* **Filter**: click to switch the filter of the whole window on or off (key **F**); the arrow
  beside it chooses the filter: the **Default band-pass** (0.1 to 0.9 of each channel's Nyquist
  frequency, e.g. 5-45 Hz at 100 sps; 10-30 s period for 1 or 2 sps data), the ready-made
  high-pass, low-pass and band-pass filters, your saved filters, or **Design...** (Ctrl+F).
  Filters change only the display, never recorded data.
* **Units**: Counts, Physical units (m/s, m/s² from StationXML or your calibration), or Physical
  with acceleration in **g**.
* **Scale**: Common per instrument (the components of one sensor share one amplitude scale, so a
  quiet component looks quiet next to the others; every instrument has its own scale - the choice
  of a new viewer), Common, all channels (one scale for every trace: the largest one sets it, so
  with different instruments the quiet ones look flat), Auto (each trace fills its row), Fixed ± a
  value you type, or **Per pixel (1:N)** - the zoom of the earlier viewer: one value for the whole
  window, N counts per pixel of row height (shown as 1:16, 1:8192 in place of the amplitude
  zoom; Up / Down or the mouse wheel halve / double it, Home fits it to the traces). Each trace is
  divided by its own scale factor, which its label box shows instead of the units (×3067).
* **Remove mean**: centres each trace on zero. **Null** (key **N**): fixes each trace's offset
  at its mean now.
* **The eye**: shows or hides the details line above each trace (channel, min / max, units,
  filter) - the eye is lit while they are shown, crossed out while hidden (key **I**). The label
  boxes on the left stay.
* **Time cursors**: two vertical lines to drag; the button shows the time between them and the
  matching frequency. **Ampl cursors**: two horizontal lines on the channel under the mouse;
  the button shows the difference.
* **Live / Paused**: Live follows the newest data. A paused viewer turns amber and goes live by
  itself after 2 minutes without mouse use.

### Mouse

* **Wheel**: larger / smaller traces (stays live). **Shift+wheel**: shorter / longer window.
  **Ctrl+wheel**: scroll back / forward in time (pauses).
* **Shift+drag**: move in time (pauses). **Double-click**: live again.
* **Drag**: select a time range (also while live), as in the earlier viewer, on the channels
  from the one where you start to the one where you let go - drag down (or up) over several channels to take them all.
  **Ctrl+drag**: exactly two channels - the one where you start and the one where you let go, in
  that order (for a calibration: the calibration signal first, then the sensor output). The
  selected part stays marked while the menu is open (hatched where a channel has a gap), the
  number of samples is shown on each selected channel, and every item works on the selected
  channels only:
  * **Save... (miniSEED)** - export the selection; **Zoom In** - show only the selection;
  * **Save on selection** - when ticked, every new selection of this viewer is saved at once
    (one miniSEED file per channel in Documents\SeismoVerse\Exports; the status bar says so);
  * **Spectrum...**, **PSD in Acceleration Units**, **PSD in Velocity Units** - the power
    spectral density of every channel (needs StationXML or a Calibration; else counts);
  * **Peak values** - peak, peak-to-peak, RMS, and for acceleration channels the peak in g and
    the peak velocity;
  * **Relative Orientation** - the angle between the horizontal sensors of two stations in the
    viewer (both need N and E channels);
  * **Strong-motion analysis...** - for every acceleration channel: PGA (m/s² and g), PGV, PGD,
    RMS, Arias intensity, CAV, the 5-95 % duration and the predominant period; and for the
    channel you choose a graph of its response spectrum (PSA, PSV or SD at 2, 5 or 10 %
    damping), its acceleration, velocity or displacement, or its Fourier spectrum;
  * **Sinewave / Step / Broadband Noise Calibration...** - see "Calibration checks" below;
  * **External tools** - your own programs (an analysis package, a script): **Set up external
    tools...** lists them (name, program, arguments). The selected channels are written as
    miniSEED files into a new folder and the program is started with them; in the arguments
    {files} stands for the files (the default), {folder}, {t0}, {t1} (UTC) and {sids};
  * use it as "noise" or "signal" in the filter design.
* **Right-click** a channel: the menu below. The status bar shows the time and value under the
  mouse.
* Prefer dragging to move in time? Untick **View > Drag selects a time range**: then a drag
  moves in time and Shift+drag selects (each viewer keeps its choice).

### Right-click menu

For the channel under the mouse:

| Entry | Key | What it does |
|-------|-----|--------------|
| Colour... | C | the trace colour |
| Scale... | S | a scale factor for this channel (2 = twice as large; *2, /2; auto or 1 = back; another channel's name = as high as that one; also for all channels of the station or of the viewer) |
| Scale others to match | Ctrl+S | every other channel gets the scale factor at which it is as high as this one (shown in its label box), and the viewer goes to Per pixel with the zoom at which this one fills its row - as in the earlier viewer |
| Details... | D | mean, minimum, maximum, difference and RMS of the visible data; type an offset; Null / Zero / Mean removal. The plot shows the mean (dotted) and min / max lines |
| Filter | | its own filter: same as the window, none, any filter of the list, or Design for this channel |
| Offset | Z = zero | follow Remove mean, Null now (fix at the mean), Zero (absolute values) |
| Locked offset | | Null (N) leaves this channel alone |
| Spectrogram | P | a colour spectrogram under the trace (red = strong, purple = weak). + / - brighter / darker; the wheel over it zooms the frequency |
| Amplitude cursors on this channel | | the two amplitude cursors on this channel |
| Label... | | a name for the channel, shown in its box on the left (empty: the station) |
| Calibration... | | counts per m/s or m/s² for a channel without StationXML (then **g** works too) |
| Remove from this viewer | Del | |

For the whole viewer: Background colour, Show lane lines (L), Overlay channels (O, all traces
in one row on top of each other), Clean display (K: no amplitude axis, caption, frame or gap per
row - the traces packed like the earlier viewer's), Traces may overlap (Shift+O: a loud trace
draws over its neighbours instead of being cut at its row), Spectrogram size, All spectrograms on / off (Ctrl+P), Sort by
(channel, component Z-N-E, station, sample rate, also reversed), Channels..., Window title... (the
viewer's name), Clear window (Ctrl+Del), No caption (F11: full screen without menu and bar,
F11 again to return), Duplicate (Ctrl+D), and Spectrum / Export / Record these channels / Save
picture. The menu bar has the same and **Print** (Ctrl+Shift+P); Help > Viewer keys and mouse
lists every key.

### Filter design

The **Highpass** part on red and the **Lowpass** part
on green, each on or off, with its corner in Hz or seconds and its order (1-8); both on is a
band-pass. **Gain (dB)** makes the filtered trace larger or smaller. The graph shows the response
for a chosen sample rate (Log or Lin, frequencies in Hz and seconds). **Click or drag with the
left mouse button** in the graph to move the high-pass corner (red line), **with the right
button** to move the low-pass corner (green line); a line can also be grabbed and dragged with the
left button. Spectra of selected time
ranges (Shift+drag in the viewer, "Use as noise / signal in the filter design") are drawn under
it, to put the corners where the event is stronger than the noise. **Apply** / **OK** use the
design; **Auto-apply** uses every change at once; **Save...** keeps it under a name for every
viewer. Opened from a channel's menu, the design is for that channel only.

### Calibration checks

These compare the **calibration signal** fed into a sensor with the sensor's **output**. You
need both in the viewer: the sensor's channel and the channel that carries the calibration
signal (the instrument must be sending that channel, and the calibration signal must be switched
on at the instrument - SeismoVerse does not switch it on). Select the time of the calibration with
Shift+drag, choose the check, then pick the two channels and press **Calculate** - or Ctrl+drag
from the calibration signal's channel to the sensor's channel, and both are picked for you.

| Check | Calibration signal | What you get |
|-------|--------------------|--------------|
| Sinewave | a sine | its frequency, the sensor's sensitivity at that frequency, and the phase between input and output |
| Step | a square wave | the output after each step, stacked. Accelerometer: the settled gain. Seismometer (velocity): the natural period and the damping |
| Broadband noise | noise | gain, phase and coherence over frequency; the gain of the flat part of the response |

For results in physical units enter the three values of the calibration sheets: the calibration
channel's **microvolts per count**, the **calibration resistor** (ohm) and the **coil
constant**. SeismoVerse keeps them for the station. With all three left at 1 the results are
relative (output counts per calibration count). When the channel has a sensitivity (StationXML
or Calibration), the result also says how many percent the measured one differs.

Each trace shows its channel name, the minimum and maximum of what is visible, and its filter,
scale factor and offset when they are set. Breaks in a trace are gaps in the data.

**Live backfill.** When a link was down and the missed data come afterwards (SeismoVerse asks the
instrument for everything that is missing, see "Data from before the connection" in section 3), an
open viewer draws those data into the gap within about two seconds, like the recording gets them.
You do not need to reopen the viewer. Data older than the live buffer (Settings > Display) are
shown from the **disk buffer** of the SeedLink server (the last 2 days of every channel, see "The
data server") and from your recordings - also when nothing is being recorded. Instruments read
over GCF (port 1567) get their missed data from their memory card. A GCF instrument without a
memory card and web page cannot send them again: its gaps stay. If it can also send SeedLink (a
switch in its own web page), add it again with port 18000.

## 8. Recording

Click **Record** (or Ctrl+R). The Recordings window shows all recordings (top) and lets you
start new ones (bottom). It is a window of its own: minimize it, maximize it, or keep it open
beside SeismoVerse. Drag the **divider** between the two parts up or down to make the recordings
list bigger or smaller; size and divider are remembered. From a viewer, **Record these
channels** opens it with that viewer's channels ticked.

Start a recording:

1. Name: any name, for example "Kumari March 2026".
2. Folder: where the files go. Default: `Documents\SeismoVerse\Recordings`.
3. Channels: **all channels** (also channels that appear later, e.g. a Gecko that connects
   tomorrow), or a list you choose. The list shows each channel's sample rate.
4. **Sample rate** (2.7.0): **Original sample rate** - every channel exactly as its instrument
   sends it (byte for byte) - or **Custom sample rate** with the rate you type (for example 20
   sps). With a custom rate, channels faster than it are low-pass filtered (so nothing aliases)
   and resampled down to it; a channel at that rate is recorded as it comes. The files go to a
   folder of their own, `<folder>\20 sps`, so they never mix with original files. **A custom
   rate cannot be higher than the rate an instrument sends**: then a red note names those
   channels (for example "CI.TEDT.9J.BNE (10 sps)") and **Start recording** stays off until you
   lower the rate or untick them (**Untick them** does that for you). The live data, the disk
   buffer and the viewers keep the original rates.
5. File length: 15, 30 or 60 minutes. Files start on the clock (UTC), e.g. 10:00, 11:00.
6. Files: one file per channel, or one file per station with all its channels.
7. Click **Start recording**.

Where the files go:

```
<folder>\2026\03\14\KUMARI\10\WB.KUM.0J.HNZ_20260314_1000_1100.mseed   (one file per channel)
<folder>\2026\03\14\KUMARI\10\WB.KUM_20260314_1000_1100.mseed          (one file per station)
<folder>\recording_log.txt
```

The folders are **Year \ Month \ Day \ Project \ Hour** (2.7.8), all in UTC. The project is the site name of the
instrument, the one on top of its label box in the viewer; an instrument without a site name uses its station code
(`WB.KUM`). Characters Windows does not allow in a folder name become a space. When the site name changes, the next
hour goes into a folder of the new name.

The name of the file holds the date, the start and the end time of the file (UTC, HHMM): the files above
hold 10:00 to 11:00 UTC. The last file of a day ends at `2400`. Files recorded by SeismoVerse 1.7
and older are named `WB.KUM.0J.HNZ__20260314T100000Z.mseed`; they are still found by the
viewers and the export, and are never renamed. So are the recordings of 2.7.7 and older, which lie in
`<folder>\WB.KUM\2026-03-14\`: they stay where they are.

**When the computer was switched off or restarted while recording:** the recording goes on by
itself when SeismoVerse starts again. For SeedLink instruments SeismoVerse asks each instrument for
the data it missed (from the last record it received, as far back as the instrument still
holds it) and writes it into the same folder and into the file of its hour,
next to what was already recorded - nothing is written twice. `recording_log.txt` says when
data came back and which gap stayed. Instruments pulled over GCF UDP (port 1567) cannot send
old data again: the time the computer was off stays a gap in their files.

The files are standard **miniSEED**: any seismology program can read them. SeismoVerse writes the
data exactly as the instrument sent it (no conversion, no loss). Data that arrives late (for
example sent again by the instrument after a VPN break) is written into the right older file.

**recording_log.txt** in the recording folder lists when the recording started and stopped,
every new file, gaps per channel, and when links were lost and came back.

Important:

* **A recording runs until you stop it.** Select it and click **Stop...**. The files stay.
* **SeismoVerse never deletes recordings.** When the disk gets full (less than 5 GB or 5 % free)
  it only warns you in the log and the status bar. Then move old files to another disk
  yourself.
* **Recordings survive restarts.** If SeismoVerse is closed, crashes or Windows restarts, every
  recording that was running continues as soon as SeismoVerse runs again. Tick "Start SeismoVerse
  when I log in to Windows" in Settings so this happens without you.
* **Open folder** shows the files of a recording in Explorer.

You can also start and stop recordings from the tray icon menu (Recording...).

## 9. Export a time window

Click **Export** (or Ctrl+E).

1. Choose the channels.
2. Choose the start and end time (UTC).
3. Choose **One file per channel** or **One file with all channels**.
4. Choose the output folder (default `Documents\SeismoVerse\Exports`) and click Export.

SeismoVerse takes the data from your recordings first and, for anything not recorded, from the
live data in memory (the last 60 minutes by default). It cuts exactly the chosen window and
writes miniSEED files plus a report `export_info__<time>.txt` with the number of samples and
any gaps per channel.

## 10. The SeedLink server: data for other programs

SeismoVerse offers every channel it receives (Fortimus, Gecko, other servers) over SeedLink, so
other seismology programs can read it at the same time.

In the other program, add a SeedLink source with:

* on this PC: **`127.0.0.1`**, port **18000**
* from another PC on the network: **this PC's IP address**, port **18000**
  (the installer's firewall rule allows it)

The other program can ask for recent data again after it was closed (standard SeedLink
sequence numbers), as long as SeismoVerse still holds it in memory. The Sources list shows the
connected programs under **SeedLink server :18000**.

### The data server: this PC's data on another computer (UDP 1567 and TCP 18000)

The **Data server** button (main window tool bar, also in the File menu) opens a window like the
earlier viewer's Network Control ("My Server" page). It has two tabs:

* **Send - GCF over UDP**: this PC's data to other computers, port 1567, off until you switch it
  on (below) - like "My Server".
* **Send - SeedLink over TCP**: port 18000, on by default. Every SeedLink program reads all of
  this PC's data from it: SeismoVerse (**Add source**, this PC's IP:18000), SeisComP, Swarm, ObsPy.
  2.7.0: **Send to a computer** here too - this PC connects to another SeismoVerse's SeedLink
  port and sends everything over that connection (below). A SeedLink client asks again for what
  it missed, so its data are backfilled after a network outage. The tab shows whether the server
  runs, this PC's addresses, the computers this PC sends to, the programs connected (Client,
  Stations, Connected since, Packets sent) and what happened (Control). Tick or untick it, or
  type another port, and press **Apply**. Listen on and Organization stay in Settings > SeedLink
  server.
* **Keep on disk** (SeedLink tab, default **2 days**): every packet is also written to
  `%LOCALAPPDATA%\SeismoVerse\ServerBuffer`, like the earlier viewer's "Server Buffer". A computer
  that reads this PC and was switched off for hours - even while SeismoVerse itself restarted -
  gets everything it missed when it connects again, and the viewers show data that old. The tab
  shows the space used (about 1.5 GB per day with 38 instruments) and how far back it reaches.
  Older files are removed by themselves; this folder is not a recording and your recordings are
  never touched. "off (memory only)" keeps only the last 1-2 hours, in memory. Below 2 GB free
  disk space the buffer pauses until there is room again.

Receiving is not a tab any more (2.7.0): the **Sources** panel shows **Receive GCF :1567** and
**Receive SeedLink :18000** with **Start / Stop**, and each computer that sends to this PC as a
row of its own (**Remove** it there).

**Two SeismoVerse PCs.** PC 1 has the instruments, PC 2 should show the same channels. Both PCs
need SeismoVerse 2.7.0 or newer.

1. On **PC 1**: Data server > **Send - GCF over UDP** (or **Send - SeedLink over TCP**). For GCF,
   tick **Send all data to other computers on the network (GCF over UDP)** and press **Apply**.
2. Still on PC 1, same tab: click **Find SeismoVerse PCs**. After about 2 seconds the list shows
   every SeismoVerse PC on the network with its **address**, **computer name**, whether it
   receives, and its stations. Select PC 2 and click **Send to this PC**. A PC on another network
   (VPN, another router) is not found this way: type its address in **Send to a computer**.
3. If PC 2 does not receive yet, **PC 2 asks its user**: "SeismoVerse on PC-1 (192.168.1.102) wants
   to send all its data to this PC. Receive it?" Click **Yes** on PC 2. (Or select **Receive GCF**
   / **Receive SeedLink** in PC 2's Sources panel and click **Start**.)
4. Within seconds PC 2's Sources panel shows PC 1 under **Receive GCF :1567** (or **Receive
   SeedLink :18000**) with a green **Listening**, and the status bar **Receive GCF :1567 - 1
   computer**. The channels keep their own names (KA.KAND.0J.HNZ on PC 1 is KA.KAND.0J.HNZ on PC
   2), and so do their descriptions (site names: GCF sends them in its status blocks, SeedLink
   asks the sending PC for its station list - also for stations that appear later): open them in a
   viewer, record them, and PC 2's own servers send them on.

**Ending the link - on either PC.** On PC 1, select PC 2 in the tab's list and click **Remove**:
PC 2 is told and drops PC 1 and its channels at once. On PC 2, select PC 1 in the Sources panel
and click **Remove** (panel or toolbar): its channels go, its data are no longer used, and PC 1
takes PC 2 out of its list. To start again, send from PC 1 again; PC 2's user is asked (not within
30 minutes of the removal).

**GCF to one PC and SeedLink to another at the same time.** PC 1 can send GCF over UDP to PC 2
and SeedLink over TCP to PC 3 at once: add PC 2 in the GCF tab and PC 3 in the SeedLink tab.

**Why SeedLink "Send to a computer"?** PC 1 opens the TCP connection, so only PC 3's port 18000
must be reachable from PC 1 - for example a central PC with a public address or a forwarded
port, or a VPN. Over TCP nothing is lost, and after an outage PC 3 gets everything it missed
(from PC 1's disk buffer). PC 3 asks its user once **for each PC** that sends: only the PCs you said
Yes to are taken, also while Receive SeedLink is on, and their data never replace a channel PC 3
gets from its own instruments. It needs SeismoVerse 2.7.0 or newer on PC 3; another SeedLink program
cannot take data sent to it (the list then says "not SeismoVerse") - there, add PC 1 as a
SeedLink source instead.

PC 1's Clients list (GCF tab) says for each computer added by hand what answers at that address:
**SeismoVerse on PC-2 - receives**, **SeismoVerse on PC-2 - its Receive is OFF**, **no SeismoVerse
answers here** (wrong address, SeismoVerse not running there, or a firewall), **this is the
ROUTER - select it and click Remove**, or **18000 is the SeedLink port** (a computer typed with
port 18000 in the GCF tab: remove it and add it in the SeedLink tab). The SeedLink tab's list says
**sending**, **waiting for its user's Yes**, **its user said No**, **no answer**, **not SeismoVerse**
or **removed by the other PC**. Addresses that cannot be the other PC (this PC, its router such as
192.168.1.1, a network address) are refused with the reason. Every SeismoVerse answers "Find" on
UDP port **15670** (also when it neither sends nor receives); the installer's firewall rule
already allows it.

Good to know: both PCs may send and receive GCF on the same port 1567 at once (one port does
both, like the earlier viewer). A channel PC 2 already receives from its own instrument is not
taken from the network (no data twice, nothing sent back and forth between two PCs). Over GCF a
lost datagram is not sent again: for a PC that must catch up after outages use SeedLink. The
channels arrive in counts; physical units need the instrument's StationXML on PC 2 as well.

GCF over UDP, step by step:

1. Tick **Send all data to other computers on the network (GCF over UDP)** and press **Apply**.
   The port is **1567**; "Channels up to" leaves out channels with a higher sample rate (**0**
   sends only the status blocks). **Packet format**: **version 45** numbers every datagram the
   way the instruments do (keep it); **version 40** only for an older receiver that shows no data.
2. On the other computer (same network):
   * **earlier viewer**: Windows > Network Control > **My Client**: tick **Receive UDP data**,
     right-click > **Add UDP Server**, type **this PC's IP:1567** (the window shows this PC's IP
     addresses); right-click it > **GCFPING** (its Control pane shows **GCFACKN**), then
     **GCFSEND:B**;
   * **SeismoVerse**: see "Two SeismoVerse PCs" above. Or **Add
     source**, type **this PC's IP:1567**: SeismoVerse sees that it is SeismoVerse and reads all its
     stations from its SeedLink server (port 18000) instead, and fetches data missed while the
     network was down. If that SeedLink server is off, it reads GCF (one station per source).
3. The window lists the connected computers (Clients: Params, **Time-out** - seconds left for a
   computer that asks, **None** for one added by hand -, since when, last request, blocks sent),
   every datagram sent with its number (**Block Tx**) and what happened (**Control**), as on the
   earlier viewer's My Server page. The status bar shows **Data server :1567 - 1 client**.

**Send to a computer (added by hand).** On the Send tab, type another computer's IP address in
**Send to a computer** (Port empty = 1567, or the port it listens on) and click **Add**. It is
saved at once, listed in Clients as **(added by hand)**, and gets every data block without asking
first - also after SeismoVerse restarts, and it is never dropped for being idle. If the GCF
server is off, the window asks whether to switch it on (otherwise the computer gets nothing and
the list says "waiting: the GCF server is off"). A broadcast address sends to many computers
at once: **192.168.1.255** to every computer of the 192.168.1 network, **255.255.255.255** to
every computer on this network. **Edit...** changes the address of the selected computer. To stop it, select it in Clients and
click **Remove**; computers that asked by themselves cannot be removed this way (they stop when
they stop asking). The other program must accept data it did not ask for; if it ignores it, add
this PC as a server in that program instead. A SeismoVerse PC removed here is told, and drops
this PC and its channels.

Only one program on a PC can use a port. If the earlier viewer runs on this PC with port 1567,
the window says "port 1567 is in use by another program": choose another port (for example
1568) and type that on the other computer. The server is off until you switch it on, so it never
takes the port from the earlier viewer by itself.

Each channel goes out in blocks of up to 2 seconds starting on whole seconds, as instruments
send them; less than a second at the very start of a stream (or after a gap) is not sent.

## 11. Settings

Click **Settings**. Changes take effect when you click OK; ports are reopened at once.

* **Gecko receiver**: on/off, the TCP port(s) (default 58772, several ports separated by
  commas), and a naming table to give a Gecko's data other network / station / location codes
  (by serial number; also for the Geckos of Add source).
* **SeedLink server**: on/off, listen address (0.0.0.0 = all networks, 127.0.0.1 = only this
  PC), port (default 18000; SeismoVerse 1.0.0 used 18010 and moves it to 18000 by itself), organization name.
* **Recording**: default folder, file length, one file per channel or per station.
* **Display**: how many minutes of live data are kept in memory per channel, dark or light
  colours, default time window.
* **Program**: closing the window keeps SeismoVerse running in the tray; start minimized in the
  tray; **Start SeismoVerse when I log in to Windows**.

If you change the Gecko port, change the USR-W610 to the same port. If you change the SeedLink
server port, change it in the other programs too.

## 12. The tray icon

SeismoVerse has an icon in the notification area (next to the clock). When "closing the window
keeps SeismoVerse running in the tray" is on (default), closing the window does **not** stop
SeismoVerse: data keeps coming in, recordings keep running and the SeedLink server keeps serving.

Right-click the tray icon: **Show SeismoVerse**, **Recording...**, **Quit**. Only **Quit** (here or
File > Quit) stops SeismoVerse completely. Running recordings then pause and continue when
SeismoVerse starts again.

## 13. Troubleshooting

**The other SeismoVerse PC gets nothing (Block Tx counts blocks, but nothing arrives)**

* Look at PC 1's Data server > Send > Clients, column **Last request**: "this is the ROUTER" or
  "no SeismoVerse answers here" means the address is wrong. 192.168.1.1 (or x.x.x.1 / x.x.x.254)
  is usually the router, not a PC. Remove it, then click **Find SeismoVerse PCs** and **Send to
  this PC** (or type PC 2's address: `ipconfig` on PC 2 shows it).
* "its Receive is OFF": on PC 2 click **Yes** on the question, or select **Receive GCF** in PC 2's
  Sources panel and click **Start**. PC 2's status bar then shows **Receive GCF :1567**.
* "18000 is the SeedLink port": the computer was typed with port 18000 in the GCF tab. Remove it
  there and add it in the **Send - SeedLink over TCP** tab (or leave the port empty for GCF).
* Find shows nothing: both PCs must run SeismoVerse 2.6.0 or newer (2.7.0 for SeedLink) on the
  same network. A Wi-Fi with "client isolation" (guest networks) does not let PCs reach each
  other at all.

**A computer that was removed still shows on the other PC**

* With 2.7.0 on both PCs, Remove on either PC ends the link on both (the other PC is told). A PC
  with an older version keeps its row: remove it there too, or update it.

**The Add source window does not fit the screen**

* 2.7.0: every window fits the screen; a long list (for example a server with 33 stations)
  scrolls inside the window, and the **Add** and **Cancel** buttons stay at the bottom.

**A Fortimus (or other SeedLink server) shows no data (amber or red)**

* VPN: the Fortimus units (10.8.0.x) are reached over the VPN. Check that the VPN is
  connected. When it comes back SeismoVerse reconnects by itself and fetches the missed data.
* Test the address: open a Command Prompt and type `ping 10.8.0.182`.
* Wrong port: SeedLink is 18000, GCF is 1567. Remove the source and add it again with Detect.
* Click **Reconnect** on the source, and look at the **Log** panel for the reason.

**A viewer shows only the time since the instrument was connected**

* Give it a moment: the Sources list says "Listening - fetching ... to go" while earlier data come.
* The **Log** panel says where the earlier data came from and where they begin, or why there are none.
* "its web page (port 80) is not reachable": open `http://` and the instrument's address in a web
  browser on this PC. If the page does not open, the VPN or a firewall lets only the data ports
  through, and the memory card cannot be read.
* "is not recorded on the instrument's memory card": switch on the recording of that channel in the
  instrument's own web page.
* Versions before 2.7.6 often stopped early. Install the newest version; it fills the holes of the
  last day by itself.

**Add source finds no Gecko, or its row says "No data"**

* "nothing answers on port 58772 there": the USR-W610 must be a **TCP Server** with this port, and the
  address must be that of the W610. Type `ping` and the address in a Command Prompt to test it.
* "the Gecko does not answer": the W610 is reached, but not the Gecko behind it. Check the cable, that
  the Gecko is on, and that the serial settings (speed) of the W610 are those of the Gecko's
  telemetry port.
* "a program that receives Geckos answers there": the address is that of a computer. Type the
  address of the W610.
* "another Gecko answers here": the recorder at this address has another serial number than the one you
  added (recorders exchanged, or IP addresses swapped). Remove the source and add it again.

**I added several Geckos, but only one station appears**

* They have the same station name. The Sources list and the Log say "same station name as Gecko ...".
  Give each serial number its own station name in **Settings > Gecko receiver > Naming table**.
* Two USR-W610 with the same own IP address disturb each other: give each one its own.

**The Gecko does not connect (nothing under "Gecko receiver")**

* SeismoVerse must be running (in the window or the tray).
* The USR-W610 must be a **TCP Client** to **this PC's current IP address**, port **58772** (a TCP
  Server is added with Add source instead, section 4 A).
  If the PC's IP address changed, change it in the W610 (or give the PC a fixed address).
* Firewall: the installer adds the rule "SeismoVerse". If you use other security software, allow
  SeismoVerse or TCP port 58772 there too. Check in Windows Defender Firewall > Advanced settings
  > Inbound Rules that "SeismoVerse" is enabled.
* Both devices must be on the same network (or a route must exist between them).

**Gecko recorder does not appear / port in use**

The Gecko connects to whatever program listens on port 58772 of this PC. If the **old Gecko
SeedLink service** (the Windows service "GeckoSeedLink" of the earlier Gecko setup) still runs,
it holds port 58772 (Gecko) and its own SeedLink port 18010, the Gecko stays connected to it,
and SeismoVerse shows on the **Gecko receiver** row:
`error - port 58772 is used by the old Gecko SeedLink service`.

* The first time this happens while the SeismoVerse window is open, SeismoVerse asks: *"Your Gecko
  recorder is connected to the old Gecko SeedLink service, not SeismoVerse. Stop and disable the
  old service now ...?"* Click **Stop old service**. Windows asks once for administrator permission (click Yes).
* Later, use the button **Free the port – stop the old Gecko SeedLink service** above the
  sources list, or right-click the Gecko receiver / SeedLink server row.
* The rows then show **Waiting for the port…**. Within a few seconds SeismoVerse opens the ports
  itself, the rows turn to **listening** and the Gecko connects to SeismoVerse (the W610 dials
  again by itself, usually within a minute).
* The installer does the same when its task **"Stop and disable the old Gecko SeedLink
  service..."** stays ticked (it is offered only when that service exists).
* The old service is only stopped and switched off (start type "Disabled"), not removed. To use
  it again: Windows key, type **Services**, open **Gecko SeedLink Server**, set Startup type to
  Automatic and click Start (then SeismoVerse gets the ports no more).

If the row says `port ... is in use by another program`, some other program holds the port
(another SeedLink server, a second copy of a program). Close or uninstall that program, or
choose another port in Settings (and then change it in the W610 or the other programs too).
SeismoVerse tries the port again every few seconds and takes it as soon as it is free. The log
names the busy port and the process id of the program that holds it (Task Manager, Details
tab, PID column).

**Physical units are not offered for a channel**

SeismoVerse has no StationXML for that station. Remove and re-add the source with Detect (with a
working connection to the instrument's web page), and wait until the detection finishes.

**Low disk space warning**

SeismoVerse never deletes anything. Copy old recording folders to another disk or archive, then
delete them yourself, or choose a folder on a bigger disk for new recordings.

**The window looks different from another PC**

A panel is missing or in a window of its own: click **View > Reset window layout**. Each PC
remembers its own layout; the colours, fonts and title bar are the same on every PC.

**Something else**

Look in the Log panel, or open the log file (Help > Log folder). Send the newest log file
(`seismoverse.log`) with your question.

## 14. Where SeismoVerse keeps its files

| What | Where |
|------|-------|
| Recordings (default) | `Documents\SeismoVerse\Recordings` |
| Exports (default) | `Documents\SeismoVerse\Exports` |
| Program log | `%LOCALAPPDATA%\SeismoVerse\logs\seismoverse.log` (Help > Log folder) |
| Settings and sources | `%APPDATA%\SeismoVerse\config.json` |
| Running recordings, SeedLink positions | `%APPDATA%\SeismoVerse\state.json` |
| Activation of this PC (only in copies that ask for it) | `%APPDATA%\SeismoVerse\activation.lic` |
| StationXML (instrument responses) | `%APPDATA%\SeismoVerse\stationxml` |
| SeedLink server disk buffer | `%LOCALAPPDATA%\SeismoVerse\ServerBuffer` |
| The program | `C:\Program Files\SeismoVerse` |

On a PC that ran an earlier version of the program, the folders it used before stay in use
(nothing is moved); Help > Log folder and the Open folder buttons always open the right one.
To open a folder like `%APPDATA%\SeismoVerse`, type it into the Explorer address bar. These files
belong to your Windows user. Neither SeismoVerse nor its uninstaller deletes recordings, exports,
settings or logs.

## 15. Updates

New versions are published as GitHub Releases of github.com/rohitbhutta/seismoverse-releases.
SeismoVerse looks for one once a day: a little after it starts and, while it keeps running,
every day after that, so a PC that is never restarted gets updates too (Settings > Program >
"Check for updates once a day", on by default; only the installed program, not a run from the
source folder). **Help > Check for updates...** looks at once. Nothing about the PC or its data is
sent. When it finds no newer version, its **What's new** button shows what changed in the version
you have.

**Help > What's new** shows what changed in the installed version, and in the earlier versions
below it.

When a newer version exists, the update window shows What's new and **Download and install**:
SeismoVerse downloads the installer, refuses it unless the release carries the publisher's
Ed25519 signature (made with a key that never leaves the publisher's PC) and the installer's
SHA-256 matches the signed checksum, and starts it. Windows asks for permission (the publisher may be shown as unknown:
the installer is not signed); setup closes SeismoVerse, updates it in place and opens it again.
Instruments, settings and recordings are kept; running recordings continue. **Later** asks again
at the next daily check; **Skip this version** stops the daily check from offering it (Help >
Check for updates still shows it). Without internet nothing happens; the installer can always be
copied to a PC and run by hand.

## 16. About, copyright and licences

**About** (toolbar or Help menu) shows the version. In a copy with an owner it also shows the owner, the
email addresses and the copyright: the program may not be copied, changed or passed on without the owner's written
permission, except where the law allows it.

SeismoVerse is made with Qt and other open-source parts. They belong to their own authors and keep their own
licences: **Help > Open-source licences** opens the list with the full texts.

// SeismoVerse user manual (Word). Usage: node make_manual.js <shots dir> <icon png> <out.docx> [edition]
// The edition ("main" when left out) decides the owner, the copyright, the installer's name and whether
// the manual has the activation section; shots.py wrote them into <shots dir>/editions.json.
const fs = require("fs");
const path = require("path");
const {
  Document, Packer, Paragraph, TextRun, HeadingLevel, AlignmentType, ImageRun, Table, TableRow,
  TableCell, WidthType, ShadingType, BorderStyle, LevelFormat, TableOfContents, Footer, Header,
  PageNumber, PageBreak, TabStopType, Bookmark, InternalHyperlink,
} = require("docx");

const [SHOTS, ICON, OUT, EDITION = "main"] = process.argv.slice(2);
const INFO = JSON.parse(fs.readFileSync(path.join(SHOTS, "editions.json"), "utf8"));
const VERSION = INFO.version;
const ED = INFO.editions[EDITION];
if (!ED) throw new Error(`no edition ${EDITION} in editions.json`);
const SETUP = ED.setup;
const TEAL = "1F8A7E";
const DARK = "1B2A33";
const MUTED = "5B6B73";
const FONT = "Calibri";
const MONO = "Consolas";
const CONTENT_W = 9026;           // A4 width 11906 - 2 x 1440 margins (DXA)
const MAX_IMG_PX = 600;           // content width at 96 dpi is about 602 px

// ---------------------------------------------------------------------------------------------
// inline text: **bold**, `code`
function runs(text, opts = {}) {
  const out = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) out.push(new TextRun({ text: text.slice(last, m.index), ...opts }));
    const tok = m[0];
    if (tok.startsWith("**")) out.push(new TextRun({ text: tok.slice(2, -2), bold: true, ...opts }));
    else out.push(new TextRun({ text: tok.slice(1, -1), font: MONO, size: 20, ...opts }));
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(new TextRun({ text: text.slice(last), ...opts }));
  return out;
}

const body = [];
const model = [];          // the same content for the PDF (make_pdf.py)
const chapters = [];       // [bookmark id, title] for the contents list
let listInstance = 0;
function H1(t, first = false) {
  const id = `ch${chapters.length + 1}`;
  chapters.push([id, t]);
  model.push({ k: "h1", t, id });
  body.push(new Paragraph({ heading: HeadingLevel.HEADING_1, pageBreakBefore: !first,
    children: [new Bookmark({ id, children: [new TextRun(t)] })] }));
}
const H2 = (t) => { model.push({ k: "h2", t }); body.push(new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun(t)] })); };
const H3 = (t) => { model.push({ k: "h3", t }); body.push(new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun(t)] })); };
const P = (t) => { model.push({ k: "p", t }); body.push(new Paragraph({ children: runs(t), spacing: { after: 120 } })); };
const BULLETS = (items) => { model.push({ k: "bullets", items }); items.forEach((t) => body.push(new Paragraph({ numbering: { reference: "bullets", level: 0 }, children: runs(t), spacing: { after: 60 } }))); };
function STEPS(items) {
  model.push({ k: "steps", items });
  listInstance += 1;
  items.forEach((t) => body.push(new Paragraph({ numbering: { reference: "steps", level: 0, instance: listInstance }, children: runs(t), spacing: { after: 60 } })));
}
function NOTE(t, label = "Note") {
  model.push({ k: "note", t, label });
  body.push(new Paragraph({
    children: [new TextRun({ text: label + ": ", bold: true, color: TEAL }), ...runs(t)],
    shading: { type: ShadingType.CLEAR, color: "auto", fill: "E8F4F2" },
    border: { left: { style: BorderStyle.SINGLE, size: 18, color: TEAL, space: 8 } },
    spacing: { before: 120, after: 160 }, indent: { left: 160, right: 160 },
  }));
}

function pngSize(file) {
  const b = fs.readFileSync(file);
  return { w: b.readUInt32BE(16), h: b.readUInt32BE(20), data: b };
}
let figure = 0;
function IMG(name, caption, maxW = MAX_IMG_PX) {
  const { w, h, data } = pngSize(path.join(SHOTS, name));
  const scale = Math.min(1, maxW / w);
  figure += 1;
  model.push({ k: "img", file: name, caption: `Figure ${figure}. ${caption}`, maxW });
  body.push(new Paragraph({
    alignment: AlignmentType.CENTER, keepNext: true, spacing: { before: 120, after: 60 },
    children: [new ImageRun({ type: "png", data, transformation: { width: Math.round(w * scale), height: Math.round(h * scale) },
                              altText: { title: caption, description: caption, name: name } })],
  }));
  body.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 },
    children: [new TextRun({ text: `Figure ${figure}. ${caption}`, italics: true, size: 18, color: MUTED })] }));
}

const border = { style: BorderStyle.SINGLE, size: 4, color: "B8C4C9" };
const borders = { top: border, bottom: border, left: border, right: border };
function TABLE(header, rows, widths) {
  model.push({ k: "table", header, rows, widths });
  const total = widths.reduce((a, b) => a + b, 0);
  const cols = widths.map((w) => Math.round((w / total) * CONTENT_W));
  cols[cols.length - 1] += CONTENT_W - cols.reduce((a, b) => a + b, 0);
  let keep = false;
  const cell = (t, i, head) => new TableCell({
    borders, width: { size: cols[i], type: WidthType.DXA },
    shading: head ? { fill: TEAL, type: ShadingType.CLEAR, color: "auto" } : undefined,
    margins: { top: 60, bottom: 60, left: 100, right: 100 },
    children: [new Paragraph({ keepNext: keep, children: runs(t, head ? { bold: true, color: "FFFFFF" } : {}) })],
  });
  body.push(new Table({
    width: { size: CONTENT_W, type: WidthType.DXA }, columnWidths: cols,
    rows: [(() => { keep = rows.length <= 8; return new TableRow({ tableHeader: true, children: header.map((t, i) => cell(t, i, true)) }); })(),
           ...rows.map((r, n) => { keep = rows.length <= 8 && n < rows.length - 1;
                                   return new TableRow({ cantSplit: true, children: r.map((t, i) => cell(t, i, false)) }); })],
  }));
  body.push(new Paragraph({ spacing: { after: 120 }, children: [] }));
}

// =============================================================================================
// CONTENT
// =============================================================================================
H1("1. Introduction", true);
P("**SeismoVerse** is a Windows program for **live seismic data**. It reads your instruments over the network, shows every channel live, records them to standard miniSEED files and shares all data with other computers and seismology programs.");
P("With SeismoVerse you can:");
BULLETS([
  "add an instrument or SeedLink server by typing only its **IP address** (and a port, if it is not the usual 18000);",
  "see many channels at once in **viewer windows**, with filters, spectra, spectrograms and analysis tools;",
  "**record** channels without gaps, also across network breaks and restarts of the PC;",
  "**export** any time window to miniSEED files;",
  "receive **Gecko recorders**, any number of them, added with their IP address or connecting to this PC by themselves;",
  "offer all data to other computers with its own **SeedLink server** (port 18000), including the last two days kept on disk.",
]);
H2("About this manual");
BULLETS([
  "Buttons, menus and boxes on the screen are written in **bold**, for example **Add source**.",
  "Text you type and file names are written like `10.8.0.182`.",
  "All times in SeismoVerse are **UTC**.",
  "Inside the program, press **F1** (or **Help > User guide**) for the detailed technical guide.",
]);
if (ED.owner) {
  H2("Copyright");
  P(`**${ED.copyright}**`);
  P(ED.terms);
  P(`This manual belongs to the same owner. For permission or questions write to ${ED.emails.map((e) => `**${e}**`).join(" or ")}.`);
}

// ---------------------------------------------------------------------------------------------
H1("2. Installing and updating");
H2("Install");
P((ED.activation
  ? `You get the installer **${SETUP}** from the person who gave you SeismoVerse.`
  : `Download **${SETUP}** from **github.com/rohitbhutta/seismoverse-releases** (**Releases**, the newest version is at the top).`)
  + " It works on any 64-bit Windows 11 computer and on Windows 10 version 1809 or newer (64-bit). Windows 7 and 8 are not supported.");
STEPS([
  `Run **${SETUP}**. If Windows shows **Windows protected your PC**, click **More info** and then **Run anyway** (the installer is not signed with a certificate).`,
  "Windows asks for administrator permission: click **Yes**. Setup needs it only to copy the program to `C:\\Program Files\\SeismoVerse` and to add one Windows Firewall rule. SeismoVerse itself always runs with your normal user rights.",
  "Choose whether you want a desktop icon. A Start menu icon is always made.",
  "If the old Gecko SeedLink service is installed on the PC, leave **Stop and disable the old Gecko SeedLink service** ticked, so your Gecko recorder connects to SeismoVerse (see chapter 5).",
  "At the end leave **Launch SeismoVerse** ticked and click **Finish**.",
]);
P("The firewall rule is called **SeismoVerse**. It lets Gecko recorders (port 58772) and other programs (the SeedLink server, port 18000) connect to this PC.");
if (ED.activation) {
  H2("Activate SeismoVerse (once on each PC)");
  P("At the first start SeismoVerse shows the code of your PC and asks for an activation file. Every PC has its own code and needs its own file.");
  IMG(`12_activate_${EDITION}.png`, "Activate SeismoVerse: the PC code (an example) and the button that opens the activation file.", 480);
  STEPS([
    `Click **Copy** next to the PC code and send the code to ${ED.emails.map((e) => `**${e}**`).join(" or ")}, or to the person who gave you SeismoVerse.`,
    "You get an activation file back. Its name ends in `.lic`. Save it on this PC, for example in **Downloads**. If you closed SeismoVerse in the meantime, start it again: it shows the same code.",
    "Click **Open activation file...** and choose the file. SeismoVerse starts.",
  ]);
  BULLETS([
    "Activation needs no internet on this PC. The code is made from the PC's parts and holds no personal data.",
    "Restarts, Windows updates, new versions of SeismoVerse and one changed part of the PC keep the activation. On another PC, or when several parts are new (for example the motherboard and Windows), SeismoVerse asks again: send the new code.",
    "If your activation has an end date, SeismoVerse tells you during the last 14 days. **Help > Activation...** shows the date, the PC code, and opens a new file. A recording that runs is never stopped by it, and your recordings are always kept.",
    "Each Windows user of the PC opens the file once. Keep the file: you need it again after the settings folder was deleted.",
  ]);
}
H2("Update to a new version");
STEPS([
  `Run the new **${SETUP}**. You do not need to uninstall the old version first.`,
  "If SeismoVerse is running, setup says it will be closed. Click **OK**. Recordings that were running continue by themselves when SeismoVerse starts again.",
  "Finish the setup as above.",
]);
NOTE("An update installs into the same program folder as before and keeps your instruments, settings" + (ED.activation ? ", activation" : "") + " and recordings. SeismoVerse can also download and install updates by itself (chapter 13).");
H2("Uninstall");
P("Open **Windows Settings > Apps**, choose **SeismoVerse** and click **Uninstall**. This removes the program and the firewall rule. Your recordings, exports, settings and log files are **not** deleted.");

// ---------------------------------------------------------------------------------------------
H1("3. The main window");
P("When SeismoVerse starts it connects to all your saved sources by itself. Only one SeismoVerse runs at a time: starting it again brings the open window to the front.");
IMG("01_main_window.png", "The main window: sources (left), channels (centre), log (bottom) and the status bar.");
TABLE(["Part", "What it shows"], [
  ["**Toolbar**", "Add source, Remove, Reconnect, Open viewer, Record, Export, Data server, Settings, About."],
  ["**Sources** (left)", "Your instruments and servers, the **Gecko receiver** (Gecko recorders connected to this PC), **Receive GCF** and **Receive SeedLink** (other SeismoVerse PCs that send here, one row each) and the **SeedLink server** (programs reading data from this PC). Buttons **Start**, **Stop** and **Remove** above the list."],
  ["**Channels** (centre)", "One row per channel with its rate, newest sample, latency, packets and gaps (chapter 6)."],
  ["**Log** (bottom)", "What SeismoVerse is doing, with warnings and errors. Type in the filter box to find lines."],
  ["**Status bar**", "Sources receiving, Gecko links, SeedLink clients, recording state, free disk space and the PC clock check."],
], [1, 3]);
P("The dot in front of each source and port has two colours only:");
TABLE(["Dot", "State", "Meaning"], [
  ["Green", "**Listening**", "data arrive (within the last 2 minutes)"],
  ["Red", "**Stopped**", "you stopped it (click **Start** to receive again)"],
  ["Red", "**No data** - reason", "on, but nothing arrives - for example \"No data - connecting\", \"No data - no Gecko connected\""],
], [0.7, 1.1, 2.5]);
IMG("11_sources.png", "Sources: an instrument, the Gecko receiver, two receiving ports with the computers that send here, and the SeedLink server.", 300);
P("**Stop** (above the list, or right-click) stops receiving on the selected instrument or port - the Gecko receiver, Receive GCF, Receive SeedLink or the SeedLink server; **Start** receives again. Both are saved. An instrument that sends both GCF and SeedLink is received both ways until you stop one. **Remove** (above the list or in the toolbar) removes the selected instrument, or the selected computer that sends to this PC: its channels go, its data are no longer used, and it is told to stop sending. **N of M sources receiving** counts the instruments, the Gecko recorders connected to this PC and the computers that send here; the channels of another PC keep their descriptions (site names), over GCF and over SeedLink.");
P("The panels can be moved, closed and opened again from the **View** menu. The window size and layout are remembered on each PC. **View > Reset window layout** puts the Sources and Log panels back in their standard places, as on a new PC. The **Window** menu opens a new viewer, brings an open viewer to the front or closes all viewers.");
NOTE("If the status bar says for example **PC clock 19.0 s fast - corrected**, the PC clock is wrong, but SeismoVerse still uses the correct UTC from internet time servers. To set the PC clock right: Windows Settings > Time & language > Date & time > Sync now.", "Tip");

// ---------------------------------------------------------------------------------------------
H1("4. Adding an instrument");
P("Instruments and SeedLink servers are added with their IP address. SeismoVerse finds the stations, channels, sample rates and the instrument response (StationXML) by itself.");
IMG("03_add_source.png", "Add source: type the IP address; leave the Port box empty for SeedLink on port 18000.", 520);
STEPS([
  "Click **Add source** in the toolbar (or press **Ctrl+N**).",
  "Type the **IP address**, for example `10.8.0.182`.",
  "Leave the **Port** box empty for the usual SeedLink port **18000**. Type a port only if the instrument or server uses another one (for example `16000`); it is then used exactly as typed.",
  "Click **Detect**. SeismoVerse asks the instrument what it is. Over a slow VPN this can take a minute or two; the progress lines show what it is doing.",
  "Check the result: the display name (you can change it, for example KUMARI) and the channels to read (all data channels are ticked).",
  "Click **Add**.",
]);
P("What you type decides how SeismoVerse reads the instrument:");
TABLE(["You type", "SeismoVerse reads"], [
  ["IP address, Port empty", "**SeedLink** on port **18000** (the default). Only if nothing answers there does it try GCF on port 1567, and says so."],
  ["Port `18000`", "SeedLink only."],
  ["Port `1567`", "GCF only."],
  ["Port `58772`", "A Gecko recorder only (see chapter 5)."],
  ["Any other port, e.g. `16000`", "SeedLink on that port first (any SeedLink server: an instrument, SeisComP, ringserver or another SeismoVerse), then a Gecko or GCF on that port."],
], [1.2, 3]);
H2("Why SeedLink is the best choice");
P("After a break (VPN down, PC switched off) a SeedLink instrument sends the missed data again, so viewers and recordings have **no gaps**. SeismoVerse shows the live data first and fetches the missed time in the background; the Sources list then says for example \"Listening - fetching missed data, 5 h 10 min to go\". The first time it reads a station it also fetches the instrument's last day.");
P("Use GCF (port 1567) only when SeedLink is switched off on the instrument.");
H2("Data from before the connection");
P("After you add an instrument, SeismoVerse shows its live data at once and fetches what the instrument measured before that, up to **one day** back: first the last 15 minutes, then the hour before, then the rest. An open viewer fills up by itself. How far back it can go depends on what the instrument still has:");
TABLE(["Instrument", "Where the earlier data come from"], [
  ["Any SeedLink server", "What the server still holds: a day or more, or only a few minutes (on Güralp units the size of this buffer is a setting on their web page)."],
  ["Güralp units with a web page (Minimus, Fortimus, Certimus), added with SeedLink or GCF", "Also from their **memory card**. The unit must record on its card, and its web page (port 80) must be reachable from this PC."],
  ["Older GCF digitisers that number their blocks", "The blocks the digitiser still holds."],
  ["Kelunji Gecko recorders", "The recorder itself sends what it could not send before, if it has an SD card."],
], [1.4, 3]);
P("SeismoVerse only reads; nothing on the instrument is changed. The newest minutes reach a memory card a little later, so a last small piece can appear some minutes after the rest. The **Log** panel says where the earlier data begin, or why there are none.");
H2("When detection finds nothing");
P("The notes say why: wrong address, VPN not connected, or port closed. If you know a SeedLink server is there, click **Add anyway as SeedLink**: SeismoVerse adds it with the port in the Port box (empty = 18000) and keeps trying to connect in the background.");
H2("Remove or reconnect a source");
P("Select the source in the Sources list and click **Remove**. **Reconnect** drops the connection and opens it again at once. Recordings already written are never removed.");

// ---------------------------------------------------------------------------------------------
H1("5. Gecko recorders");
P("A Gecko is connected through its USR-W610 (serial to WiFi/LAN converter). There are two ways, and both can be used at the same time. The number of Geckos is not limited, and all of them can use the **same port 58772**.");
TABLE(["", "SeismoVerse calls the Gecko", "The Gecko calls this PC"], [
  ["Set the USR-W610 to", "**TCP Server**", "**TCP Client**"],
  ["In SeismoVerse", "**Add source** with its IP address and port", "nothing to add"],
  ["Needs", "every W610 has its own fixed IP address that this PC can reach", "this PC has a fixed IP address that the W610 can reach"],
], [1.1, 1.7, 1.7]);
NOTE("**Every Gecko needs its own station name.** Two Geckos with the same name become one station and their data are mixed. SeismoVerse then says \"same station name as Gecko ...\" on its row in the Sources list, and in the Log.");
H2("Add a Gecko with its IP address and port");
P("Set up the USR-W610 of each Gecko once, in its own web page:");
TABLE(["Setting", "Value"], [
  ["Work mode / socket", "**TCP Server**"],
  ["Port", "**58772** (the same for every Gecko)"],
  ["Its own IP address", "fixed, and different for every Gecko, for example `192.168.1.51`, `192.168.1.52`, `192.168.1.53`"],
  ["Serial port", "as the Gecko's telemetry port is set (the W610 passes the data through)"],
], [1.3, 3]);
P("Then, for each Gecko:");
STEPS([
  "Click **Add source**. Type its **IP address**, and `58772` in the **Port** box.",
  "Click **Detect**. SeismoVerse shows the serial number, the site and the channels.",
  "Look at **Station name** (network, station, location). If another instrument uses the name already, a red line says so: type another station name, for example `GK02`.",
  "Click **Add**. The Gecko gets a row of its own in the Sources list, with Start, Stop and Remove.",
]);
IMG("03b_add_gecko.png", "Add source with a second Gecko: its station name is used already, so it needs another one.", 480);
BULLETS([
  "When the line breaks, SeismoVerse calls the Gecko again by itself. A Gecko with an SD card then sends what it could not send.",
  "If the Gecko is switched off now, click **Add anyway as Gecko**: SeismoVerse keeps calling it.",
  "If a Gecko gets a new IP address, add it again with the new one. SeismoVerse recognises the serial number and asks whether to use the new address.",
  "Several Geckos behind **one** public IP address (one router) need a different outside port each, set up in the router. Type that port in the Port box.",
  "Add a Gecko on one PC only. Other PCs get its data from that PC (Data server).",
]);
H2("A Gecko that calls this PC");
P("Set up the USR-W610 once, in its own web page:");
TABLE(["Setting", "Value"], [
  ["Work mode / socket", "**TCP Client**"],
  ["Server address", "the IP address of **this PC**"],
  ["Server port", "**58772**"],
  ["Serial port", "as the Gecko's telemetry port is set (the W610 passes the data through)"],
], [1.3, 3]);
P("To find this PC's IP address, open a Command Prompt and type `ipconfig`; use the IPv4 Address of the network the W610 is on. Give the PC a fixed IP address (or a DHCP reservation in the router), otherwise the W610 cannot find it after the address changes.");
P("Nothing else is needed on the PC. The Gecko appears in the Sources list under **Gecko receiver :58772** with its serial number and site name, and its channels appear in the channels table. More Geckos: set up each W610 the same way, each with its own IP address, and give each Gecko its own station name in **Settings > Gecko receiver > Naming table** (by serial number).");
NOTE("If the old Gecko SeedLink service still runs on this PC, the Gecko connects to it instead and the Gecko receiver row says that port 58772 is used by the old service. SeismoVerse offers to stop it: click **Stop old service** (Windows asks once for administrator permission). See chapter 14.");

// ---------------------------------------------------------------------------------------------
H1("6. The channels table");
P("Every channel SeismoVerse receives has one row: **View** (tick to show it), Channel (NET.STA.LOC.CHA), Description (the site name), Rate (samples per second), Latest sample (UTC), Latency, Packets, Gaps and Source.");
P("**Latency** is how old the newest sample is. The colour of the row tells you at a glance:");
TABLE(["Colour", "Meaning"], [
  ["Green", "receiving: the newest data is fresh"],
  ["Amber", "late: no new data for up to 5 minutes"],
  ["Red", "no data for more than 5 minutes: check the instrument, the VPN or the network"],
], [1, 3]);
P("A slow channel (for example 5 samples per second) sends a packet only every minute or so; SeismoVerse allows for that. Use the filter box to find channels, **Tick all** / **Untick all** for the listed channels, and click a column title to sort.");
H2("Opening channels in a viewer");
BULLETS([
  "tick channels and click **Open viewer** (or **Ctrl+Shift+N**): a new viewer with those channels;",
  "**double-click** a channel: a viewer with that channel alone;",
  "right-click selected channels: **Open in a new viewer** or **Add to viewer**;",
  "**drag** channels from the table into an open viewer;",
  "in the Sources list, right-click a source or station: **Open in a viewer**.",
]);

// ---------------------------------------------------------------------------------------------
H1("7. Viewer windows");
P("A viewer is a window of its own with its own taskbar button. Open as many as you like, with any channels; the same channel can be in several viewers with different settings. Closing a viewer closes only that viewer, never SeismoVerse.");
IMG("04_viewer.png", "A viewer with four channels. The label box on the left shows the site name on top.");
H2("The label box");
P("On the left of every trace a box shows, from top to bottom:");
STEPS([
  "the **site name** (for example KUMARI or NAGDHANIBA), in bold;",
  "the **station** (NET.STA), or the label you gave the channel;",
  "the **location and channel** (for example 0J.HNZ);",
  "the **units** (counts, m/s, m/s² or g), or the channel's scale factor.",
]);
P("The colours follow the component: **Z green, N red, E sky blue**, others blue. The box of the channel under the mouse is drawn in full colour.");
P("**Wider or narrower:** put the mouse on the right edge of this column and drag it left or right, for example to read a long site name. Double-click the edge for the standard width. Each viewer keeps its own width.");
H2("The bar above the traces");
TABLE(["Control", "What it does"], [
  ["**Channels**", "tick which channels this viewer shows"],
  ["**Time** (two arrow buttons)", "the time scale in pixels per second: expand or squash the traces in time, up to one day in the window"],
  ["**Amplitude** - ×1 +", "makes every trace larger or smaller (keys Up / Down, or the mouse wheel)"],
  ["**Filter**", "switch the filter of the window on or off (key **F**); the arrow chooses the filter: default band-pass, ready-made filters, your saved filters, or **Design...** (Ctrl+F). Filters change only the display, never recorded data."],
  ["**Units**", "Counts, physical units (m/s, m/s²) or acceleration in **g**"],
  ["**Scale**", "Common per instrument, Common for all channels, Auto (each trace fills its row), Fixed, or Per pixel (1:N)"],
  ["**Remove mean** / **Null**", "centre each trace on zero / fix each trace's offset at its mean now (key **N**)"],
  ["**The eye**", "show or hide the details line above each trace (key **I**)"],
  ["**Time cursors** / **Ampl cursors**", "two lines to measure time (and frequency) or amplitude differences"],
  ["**Live** / **Paused**", "Live follows the newest data. A paused viewer goes live by itself after 2 minutes without mouse use."],
], [1.3, 3]);
H2("Using the mouse");
TABLE(["Mouse", "Action"], [
  ["Wheel", "larger / smaller traces (stays live)"],
  ["Shift + wheel", "shorter / longer time window"],
  ["Ctrl + wheel", "scroll back / forward in time (pauses)"],
  ["Shift + drag", "move in time (pauses)"],
  ["Double-click", "live again"],
  ["Drag", "select a time range on the channels from where you start to where you let go"],
  ["Ctrl + drag", "select exactly two channels (for a calibration check)"],
  ["Right-click", "the channel menu (below)"],
], [1.2, 3]);
H2("What you can do with a selection");
P("After a drag a menu opens. Every item works on the selected channels only:");
BULLETS([
  "**Save... (miniSEED)** - export the selection; **Zoom In** - show only the selection;",
  "**Save on selection** - when ticked, every new selection is saved at once;",
  "**Spectrum...**, **PSD in Acceleration Units**, **PSD in Velocity Units** - power spectral density;",
  "**Peak values** - peak, peak-to-peak, RMS, and for acceleration channels the peak in g and the peak velocity;",
  "**Relative Orientation** - the angle between the horizontal sensors of two stations;",
  "**Strong-motion analysis...** - PGA, PGV, PGD, RMS, Arias intensity, CAV, 5-95 % duration, predominant period and response spectra;",
  "**Sinewave / Step / Broadband Noise Calibration...** - calibration checks (below);",
  "**External tools** - start your own programs with the selected data as miniSEED files.",
]);
H2("The channel menu (right-click)");
TABLE(["Entry", "Key", "What it does"], [
  ["Colour...", "C", "the trace colour"],
  ["Scale...", "S", "a scale factor for this channel, its station or the whole viewer"],
  ["Scale others to match", "Ctrl+S", "every other channel is scaled to look as high as this one"],
  ["Details...", "D", "mean, minimum, maximum and RMS of the visible data; offsets"],
  ["Filter", "", "a filter for this channel only"],
  ["Offset", "Z", "follow Remove mean, Null now, or Zero"],
  ["Spectrogram", "P", "a colour spectrogram under the trace"],
  ["Label...", "", "a name for the channel, shown in its label box"],
  ["Calibration...", "", "counts per m/s or m/s² for a channel without StationXML"],
  ["Remove from this viewer", "Del", ""],
], [1.6, 0.6, 3]);
P("The viewer menu also offers background colour, lane lines (L), overlay of all channels in one row (O), clean display (K), traces that may overlap (Shift+O), sorting, window title, clear window (Ctrl+Del), full screen without caption (F11), duplicate (Ctrl+D), print (Ctrl+Shift+P) and save picture. **Help > Viewer keys and mouse** lists every key.");
H2("Filter design");
P("**Design...** opens the filter design. The **high-pass** part is drawn in red and the **low-pass** part in green; each can be on or off, with its corner in Hz or seconds and its order (1 to 8). Both on is a band-pass. Click or drag in the graph with the left mouse button to move the high-pass corner, with the right button to move the low-pass corner. **Save...** keeps a design under a name for every viewer.");
H2("Calibration checks");
P("These compare the calibration signal fed into a sensor with the sensor's output. Both channels must be in the viewer, and the calibration signal must be switched on at the instrument (SeismoVerse does not switch it on). Select the time of the calibration, choose the check, pick the two channels and press **Calculate** - or Ctrl+drag from the calibration channel to the sensor channel.");
TABLE(["Check", "Calibration signal", "What you get"], [
  ["Sinewave", "a sine", "frequency, sensitivity at that frequency and phase"],
  ["Step", "a square wave", "accelerometer: the settled gain; seismometer: natural period and damping"],
  ["Broadband noise", "noise", "gain, phase and coherence over frequency"],
], [1, 1, 2.5]);
P("For results in physical units enter the calibration channel's **microvolts per count**, the **calibration resistor** (ohm) and the **coil constant** from the calibration sheets. SeismoVerse keeps them for the station.");
H2("History and missed data");
BULLETS([
  "A viewer can show up to **one day**, also of times before SeismoVerse was started.",
  "Older times are read from your recordings and from the SeedLink server's disk buffer (the last 2 days of every channel), also when nothing is being recorded.",
  "When missed data come after a break, or after an instrument was added, an open viewer draws it into the gap within about two seconds. You do not need to reopen the viewer.",
]);

// ---------------------------------------------------------------------------------------------
H1("8. Recording");
P("Click **Record** (or **Ctrl+R**). The Recordings window lists all recordings at the top and starts new ones at the bottom. From a viewer, **Record these channels** opens it with that viewer's channels ticked.");
IMG("05_record.png", "The Recordings window: running recordings (top) and a new recording (bottom).", 540);
STEPS([
  "**Name**: any name, for example \"Kumari March 2026\".",
  "**Folder**: where the files go. Default: `Documents\\SeismoVerse\\Recordings`.",
  "**Channels**: all channels (also channels that appear later), or only the channels you tick. The list shows each channel's sample rate.",
  "**Sample rate**: **Original sample rate** (every channel exactly as its instrument sends it) or **Custom sample rate** with the rate you type, for example 20 sps. Channels faster than it are low-pass filtered (nothing aliases) and resampled down to it, into a folder of their own (`<folder>\\20 sps`). A custom rate **cannot be higher** than an instrument's rate: a **red** note names those channels and **Start recording** stays off until you lower the rate or untick them (**Untick them**).",
  "**File length**: 15, 30 or 60 minutes. Files start on the clock (UTC), for example 10:00, 11:00.",
  "**Files**: one file per channel, or one file per station with all its channels.",
  "Click **Start recording**.",
]);
IMG("05b_record_custom.png", "Custom sample rate 150 sps: one channel sends only 100 sps, so the red note names it and Start recording stays off until the rate is lowered or the channel is unticked.", 540);
H2("Where the files go");
P("The folders are **Year > Month > Day > Project > Hour**:");
P("`<folder>\\2026\\03\\14\\KUMARI\\10\\WB.KUM.0J.HNZ_20260314_1000_1100.mseed` (one file per channel)");
P("`<folder>\\2026\\03\\14\\KUMARI\\10\\WB.KUM_20260314_1000_1100.mseed` (one file per station)");
P("The **project** is the site name of the instrument, the one on top of its label box in the viewer. An instrument without a site name uses its station code (WB.KUM). Days and hours are **UTC**, not local time. Recordings of SeismoVerse 2.7.7 and older stay in their old folders (`<folder>\\WB.KUM\\2026-03-14`); the viewers and the export read both.");
P("The name of the file holds the date and the start and end time of the file (UTC). The files are standard **miniSEED**, written exactly as the instrument sent the data. `recording_log.txt` in the folder lists starts, stops, new files, gaps and link breaks.");
H2("Important");
BULLETS([
  "**A recording runs until you stop it.** Select it and click **Stop...**. The files stay.",
  "**SeismoVerse never deletes recordings.** When the disk is nearly full (less than 5 GB or 5 % free) it warns you in the log and the status bar; move old files to another disk yourself.",
  "**Recordings survive restarts.** If SeismoVerse is closed, crashes or Windows restarts, every running recording continues when SeismoVerse runs again. SeedLink instruments then send the data that was missed, and it is written into the right files.",
  "Tick **Start SeismoVerse when I log in to Windows** in Settings so this happens without you.",
  "**Open folder** shows the files of a recording in Explorer.",
]);

// ---------------------------------------------------------------------------------------------
H1("9. Exporting a time window");
P("Click **Export** (or **Ctrl+E**).");
IMG("06_export.png", "The Export window.", 480);
STEPS([
  "Tick the channels.",
  "Choose the start and end time (UTC), or use **Last 10 min**, **Last 1 h** or **The view's range**.",
  "Choose **One file per channel** or **One file with all channels**.",
  "Choose the folder (default `Documents\\SeismoVerse\\Exports`) and click **Export**.",
]);
P("SeismoVerse takes the data from your recordings first and, for anything not recorded, from the live data in memory and the disk buffer. It writes miniSEED files plus a report with the number of samples and any gaps per channel.");

// ---------------------------------------------------------------------------------------------
H1("10. Sharing data with other computers");
P("SeismoVerse offers every channel it receives over **SeedLink**, so other computers and seismology programs (SeismoVerse, SeisComP, Swarm, ObsPy) can read it at the same time. Click **Data server** in the toolbar to see and change it.");
IMG("07_data_server_seedlink.png", "Data server, SeedLink tab: state, disk buffer, this PC's address and connected programs.", 470);
H2("SeedLink over TCP (port 18000, on)");
BULLETS([
  "In the other program add a SeedLink source: on this PC `127.0.0.1`, port **18000**; from another PC: **this PC's IP address**, port **18000**.",
  "In another SeismoVerse simply use **Add source** with this PC's IP address.",
  "The tab shows whether the server runs, this PC's addresses, the connected programs and what happened (Control).",
  "**Keep on disk** (default **2 days**): every packet is also kept on disk, so a computer that was switched off for hours - even while SeismoVerse restarted - gets everything it missed when it connects again. It uses about 1.5 GB per day with 38 instruments. Old files are removed by themselves; your recordings are never touched.",
]);
H2("Two SeismoVerse PCs");
P("PC 1 has the instruments; PC 2 should show the same channels. Both PCs need SeismoVerse 2.7.0 or newer. PC 1 sends with **GCF over UDP** (like the earlier viewer's My Server) or **SeedLink over TCP** - both tabs have **Find SeismoVerse PCs** and **Send to a computer**.");
STEPS([
  "On **PC 1**: Data server > **Send - GCF over UDP** (tick **Send all data to other computers on the network (GCF over UDP)** and press **Apply**) or **Send - SeedLink over TCP**.",
  "Same tab: click **Find SeismoVerse PCs**. The list shows every SeismoVerse PC on the network with its **address**, **computer name**, whether it receives, and its stations. Select PC 2 and click **Send to this PC**. A PC on another network (VPN, another router) is not found this way: type its address in **Send to a computer**.",
  "If PC 2 does not receive yet, **PC 2 asks its user** \"... wants to send all its data to this PC. Receive it?\" - click **Yes** on PC 2 (or select **Receive GCF** / **Receive SeedLink** in its Sources panel and click **Start**).",
  "Within seconds PC 2's Sources panel shows PC 1 under **Receive GCF :1567** (or **Receive SeedLink :18000**) with a green **Listening**, and its status bar **Receive GCF :1567 - 1 computer**.",
]);
IMG("08_data_server_seedlink_send.png", "Data server, SeedLink tab: Send to a computer, and the computers this PC sends to.", 470);
H2("Ending a link - on either PC");
BULLETS([
  "On **PC 1**: select PC 2 in the tab's list and click **Remove**. PC 2 is told and drops PC 1 and its channels at once.",
  "On **PC 2**: select PC 1 in the Sources panel and click **Remove**. Its channels go, its data are no longer used, and PC 1 takes PC 2 out of its list.",
  "To start again, send from PC 1 again: PC 2's user is asked (not within 30 minutes of the removal).",
]);
H2("GCF to one PC and SeedLink to another");
P("PC 1 can send GCF over UDP to PC 2 and SeedLink over TCP to PC 3 at the same time: add PC 2 in the GCF tab and PC 3 in the SeedLink tab. With SeedLink, PC 1 opens the TCP connection, so only PC 3's port 18000 has to be reachable - for example over a VPN or a forwarded port; nothing is lost, and after an outage PC 3 gets what it missed from PC 1's disk buffer. PC 3 asks its user once for each PC that sends; only the PCs you said Yes to are taken, and their data never replace a channel PC 3 gets from its own instruments. Another SeedLink program cannot take data sent to it (the list says **not SeismoVerse**): there, add PC 1 as a SeedLink source instead.");
BULLETS([
  "Addresses that cannot be the other PC - this PC, its **router** such as 192.168.1.1, a network address - are refused with the reason. PC 1's Clients list (GCF tab) says for each computer what answers there: **receives**, **its Receive is OFF**, **no SeismoVerse answers here**, **this is the ROUTER** or **18000 is the SeedLink port**.",
  "The channels keep their own names: KA.KAND.0J.HNZ on PC 1 is KA.KAND.0J.HNZ on PC 2. Open them in a viewer, record them; PC 2's own servers send them on.",
  "A channel PC 2 already receives from its own instrument is not taken from the network, so no data come twice and nothing is sent back and forth.",
  "Over GCF a lost datagram is not sent again. For a PC that must catch up after outages use SeedLink.",
]);
H2("Send - GCF over UDP (port 1567, off)");
P("For another SeismoVerse (above) or the earlier viewer on another computer. Tick **Send all data to other computers on the network (GCF over UDP)** and press **Apply**. On the other computer, in Network Control > **My Client**, tick **Receive UDP data**, add a UDP server with **this PC's IP address:1567**, then right-click it > **GCFPING** (answer **GCFACKN**) and **GCFSEND:B**. **Packet format**: keep **version 45** (numbered like the instruments' datagrams); **version 40** only for an older receiver that shows no data. **Channels up to 0** sends only the status blocks. The window shows **Clients** (with a **Time-out**: seconds left for a computer that asks, **None** for one added by hand), **Block Tx** (every datagram sent, with its number) and **Control**, like the earlier viewer's My Server page. If another program already uses port 1567 on this PC, choose another port (for example 1568) and use that on the other computer.");
IMG("08_data_server_gcf.png", "Data server, Send tab: Send to a computer, and the Clients list with one computer added by hand.", 340);
H2("Sending to a computer by hand");
P("Normally the other computer asks for the data and appears in **Clients** by itself. To send all data to a computer **without it asking first**:");
STEPS([
  "On the **Send** tab, type the other computer's **IP address** in **Send to a computer**, for example `192.168.1.20` (or `192.168.1.255` for every computer of that network).",
  "Leave **Port** empty for **1567**, or type the port the other computer listens on.",
  "Click **Add**. The computer is saved at once and appears in **Clients** as **(added by hand)**.",
]);
BULLETS([
  "It gets every data block from now on, as long as the GCF server is on. If the server is off, SeismoVerse asks whether to switch it on; otherwise the list says **waiting: the GCF server is off**.",
  "**Edit...** changes the address or port of the selected computer.",
  "It stays in the list, also after SeismoVerse restarts, and is never dropped for being idle.",
  "To stop it, select it in **Clients** and click **Remove**. Computers that asked by themselves cannot be removed this way: they stop when they stop asking.",
  "**Control** shows when a computer was added, removed or asked to stop.",
]);
NOTE("The other program must accept data on that port without asking for it first. If it ignores the data, add this PC as a server in that program instead (see above).");
P("The **SeedLink over TCP** tab has **Send to a computer** too (2.7.0), for other SeismoVerse PCs - see above.");

// ---------------------------------------------------------------------------------------------
H1("11. Settings");
P("Click **Settings** (or **Ctrl+,**). Changes take effect when you click **OK**; ports are reopened at once.");
IMG("09_settings.png", "Settings, Gecko receiver tab.", 460);
TABLE(["Tab", "What you can set"], [
  ["**Gecko receiver**", "on/off, the TCP port(s) (default 58772), and a naming table to give a Gecko's data other network, station or location codes (also for the Geckos of Add source)"],
  ["**SeedLink server**", "on/off, listen address (0.0.0.0 = all networks, 127.0.0.1 = this PC only), port (default 18000), organization name"],
  ["**Recording**", "default folder, file length, one file per channel or per station"],
  ["**Display**", "minutes of live data kept in memory, dark or light colours, default time window"],
  ["**Program**", "keep running in the tray when the window is closed, start minimized, start when you log in to Windows, reopen the viewers that were open"],
], [1.2, 3]);
NOTE("If you change the Gecko port, change the USR-W610 to the same port. If you change the SeedLink server port, change it in the other programs too.");

// ---------------------------------------------------------------------------------------------
H1("12. The tray icon and quitting");
P("SeismoVerse has an icon in the notification area next to the clock. When **Closing the window keeps SeismoVerse running in the tray** is on (the default), closing the window does **not** stop SeismoVerse: data keeps coming in, recordings keep running and the SeedLink server keeps serving.");
P("Right-click the tray icon for **Show SeismoVerse**, **Recording...** and **Quit**. Only **Quit** (here, **File > Quit** or **Ctrl+Q**) stops SeismoVerse completely. Running recordings then pause and continue when SeismoVerse starts again.");
H2("About SeismoVerse");
P(ED.owner
  ? "**About** in the toolbar shows the program's name and version, its owner, the email addresses and the copyright."
  : "**About** in the toolbar shows the program's name and its version.");
IMG(ED.owner ? `02_about_${EDITION}.png` : "02_about.png", "About SeismoVerse.", ED.owner ? 420 : 360);
P("SeismoVerse is made with Qt and other open-source parts, which keep their own licences. **Help > Open-source licences** shows them.");

// ---------------------------------------------------------------------------------------------
H1("13. Getting updates");
P("New versions of SeismoVerse are published on GitHub, and SeismoVerse can download and install them by itself, on any computer with internet access. When it looks for a new version, nothing about your PC, your instruments or your data is sent.");
H2("The daily check");
BULLETS([
  "Once a day it looks for a newer version: a little after SeismoVerse starts, and every day while it keeps running (a computer that is never restarted gets updates too). **Settings > Program > Check for updates once a day** switches this on or off (on by default).",
  "A window opens only when a newer version exists. Without internet nothing happens.",
]);
H2("Check now");
P("**Help > Check for updates...** looks at once and tells you the result: either that you have the newest version (its **What's new** button shows what changed in it), or the update window below.");
P("**Help > What's new** shows what changed in the version you have, and in the earlier versions below it.");
IMG("10_update.png", "An update is available (example).", 460);
H2("Install an update");
STEPS([
  "Read **What's new** and click **Download and install**.",
  "SeismoVerse downloads the installer and checks that it is the publisher's own: it must carry the publisher's signature and match its checksum. A damaged, changed or foreign installer is refused and nothing is installed.",
  "Windows asks for permission: click **Yes**. The window may show the publisher as unknown, because the installer is not signed with a certificate.",
  "SeismoVerse closes, is updated and opens again by itself. Your instruments, settings and recordings are kept, and running recordings continue.",
]);
BULLETS([
  "**Later** closes the window; the next daily check offers the update again.",
  "**Skip this version** stops the daily check from offering this version. **Help > Check for updates...** still shows it.",
  "A computer without internet can be updated by hand: copy the new installer to it and run it (chapter 2).",
]);

H1("14. Troubleshooting");
TABLE(["Problem", "What to do"], [
  ...(ED.activation ? [
    ["The activation file is refused", "The window says why. \"for another PC\": the file was made for another PC code; send the code shown on this PC. \"The date of this PC is before...\": set the right date in Windows. \"not made for SeismoVerse, or it was changed\": ask for a new file and send it as an attachment, not as pasted text."],
    ["SeismoVerse asks for activation again", "Another Windows user is signed in, the settings folder was deleted, the activation has ended, or the PC has got new parts. Open the same file again; if it is refused, send the PC code shown."],
  ] : []),
  ["The other SeismoVerse PC gets nothing (Block Tx counts blocks)", "On PC 1 look at Data server > Send > Clients, column **Last request**. \"this is the ROUTER\" or \"no SeismoVerse answers here\": the address is wrong (192.168.1.1 is usually the router) - remove it, click **Find SeismoVerse PCs** and **Send to this PC**. \"its Receive is OFF\": click **Yes** on PC 2's question, or tick Receive there. Find shows nothing: both PCs need 2.6.0 or newer on the same network (a guest Wi-Fi may keep PCs apart)."],
  ["An instrument shows no data (amber or red)", "Check that the VPN is connected (SeismoVerse reconnects by itself and fetches the missed data). Test the address with `ping 10.8.0.182` in a Command Prompt. Check the port (SeedLink 18000, GCF 1567). Click **Reconnect** and read the reason in the **Log**."],
  ["A viewer shows only the time since the instrument was connected", "Wait while the Sources list says \"Listening - fetching ... to go\". Then read the **Log** panel: it says where the earlier data begin, or why there are none. If the instrument's web page does not open in a web browser on this PC, its memory card cannot be read."],
  ["Add source finds no Gecko", "The USR-W610 must be a **TCP Server** with port **58772**, and the address must be that of the W610. If SeismoVerse says that the Gecko does not answer, check the cable and the serial settings (speed) of the W610."],
  ["Several Geckos, but only one station appears", "They have the same station name. Give each serial number its own in **Settings > Gecko receiver > Naming table**. Two W610 must not have the same own IP address either."],
  ["A Gecko that calls this PC does not connect", "SeismoVerse must be running (window or tray). The USR-W610 must be a **TCP Client** to this PC's current IP address, port **58772**. Check that the Windows firewall rule **SeismoVerse** is enabled, and allow SeismoVerse in other security software."],
  ["Gecko receiver says the port is used by the old Gecko SeedLink service", "Click **Free the port - stop the old Gecko SeedLink service** above the Sources list (or right-click the Gecko receiver row). Within a few seconds SeismoVerse opens the port and the Gecko connects (the W610 dials again within about a minute). The old service is only switched off, not removed."],
  ["A port is in use by another program", "Close that program, or choose another port in Settings (and change it in the W610 or other programs too). SeismoVerse tries again every few seconds; the log names the program's process id."],
  ["Physical units are not offered", "SeismoVerse has no StationXML for that station. Remove the source and add it again with **Detect**, and wait until detection finishes."],
  ["Low disk space warning", "SeismoVerse never deletes anything. Copy old recording folders to another disk, then delete them yourself, or record to a folder on a bigger disk."],
  ["The update check says there is no connection", "Check the internet connection of this PC. A network that blocks github.com also blocks updates: download the installer on another computer and run it here."],
  ["The window looks different from another PC (a panel is missing or in a window of its own)", "Click **View > Reset window layout**. Each PC remembers its own layout; the colours, fonts and title bar are the same on every PC."],
  ["Something else", "Look in the **Log** panel, or open **Help > Log folder** and send the newest log file (`seismoverse.log`) with your question."],
], [1.3, 3]);

// ---------------------------------------------------------------------------------------------
H1("15. Files and folders");
P("SeismoVerse keeps its files in these folders of your Windows user:");
TABLE(["What", "Where"], [
  ["Recordings (default)", "`Documents\\SeismoVerse\\Recordings`"],
  ["Exports (default)", "`Documents\\SeismoVerse\\Exports`"],
  ["Program log", "`%LOCALAPPDATA%\\SeismoVerse\\logs\\seismoverse.log` (Help > Log folder)"],
  ["Settings and sources", "`%APPDATA%\\SeismoVerse\\config.json`"],
  ["Running recordings, SeedLink positions", "`%APPDATA%\\SeismoVerse\\state.json`"],
  ...(ED.activation ? [["Activation of this PC", "`%APPDATA%\\SeismoVerse\\activation.lic`"]] : []),
  ["StationXML (instrument responses)", "`%APPDATA%\\SeismoVerse\\stationxml`"],
  ["SeedLink server disk buffer", "`%LOCALAPPDATA%\\SeismoVerse\\ServerBuffer`"],
  ["The program", "`C:\\Program Files\\SeismoVerse`"],
], [1.3, 3]);
P("To open a folder like `%APPDATA%\\SeismoVerse`, type it into the Explorer address bar. Neither SeismoVerse nor its uninstaller deletes recordings, exports, settings or logs.");
NOTE("On a PC that ran an earlier version of the program, the folders it used before stay in use, so nothing had to be moved. **Help > Log folder** and the **Open folder** buttons of the Recordings and Export windows always open the right folder.");

// ---------------------------------------------------------------------------------------------
H1("Appendix: keyboard shortcuts");
H2("Main window");
TABLE(["Key", "Action"], [
  ["Ctrl+N", "Add source"], ["Ctrl+Shift+N", "Open viewer with the ticked channels"], ["Ctrl+R", "Record"],
  ["Ctrl+E", "Export"], ["Ctrl+,", "Settings"], ["F1", "User guide"], ["Ctrl+Q", "Quit SeismoVerse"],
], [1, 3]);
H2("Viewer windows");
TABLE(["Key", "Action"], [
  ["Up / Down", "amplitude larger / smaller"], ["Left / Right", "window length"],
  ["Ctrl+Left / Right", "scroll in time"], ["Home", "amplitude ×1 (Per pixel: fit the zoom)"],
  ["Space / Pause", "live"], ["F", "filter on / off"], ["Ctrl+F", "filter design"],
  ["N", "null offsets"], ["Z", "zero offset"], ["P / Ctrl+P", "spectrogram / all spectrograms"],
  ["S / Ctrl+S", "scale / scale others to match"], ["1 / Ctrl+1", "scale ×1 / all ×1"],
  ["D", "details"], ["C", "colour"], ["I", "details above the traces (the eye)"],
  ["L", "lane lines"], ["O", "overlay"], ["K", "clean display"], ["Shift+O", "traces may overlap"],
  ["Del / Ctrl+Del", "remove channel / clear window"], ["F5", "redraw"], ["F11", "full screen without caption"],
  ["Ctrl+D", "duplicate the viewer"], ["Ctrl+Shift+P", "print"], ["Ctrl+W", "close the viewer"],
], [1, 3]);

// =============================================================================================
// COVER and DOCUMENT
// =============================================================================================
const icon = fs.readFileSync(ICON);
const cover = [
  new Paragraph({ spacing: { before: 2200 }, alignment: AlignmentType.CENTER,
    children: [new ImageRun({ type: "png", data: icon, transformation: { width: 150, height: 150 },
                               altText: { title: "SeismoVerse", description: "SeismoVerse icon", name: "icon" } })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 400, after: 120 },
    children: [new TextRun({ text: "SeismoVerse", bold: true, size: 72, color: DARK, font: FONT })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 120 },
    children: [new TextRun({ text: "User Manual", size: 40, color: TEAL, font: FONT })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 1600 },
    children: [new TextRun({ text: "Live seismic data acquisition, viewing and recording", size: 24, color: MUTED, font: FONT })] }),
  new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 80 },
    children: [new TextRun({ text: `Version ${VERSION}`, size: 24, color: DARK })] }),
  new Paragraph({ alignment: AlignmentType.CENTER,
    children: [new TextRun({ text: "December 2026", size: 22, color: MUTED })] }),
  ...(ED.copyright ? [new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 500 },
    children: [new TextRun({ text: ED.copyright, size: 20, color: MUTED })] })] : []),
];
const toc = [
  new Paragraph({ children: [new TextRun({ text: "Contents", bold: true, size: 36, color: TEAL, font: FONT })], spacing: { after: 240 } }),
  ...chapters.map(([id, title]) => new Paragraph({ spacing: { after: 100 },
    children: [new InternalHyperlink({ anchor: id, children: [new TextRun({ text: title, color: DARK, size: 24 })] })] })),
  new Paragraph({ spacing: { before: 240 }, children: [new TextRun({ text: "Click a chapter to go to it.", italics: true, size: 18, color: MUTED })] }),
];
fs.writeFileSync(OUT.replace(/\.docx$/, ".json"), JSON.stringify({ version: VERSION, copyright: ED.copyright, owner: ED.owner, chapters, model }, null, 1));

const footer = new Footer({ children: [new Paragraph({
  border: { top: { style: BorderStyle.SINGLE, size: 4, color: "B8C4C9", space: 6 } },
  tabStops: [{ type: TabStopType.RIGHT, position: CONTENT_W }],
  children: [new TextRun({ text: `SeismoVerse ${VERSION} - User Manual${ED.owner ? ` - \u00a9 ${ED.owner}` : ""}`, size: 18, color: MUTED }),
             new TextRun({ children: ["\tPage ", PageNumber.CURRENT], size: 18, color: MUTED })],
})] });

const page = { size: { width: 11906, height: 16838 }, margin: { top: 1440, bottom: 1440, left: 1440, right: 1440 } };
const doc = new Document({
  creator: "SeismoVerse", title: "SeismoVerse User Manual", description: `SeismoVerse ${VERSION} user manual`,
  styles: {
    default: { document: { run: { font: FONT, size: 22, color: "222222" }, paragraph: { spacing: { line: 276 } } } },
    paragraphStyles: [
      { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 36, bold: true, color: TEAL },
        paragraph: { spacing: { before: 0, after: 200 }, keepNext: true, outlineLevel: 0 } },
      { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 28, bold: true, color: DARK },
        paragraph: { spacing: { before: 280, after: 120 }, keepNext: true, outlineLevel: 1 } },
      { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { font: FONT, size: 24, bold: true, color: DARK },
        paragraph: { spacing: { before: 200, after: 80 }, keepNext: true, outlineLevel: 2 } },
    ],
  },
  numbering: { config: [
    { reference: "bullets", levels: [{ level: 0, format: LevelFormat.BULLET, text: "•", alignment: AlignmentType.LEFT,
      style: { paragraph: { indent: { left: 540, hanging: 300 } } } }] },
    { reference: "steps", levels: [{ level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT,
      style: { paragraph: { indent: { left: 540, hanging: 360 } } } }] },
  ] },
  sections: [
    { properties: { page }, children: cover },
    { properties: { page }, footers: { default: footer }, children: [...toc] },
    { properties: { page }, footers: { default: footer }, children: body },
  ],
});
Packer.toBuffer(doc).then((buf) => { fs.writeFileSync(OUT, buf); console.log("written", OUT, buf.length, "bytes"); });

# SeismoVerse: toolkit

The Claude skills, plugins and programs chosen for this project, and when to use each.
Last reviewed: 2026-12-22

## Use for this project
| Tool | Kind | Use it when |
|---|---|---|
| `superpowers:brainstorming`, then `superpowers:writing-plans` | skill | A new feature or a change in behaviour: agree on the design and the plan before any code |
| `superpowers:test-driven-development` | skill | Writing the code: every module already has a test file, so start with the test |
| `superpowers:systematic-debugging` | skill | A link drops, data has gaps, a test fails: find the cause before changing code |
| `context7` | connector | Looking up PySide6, pyqtgraph, PyInstaller or Inno Setup; check that the answer fits Qt 6.12 |
| `embedded-debug:net` | skill | An instrument sends something unexpected: capture and read its packets with Wireshark |
| `code-review` | skill | Before each commit of more than a few lines |
| `security-review` | skill | Changes to anything that opens a port, reads network data, updates the program or checks a signature |
| `superpowers:verification-before-completion` | skill | Before saying that something works: run the test or the build and read the result |
| `computer-use` | connector | Looking at the real program on the Windows desktop when offscreen screenshots are not enough |
| `anthropic-skills:docx`, `anthropic-skills:pdf` | skill | Checking the finished manual. Its text is changed in `tools/manual/make_manual.js`, never in the Word file |

## Useful once you sign in
- **GitHub command line (`gh`)**: `installer/publish.py` needs it to publish a release. Sign in once per PC
  with `gh auth login`. This is separate from git's own sign-in, which only pushes and pulls code. Publishing also needs the release signing key on that PC (see `memory.md`).

## Considered, not needed
| Tool | Why not |
|---|---|
| `dataviz` | For charts in web pages and reports. The plots here are pyqtgraph with the program's own theme (`ui/theme.py`) |
| Browser tools | The program has no web page |
| KiCad, SPICE, CAD and firmware tools | Hardware design. This project only receives data from finished instruments |
| `superpowers:subagent-driven-development` | Only for large plans with independent parts; most changes here touch the engine and one window |
| Marketing, social media and small-business plugins | Not related to the program |

No project skill was made. The build and release steps are two scripts and are described in `memory.md`.

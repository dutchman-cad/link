# Dutchman Link

A local M1+M2 prototype that live-links a running SolidCraft design into Blender.
Dutchman Link **talks to SolidCraft over its control channel** on `127.0.0.1`.
It does not embed, link, or modify SolidCraft. Nothing is uploaded or published.

Requires Blender 4.2+ and SolidCraft with authenticated control-channel support.

Part of [Dutchman CAD](https://github.com/dutchman-cad), with [Dutchman Convert](https://github.com/dutchman-cad/dutchman), which turns designs from other CAD programs into SolidCraft files. Questions and news: our [Discord](https://discord.gg/yTcseBEdeu).

## Install

Follow the [install guide](docs/INSTALL.md). In short, build the zip with
`blender --command extension build`, then in Blender choose **Preferences > Get Extensions >
Install from Disk**, and open the 3D View sidebar (N), **Dutchman Link** tab.

## Use

Start SolidCraft with `--control 7878`, open a design, set the same port in Blender,
and click **Link**. Leave Token blank to automatically read the launch token from
`~/.local/share/solidcraft/control/PORT.token` (XDG and platform locations supported,
also `SOLIDCRAFT_CONTROL_DIR`). Blender from Flathub runs in a sandbox with its own data
folder: Link looks in the host's `~/.local/share/solidcraft/control` too, once Blender may
read it:

```sh
flatpak override --user --filesystem=~/.local/share/solidcraft:ro org.blender.Blender
```

Or paste the token instead. Tokens are password fields and never saved in `.blend`.
The default poll interval is 1 second. Errors appear in the sidebar and retry on the
next interval. **Unlink** stops polling and retains imported objects. Linking again
creates a fresh collection; delete an old collection yourself if no longer needed.
Undo and redo keep the link: after either one, Link imports the design again, so the meshes match
SolidCraft even when the undo step was older. Deleting the linked collection or scene, or opening
another `.blend`, ends the link, and the panel says why.

Each design imports into `SolidCraft: <design name>`, with one mesh object per body.
Mesh coordinates convert SolidCraft millimetres to Blender metres, with Z up.
Changed bodies receive new mesh data in the same object. Object transforms and
modifiers survive. **Keep my materials** defaults on: material slots survive, and
polygon indices survive where topology corresponds (new faces use slot zero).
Disable it to use SolidCraft colours on subsequent changed bodies. Unchanged bodies
are untouched. New bodies are added; deleted bodies are removed. Do not manually
edit linked mesh geometry you need to keep: the next source edit replaces it.

**Highlight in SolidCraft** is on by default. **Picking or deselecting linked objects in Blender
replaces the selection in SolidCraft** with their bodies, or clears it. Turn it off with the
**Highlight in SolidCraft** checkbox in the Dutchman Link tab; Blender picks then stay in Blender.
While a sketch is open in SolidCraft, the pick waits until you finish it. SolidCraft's selection is
not copied back to Blender, and a change in the design (an edit, rename, or delete) does not send
anything by itself.

A link follows one design. While another design is active in SolidCraft, the linked objects stay as
they are, nothing is selected there, and the panel says it is waiting. Go back to the linked design,
or **Unlink** and **Link** to follow the other one.

## Transport and polling

OBJ was checked: it exports one `o` per body but replaces whitespace in names and
writes no colours/materials. 3MF exports one named object and build item per body,
with base materials including face colours. This prototype reads that flat subset
using Python's standard library. It refuses component references or explicit build
transforms; current SolidCraft exports bake placements into mesh coordinates.
`transport.export_snapshot()` is the single format boundary for a future GLB path.
Parsing and socket requests run in a worker; only the main-thread timer touches bpy.
A complete snapshot is built in a hidden staging collection before reconciliation.
Large meshes can still cause a main-thread import pause: Blender data creation
must happen on that thread. There is no overlapping export queue.

The control client is vendored from Dutchman Bridge 0.1.0 (`bridge/1`); see
[dutchman_link/vendor/VENDOR.md](dutchman_link/vendor/VENDOR.md). It handles
authentication, framing, request limits and typed errors. Polling exports 3MF on
each interval and compares decoded geometry and colour hashes, excluding ZIP
metadata. Document metadata is checked before and after export. Rapid edits can
still race an export until an atomic upstream revision is documented.

Cheaper change detection from the document revision, and GLB support, are tracked in
[SolidCraft #6646](https://github.com/tangency-labs/solidcraft/issues/6646) and
[#1553](https://github.com/tangency-labs/solidcraft/issues/1553).

## Limits

Prototype: flat body mapping by exact source name, no hierarchy; selection goes one way, by body.
Renaming a body removes/recreates its Blender object; names must be unique. Blender
may suffix display names if unrelated objects already have the same name; source
names are retained in the `dutchman_body` custom property. Body deletion removes its
Blender object, including local modifiers. Geometry changes baked into source
coordinates combine with the user's preserved Blender transform. Topology-changing
updates cannot retain semantic face assignments. Leave Edit Mode to update meshes.
One active link per Blender window. No link/token restoration on file load.
After restarting SolidCraft, Unlink/Link again to read its new launch token.
Designs are told apart by SolidCraft's `document.revision` id. A SolidCraft without that command
is matched by file path or name, so there two unsaved designs with the same name look alike.
The token grants SolidCraft control access; communication stays on localhost.

## Validation

The standard-library tests run anywhere:

```sh
python3 -m unittest discover -s tests -v
```

The live test is opt-in. It starts SolidCraft and Blender on throwaway profiles, and is skipped
when either program or a private X display (Xvfb, or `DUTCHMAN_LIVE_DISPLAY`) is missing:

```sh
DUTCHMAN_LIVE=1 DUTCHMAN_SHOTS="$PWD/shots" python3 -m unittest discover -s tests -p test_live.py -v
```

`tests/test_reconcile.py` checks mesh reconciliation inside Blender. `tests/test_link.py` installs
a real extension zip, connects to the sample design, renders before and after PNGs, edits a body
over the control channel, and checks geometry, object identity, the untouched mesh, materials,
transform, modifiers, add and delete, selection sync, a second design, cleanup, unlink, invalid authentication, and
offline error handling. Background Blender has no interactive timer loop, so the test pumps the
registered callback on the main thread while real worker I/O and interval deadlines run normally.
`tests/test_sync.py` checks selection sync, design switching, and errors in background Blender
against a stand-in for SolidCraft. `tests/test_undo.py` covers undo, redo, deletion, and file
loading in Blender with its window open (no `-b`), also with a stand-in:

```sh
flatpak run --filesystem="$PWD" org.blender.Blender --factory-startup --python-exit-code 1 \
  --python "$PWD/tests/test_undo.py"
```

The live test runs all of these. `tests/test_live.py` says which environment variables name the programs and the display.

See `tests/VALIDATION.md` for the latest run.

## License and API references

GPL-3.0-or-later; see LICENSE. This add-on is a separate GPL program. SolidCraft is
only contacted over its control channel. The vendored Bridge package is MIT OR Apache-2.0; its license files are included. Blender public API references:
[application timers](https://docs.blender.org/api/current/bpy.app.timers.html),
[Mesh.from_pydata](https://docs.blender.org/api/current/bpy.types.Mesh.html#bpy.types.Mesh.from_pydata),
and [extension manifest](https://docs.blender.org/manual/en/latest/advanced/extensions/getting_started.html).

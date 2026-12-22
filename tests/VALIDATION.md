# Validation

## Latest live run

- SolidCraft 0.69.1, Linux x86_64 release, started with `--sample --control` on an Xvfb display.
- Blender 5.3 from Flathub, run headless on a throwaway profile.
- `tests/test_transport.py`: 7 passed.
- `tests/test_live.py` (which runs `tests/test_reconcile.py`, `tests/test_sync.py`,
  `tests/test_undo.py` with Blender's window open, and `tests/test_link.py`): passed.
- `tests/test_reconcile.py`, `tests/test_sync.py`, and `tests/test_undo.py` also passed on the
  official Blender 4.2.23 build.
  `test_link.py` checks:
  - extension install and enable;
  - sample names and count;
  - a live geometry update, keeping unchanged mesh identity, object identity, transform, modifier,
    and materials;
  - add and delete;
  - staging cleanup;
  - source colours;
  - export error and recovery;
  - selection sync, including an open sketch and the switch turned off;
  - a delete that leaves SolidCraft's selection alone, and a second design that is neither
    imported nor selected in;
  - unlink, bad token, and offline.

## Found by the live run, and fixed

- **Flatpak token lookup.** Blender from Flathub has its own data folder, so the token was looked
  up in the sandbox's folder instead of SolidCraft's. Inside a Flatpak sandbox, Bridge now also
  checks the host's `~/.local/share/solidcraft/control` (README: `flatpak override`).
- **Flatpak export folder.** A sandbox's `/tmp` is private, so SolidCraft's export landed out of
  Blender's reach. Inside a sandbox, Bridge exports into the sandbox's own cache folder, a real host
  path both sides can use.
- **3MF colours.** SolidCraft writes `#RRGGBB`, but Link compared `#RRGGBBAA`, so colour edits never
  matched. Colours are now normalised to `#RRGGBBAA`.

## How to run it

See the Validation section of the README.

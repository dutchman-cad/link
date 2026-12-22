# Installing Dutchman Link

Dutchman Link runs inside Blender and talks to a SolidCraft window on the same computer.

## What you need

- Blender 4.2 or later (our latest live run used Blender 5.3 from Flathub, on Linux).
- SolidCraft with authenticated control-channel support (latest live run: 0.69.1, on Linux).
- A copy of this repository. There is no packaged release yet.

Windows and macOS are not tested yet.

## 1. Build the extension zip

In the repository folder:

```sh
blender --command extension build
```

With the Flathub Blender:

```sh
flatpak run --filesystem="$PWD" org.blender.Blender --command extension build \
  --source-dir "$PWD" --output-dir "$PWD"
```

Either one writes `dutchman_link-0.1.0.zip`.

## 2. Install it in Blender

1. Open **Edit > Preferences > Get Extensions**.
2. Open the menu at the top right and choose **Install from Disk**.
3. Select `dutchman_link-0.1.0.zip` and make sure **Dutchman Link** is enabled.

## 3. Let a Flathub Blender read the token (Flatpak only)

SolidCraft writes a token file that proves a client runs as you. A Flatpak Blender cannot see it
until you allow it:

```sh
flatpak override --user --filesystem=~/.local/share/solidcraft:ro org.blender.Blender
```

Restart Blender afterwards. To undo it, run the same command with `--nofilesystem` in place of
`--filesystem`, without `:ro`.

## 4. Start SolidCraft with a control port

```sh
solidcraft --control 7878 design.sc
```

Use `--sample` in place of a file name to try it with the built-in part. If SolidCraft is already
running, close it first, so that the new window gets the port.

## 5. Link

1. In Blender, put the pointer over the 3D View and press **N**.
2. Open the **Dutchman Link** tab.
3. Set **Port** to `7878`, leave **Token** empty, and click **Link**.

The panel shows `Linked` with the number of bodies, and the design appears in a collection named
`SolidCraft: <design name>`. Edits in SolidCraft arrive within about a poll interval.

**Highlight in SolidCraft** is on by default: picking or deselecting linked objects in Blender
replaces the selection in SolidCraft. Clear the checkbox to keep Blender picks in Blender. It waits
while a sketch is open in SolidCraft, and it does not copy SolidCraft's selection back to Blender.

A link follows one design. While you work on another design in SolidCraft, the link waits.

## If it does not link

| The panel says | What to check |
| --- | --- |
| No such file or directory | SolidCraft is not running with that port, or (Flatpak) step 3 is missing. You can also paste the token into **Token**. |
| unauthorized | The token is old, for example after restarting SolidCraft. Click **Unlink**, then **Link**. |
| Control I/O failed | Nothing answers on that port: SolidCraft is closed, or was started with another port. |
| Body names must be nonempty and unique | Rename the duplicate bodies in SolidCraft. |
| Linked, waiting: SolidCraft shows another design | Go back to the linked design, or **Unlink** and **Link** to follow the other one. |
| Selection: ... | SolidCraft did not take the last pick. Pick again. |
| Unlinked: the linked collection was deleted | Click **Link** to import again. |
| Leave Edit Mode to update linked bodies | Press **Tab** in Blender. |

## Removing it

Click **Unlink**, then remove **Dutchman Link** under **Preferences > Get Extensions**. Imported
objects stay in your `.blend` file.

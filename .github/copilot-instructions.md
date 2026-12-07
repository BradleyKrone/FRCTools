# FRCTools — AI Assistant Instructions

> These instructions are shared by **Claude** and **GitHub Copilot**. Read them before making
> changes. Before doing any Fusion-API work, also read **[LESSONS_LEARNED.md](../LESSONS_LEARNED.md)**
> and append to it when you learn something new (see the last section).

## What this is

`FRCTools` is an **Autodesk Fusion 360 add-in** (Python) that adds custom CAD tools to speed up
common tasks in **FIRST Robotics Competition (FRC)** robot design. It is maintained by the user
for **Team 1756**. It was forked from Team 4698's open-source FRCTools and was inspired by the
tools the community built for OnShape (see `README.adoc`).

Fusion loads this add-in from its `AddIns/FRCTools` directory and automatically calls `run()` and
`stop()` in `FRCTools.py`.

## Project structure

- **`FRCTools.py`** — the add-in entry point. `run()` creates the custom **FRC** panel in the
  SOLID tab (solid commands hang their buttons directly off it) plus the `FRCTools` dropdown
  submenu in the Sketch-Create and Sketch-Modify panels, then starts every command; `stop()`
  tears it all down, including deleting the FRC panel. You rarely need to edit this.
- **`config.py`** — shared globals: `WORKSPACE_ID`, the panel IDs, `FRC_TOOLS_DROPDOWN_ID`,
  `ADDIN_NAME`, `COMPANY_NAME` (still the literal `'Team4698'` — it only builds unique internal UI
  IDs, so leave it unless the user asks to rebrand), a `DEBUG` flag, and the
  `FRC_PANEL_*` settings, and the `get_frc_panel()` / `get_sketch_create_submenu()` /
  `get_sketch_modify_submenu()` helpers that commands use to hang their buttons.
- **`commands/__init__.py`** — the command **registry**. Every tool is imported here and listed in
  the `commands[]` array; `start()`/`stop()` iterate over it. **Adding a tool = create a new folder
  under `commands/` and register it in this file.**
- **`commands/<Name>/entry.py`** — one command each. Use **`AutoHole`** and **`Lighten`** as
  reference implementations. Standard shape:
  - `CMD_ID = f'{config.COMPANY_NAME}_{config.ADDIN_NAME}_...'` (must be globally unique),
    `CMD_NAME`, `CMD_Description`, `ICON_FOLDER`, and a module-level `local_handlers = []`.
  - `start()` — registers the command definition and adds the button to the FRC panel (solid
    tools) or a sketch submenu. Panel controls need `isPromoted = True` or they hide in the
    panel's overflow dropdown.
  - `stop()` — deletes the control/definition and resets `local_handlers`.
  - `command_created(args)` — builds the dialog `commandInputs`, then wires handlers with
    `futil.add_handler(...)`: `command_execute`, `command_preview` (optional), `command_input_changed`,
    `command_validate_input`, `command_destroy`.
  - The `local_handlers` list **must** stay referenced or Fusion garbage-collects the handlers and
    the dialog silently stops responding. Clear it in `command_destroy`.
- **`commands/<Name>/resources/`** — `16x16.svg` / `32x32.svg` toolbar icons.
- **`commands/PartsGen/`** — a multi-tool command whose `entry.py` dispatches to per-part
  generators: `tube_gen.py`, `belt_gen.py`, `chain_gen.py`, `pulley_gen.py`, `sprocket_gen.py`,
  `shaft_gen.py`, `gusset_gen.py` (Gusset: Pick = Auto by default -- click one face on each of two
  tubes and `auto_hole_edges` picks Holes per Part (3) holes on each, one straight row along the
  tube nearest the other tube -- or Manual hole picks; a sheet-metal plate over those coplanar holes, 10-32
  clearance holes, optional bolts via `hardware_gen.add_hardware_to_edges` (a Chamfer Head bolt
  countersinks the holes with a chamfer feature, `COUNTERSINKS` / `_countersink`), "Over Rivnuts"
  (lifts the plate by `RIVNUT_FLANGE_IN`, the measured 10-32 rivnut flange), a separate "Add
  Rivnuts" (a `RIVNUT` in every picked hole, jointed to the tube), and "Lighten"
  pockets for plasma cutting -- web round every hole, braces on hole-free edges, ribs, rounded
  corners, all planned in 2D Python (`_pockets`); a parametric rigid joint from a fixed gusset
  sketch point to the picked Joint Point (default the first hole), its angle/offset solved by
  measurement so the gusset stays put (`_add_point_joint`); "Update with Model" stores the hole
  tokens + settings (`ATTR_GUSSET_LIVE`) and a `commandTerminated` hook (`sync_live_gussets`)
  rebuilds the gusset into the same occurrence when its holes move relative to it
  (`rebuild_gusset`; its bolts are re-added at the timeline's end); `build_gusset` takes edges,
  so MCP scripts can drive it).
- **`commands/CamSetup/`** — the only Manufacture-workspace command (button in the FRC panel of the
  MILLING tab, `config.get_frc_cam_panel()`). `feature_finder.py` classifies a plate's / box tube's
  holes, cut-outs, pockets and profile; `cam_builder.py` makes the setups, tools and operations and
  generates them; `cam_data.py` holds the machines, bits and feeds & speeds (from the Shapeoko notes;
  `MATERIAL_TOOLS` swaps in per-material bits, e.g. Wood runs CIC's Golden Boy XL / UC2175 — always look a bit up
  with `cam_data.tool(key, material)`). Ops are grouped per bit (one tool change per plate), and in Wood a cut-out
  wider than `CUTOUT_PROFILE_MIN_WIDTH` gets an inside profile with tabs instead of adaptive clearing.
- **`commands/TabSlot/`** — Tab & Slot: the user picks one or more tab plates whose edges butt one or
  more slot plates' faces (every touching pair becomes a joint; copies of one component share their
  tabs, see `plan_units`); it adds evenly spaced tabs, cuts dogboned slots and tab-root dogbones sized to the router bit
  (bit list from `cam_data.TOOLS`). `tab_slot_gen.py` holds the geometry (`find_joint`, `layout_tabs`,
  `build`) with no dialog code, so MCP scripts can drive it directly. Every run is tagged
  (`FRCTools_TabSlot` attributes on its sketches/features) so the right-click **Edit Tab & Slot**
  item can reopen the dialog with its settings and `rebuild_run` it in place in the timeline.
  Fully parametric: the slots are cut by a **slot tool body built in the tab plate's own
  component** (sketched on its end face from its own projected edges, consumed by a root-level
  Combine cut), so they follow the tab plate through any thickness/length/joint change. Tab length
  = the slot plate's thickness parameter (+ protrusion, may be negative); tabs and slots are spaced
  by expressions of a driven dimension on the plate edge, so they re-space when it changes length.
  Never project another plate's geometry (circular dependencies). `make_run_parametric` +
  `anchor_tab_axes` (and the `Tab_Length` parameter) are legacy upgrades for runs made before the
  tool-body method (MCP-script only); an Edit rebuilds an old run the new way.
- **`lib/fusionAddInUtils/`** — shared helpers, imported everywhere as
  `from ...lib import fusionAddInUtils as futil`:
  - `general_utils.py` — `log()`, `handle_error()`, `popup_error()`, a family of `print_*` /
    `format_*` debug dumpers, and the `inchValue()` / `Value()` `ValueInput` builders.
  - `event_utils.py` — `add_handler()` / `clear_handlers()` event-handler plumbing (never subclass
    the Fusion handler types by hand; use `add_handler`).
  - `geom_utils.py` — 2D/3D point & vector math: `toPoint2D`, `toPoint3D`, `midPoint3D`,
    `offsetPoint3D`, `multVector2D`, `twoPointUnitVector`, `sketchLineUnitVec`, `sketchLineNormal`,
    `toTheRightOf`, `BBCentroid`, and more.
- **`docs/`, `README.adoc`** — user-facing documentation and screenshots.
- **`bundle.sh`, `win_install.nsi`, `.vscode/tasks.json`** — packaging (the "Create Installer and
  Zip Archive" VS Code task runs `bundle.sh`).

## Conventions & gotchas

- **Units:** Fusion's API works in **centimeters internally**. FRC is imperial, so expose **inch**
  inputs in dialogs but convert to cm before touching geometry — use `IN_TO_CM = 2.54` or
  `futil.inchValue(inches)`.
- **Sketches must end up fully constrained.** Every sketch a tool generates has to be black/fully
  constrained, so nothing can be dragged out of shape later. Note that Fusion does **not** merge
  sketch points created at identical coordinates through the API — curves drawn end-to-end come out
  with *zero* constraints and only look closed — so stitch the loop with explicit coincident
  constraints, anchor it (`sketch.originPoint`, or a fixed point when the sketch is on a picked
  face), and dimension the rest. Assert it with `sketch.isFullyConstrained` rather than assuming.
  Constraining costs roughly 13 ms per constraint, so skip it in `executePreview` and set
  `args.isValidResult = False` so `command_execute` rebuilds the committed result constrained. See
  `commands/PartsGen/shaft_gen.py` (`_draw_rounded_hex`, `_draw_circle`) for a worked example.
- **Errors & logging:** wrap risky work in `try/except` and route failures through
  `futil.handle_error(name, show_message_box=...)`. Use `futil.log(...)` for tracing. Set
  `config.DEBUG = True` to mirror logs to Fusion's **Text Command** window while developing.
- **Reuse `futil`** — don't re-implement geometry, logging, or event wiring that already exists in
  `lib/fusionAddInUtils/`.
- **Handler lifetime:** keep each command's `local_handlers` alive; reset it in `command_destroy`.
- **Match the surrounding style** of the file you're editing (naming, spacing, comment density).

## Dev / test workflow

There are **no automated tests** — tools are verified live in Fusion.

1. Edit the Python files in place (this repo *is* the installed add-in directory).
2. In Fusion, open **Scripts and Add-Ins** (`Shift+S`), and **Stop → Run** FRCTools to reload the
   code.
3. Trigger the command from the **FRC** panel (or the `FRCTools` sketch submenu) and watch the **Text Command** window (with
   `config.DEBUG = True`) for `futil.log` output and tracebacks.
4. To ship, run the VS Code **"Create Installer and Zip Archive"** task (or `bash ./bundle.sh`).

### Always test changes live via the Fusion MCP server

Whenever the Fusion MCP tools (`fusion_mcp_execute`, `fusion_mcp_read`, `fusion_mcp_update`) are
available, **develop and verify changes against a live Fusion session instead of only reading the
code** — this is the closest thing this project has to automated testing:

- After editing a command, reload the add-in (Stop → Run) and drive it end-to-end through the MCP
  server: run the `script` feature type to invoke the command/API path being changed, or to poke at
  the resulting geometry directly (e.g. `adsk.fusion` calls to inspect bodies/sketches/parameters).
- Use the `read` tool's `screenshot` query to visually confirm the resulting geometry looks right,
  and `apiDocumentation` to check exact signatures/enums before calling unfamiliar Fusion API
  members instead of guessing.
- Use `fusion_mcp_update` (`undo`/`redo`) to clean up test artifacts left in the open document after
  a verification run, so exploratory testing doesn't pollute the user's design.
- Prefer this live loop over "looks correct on inspection" — Fusion API behavior (units, parametric
  feature ordering, sketch/timeline side effects) is full of gotchas that only show up at runtime;
  see [LESSONS_LEARNED.md](../LESSONS_LEARNED.md).
- If the MCP server isn't connected/available, fall back to the manual Scripts-and-Add-Ins workflow
  above and say so rather than skipping testing.

## Lessons learned — keep this growing

**[LESSONS_LEARNED.md](../LESSONS_LEARNED.md)** is a running knowledge base of Fusion-specific
gotchas and good solution patterns discovered while working on this add-in.

- **Read it before** starting any Fusion-API work.
- **Append a new entry whenever** you figure out how to fix a non-obvious bug, or find a good/clean
  way to solve a recurring problem — anything a future session would waste time rediscovering.
- Use the entry format defined at the top of that file, and reference the relevant source file when
  it helps.

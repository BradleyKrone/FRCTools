# Lessons Learned

Fusion 360 API gotchas and good patterns found while working on **FRCTools**. Keep entries terse —
this file is read in full at the start of every Fusion-API task, so verbosity costs tokens on every
session.

## How to use this file

- **Read it before** starting any Fusion-API work.
- **Add an entry whenever** you fix a non-obvious bug or find a reusable pattern.
- **Keep it short**: 1-line problem, 1-2 line fix, one file reference. No Date/Context fields —
  git history already has that. Newest entries at the top.

### Entry format

```
### <Short title>
<Problem in one line>. **Fix:** <what works>, 1-2 lines max.
`path/to/file.py`
```

---

## Lessons
### Find the holes in a picked face: walk the NATIVE face's inner loops, re-proxy each rim
Auto Gusset needed the hole rims of a clicked tube face. **Fix:** `_native(face).loops` (skip `isOuter`), keep
circular edges by radius, and turn each into a usable pick with `edge.createForAssemblyContext(face.assemblyContext)`
(root bodies: the edge as is); centres via `_world_circle`. Rows/nearest are plain 2D math on the shared plane.
Real tube faces carry stray holes from other features: each became a one-hole "row" and won "nearest row", so the
gusset reached 12" away. Rank rows by hole count >= Holes per Part first, then by distance to the other tube.
`commands/PartsGen/gusset_gen.py` (`_face_holes`, `auto_hole_edges`)

### "Execute failed due to reentrancy" toast: don't change dialog inputs in `execute`
Setting a `TextBoxCommandInput.text` (the gusset Weight row) in `command_execute` logs "API: Command execute
aborted due to recursion" and shows the toast, though the part still builds. **Fix:** only touch inputs from the
preview. To locate one of these, log timestamped markers with `app.log(msg, InfoLogLevel, FileLogType)` and read
them next to the error in `%LOCALAPPDATA%\Autodesk\Autodesk Fusion 360\<id>\logs\AppLogFile*.log`. Unsolved: Apply
(Parts Gen re-runs its own command) still shows one toast as a *gusset* commit adds its component; OK doesn't.
`commands/PartsGen/gusset_gen.py` (`_set_info`)
### Point joint fails on a diagonal plate: offer a gusset-side axis along the TARGET's in-plane axes
A vertex's JointGeometry frame is world-aligned (primary = world Z) and a rim's follows its face, so on a plate whose
local X runs diagonally (toward the 2nd hole) no plate-X/Y helper line matched and every tube corner failed. **Fix:**
transform the target's `primaryAxisVector`/`secondaryAxisVector`/`thirdAxisVector` into the plate frame and add a
fixed construction line along each one that lies in the plate.
`commands/PartsGen/gusset_gen.py` (`_in_plane_dirs`)

### Rebuilding a part in place whose group keeps rows: scan the timeline, keep the group, add hardware last
`TimelineObject.index` raises `InternalValidationError res >= 0` for an occurrence made inside another component
(bolts in the Hardware folder -- even via `nativeObject` -- and the part's own occurrence row), and a bolt's insert row
doesn't carry the bolt's token. `TimelineGroup.deleteMe(False)` on a group whose rows aren't all deleted leaves an
empty ghost in `timelineGroups`. Rolling the marker back past the Hardware folder's creation makes a 2nd "Hardware (1)".
**Fix:** find rows by scanning `timeline.item(i)` (token, or occurrence name + component name); keep the group --
items built at the rolled-back marker land inside it; add bolts after `moveToEnd()` in their own group.
`commands/PartsGen/gusset_gen.py` (`rebuild_gusset`)

### Countersink a sheet-metal plate for flat-head bolts: a two-distance chamfer on the hole rims
Read the head off the real bolt model (cone face `halfAngle`, outer circle) -- the 10-32 Chamfer Head is 82 deg,
0.411". **Fix:** `chamferEdgeSets.addTwoDistancesChamferEdgeSet(rims, setback, depth, False, False)` works on a
sheet-metal body; the first distance lands on the face. Cap the depth for thin plates and raise the bolt by the rest.
Check fit with `TemporaryBRepManager` copies + Intersection boolean (volume 0 = no overlap); run a control too.
`commands/PartsGen/gusset_gen.py` (`_countersink`)

### "Add Bolts does nothing": the bolts were there, inside a hidden Hardware folder
A hidden parent occurrence hides every new child (`isLightBulbOn` True but `isVisible` False). **Fix:** turn the
Hardware folder's light bulb on whenever hardware is added to it. When a user says parts weren't added, check
`isVisible` up the tree before debugging the insert. In MCP tests, don't hide the user's own parts (restore them).
`commands/PartsGen/hardware_gen.py` (`_hardware_folder`)

### Editing a tube in place: its profile rectangles are pinned at a CORNER, so re-place the anchors first
Tube Edit deleted + rebuilt the occurrence, killing every joint to it (gusset, user's own) and dropping it at the
origin. **Fix:** edit its features: wall `extentOne.distance.expression`, pattern `quantityOne`, profile/hole dims via
`parameter.value`. `_draw_rectangle` fixes a point at corner 0, so unfix both anchors, `move()` them about the
centre, set dims, refix -- or the tube grows off-centre with uneven walls. Body/face reads right after the edit are
stale until the joint re-solves (`computeAll`, next script). Each MCP script is its own undo step -- count them.
`commands/PartsGen/tube_gen.py` (`update_tube_in_place`)


### Parametric rigid joint that keeps a part where it was built: measure angle/offset, pick flip at creation
A point joint's axes come from fixed directions, so the needed angle can't be predicted (a guess turned the gusset 180
deg). **Fix:** create it, then set angle 0 / 90 deg and offset 0 / 1 cm and read `occ.transform2` (updates at once;
only the read right after `joints.add` is stale) to solve both. `isFlipped` raises "Cannot be edited before rolling
back" on an existing joint -> delete and re-add flipped. Set values via `.expression` at full precision: `.value`
rounds to 0.01 deg. A modal `popup_error` hangs MCP scripts (timeout) -- swap it for print while testing.
The joint only spins about ITS axis (a point target's is a fixed world direction, a tube origin's its own Z), so try
several part-side geometries (point, construction circle, lines along X/Y) until one solves, and measure the angle
with the part axis that actually swings. Put the part's point AT the target (offset only works along the joint
axis); off the plate plane that needs its own sketch on an offset plane -- a fixed 3D point un-fixed the outline.
Draw helpers from coordinates + coincident, never on the SketchPoint: deleting one deleted the shared point.
`commands/PartsGen/gusset_gen.py` (`_solve_joint`, `_gusset_geometries`, `_gusset_point`)

### Convex hull of picked points: ~1e-6 cm pick noise turns a straight row of holes into fake 0 deg "corners"
A hole midway along a hull edge became a vertex, its rounded-outline arc came out as a 360 deg circle and cut a real
corner hole off the plate. **Fix:** strict monotone chain, then drop a vertex only if it is within a distance
tolerance of its neighbours' segment AND projects between them (an end of a 3-in-a-row also sits "on the line").
`commands/PartsGen/gusset_gen.py` (`_hull`)

### Joint a generated part where it sits: rigid AS-BUILT joint; test it with transform2 + snapshot + computeAll
A circle-to-circle joint re-clocks a plate about the hole. **Fix:** `root.asBuiltJoints.createInput(partOcc, targetOcc,
None)` + `setAsRigidJointMotion()` (works from proxies; files itself in the lowest common component; `AsBuiltJoint` has
no `healthState`). To check it by script: set the target's `transform2`, `snapshots.add()`, `computeAll()`, read
bounding boxes in the NEXT script -- a jointed part snaps back to its partner, an unjointed control stays moved.
`commands/PartsGen/gusset_gen.py` (`_add_joints`)

### Lightening pockets that stay fully constrained: plan convex "cores" in Python, draw each as fixed points + rounded loop
Offsetting/filleting in the sketch solver is fragile. **Fix:** clip half-planes in Python (Sutherland-Hodgman) to get
convex core polygons, then draw every pocket like the outline: fixed sketch points at the core corners, an arc of the
corner radius about each (one radius dim + equal), tangent lines -- `isFullyConstrained` True every time. Start the clip
from a big box, not the hull, or a negative inset can't push past it. Hull edges without holes need only a brace, not
bolt clearance -- that alone took an L gusset from 16% to 26% lighter.
`commands/PartsGen/gusset_gen.py` (`_pockets`, `_draw_loop`)

### Sheet-metal Base Flange via the API: activate the component, and seed the rule list first
`comp.features.flangeFeatures.add(createBaseFlangeInput([profile]))` put the body in the *active* component (root),
not `comp` -- passing a profile proxy didn't help. And in a design with no sheet metal yet, any look-up in
`design.designSheetMetalRules` raised `InternalValidationError : smDataRoot`. **Fix:** set
`comp.activeSheetMetalRule = <library rule>` first (seeds the design list), `addByCopy(base, name)` + set
`rule.thickness.expression`, then `occ.activate()` around the `add` and restore the previous active occurrence.
`SideOneFlangeOrientation` = +normal of the sketch plane. Keep a plain-extrude fallback (the API is "preview").
`commands/PartsGen/gusset_gen.py` (`_sheet_metal_rule`, `_base_flange`)

### Never call `ui.terminateActiveCommand()` from an MCP script -- it crashed Fusion
Used to close a Parts Gen dialog an MCP script had opened (so a writing script could run): socket reset, Fusion
gone. **Fix:** don't open an add-in dialog from MCP unless you can finish it; ask the user to Cancel/OK it instead.
Library appearances: `Powder Coat (Yellow)` is not in any installed library -- recolor `Paint - Enamel Glossy`.
`commands/PartsGen/tube_gen.py` (`TUBE_APPEARANCE_NAME`)

### Read *every* selection before the first timeline change -- including in wrapper functions
Spacer + Between Two Faces vanished on OK: `create_spacers` added the Hardware folder occurrence, then
`_create_shaft` read Face 2, which had silently dropped to 0 selections (logs "face2 not yet selected, skipping").
**Fix:** the caller reads all picks (ref point *and* face2) up front and passes the entities down.
`commands/PartsGen/hardware_gen.py` (`create_spacers`)

### A sub-group won't start collapsed: `isExpanded = False` raises "the group cannot be folded"
A `GroupCommandInput` nested in another group must stay expanded unless `isEnabledCheckBoxDisplayed` is True.
**Fix:** to collapse a few inputs, give them their own *top-level* group. A `TriadCommandInput` in a collapsed
group still draws and drags in the canvas.
`commands/PartsGen/entry.py` (`_add_dialog_groups`, `move_group`)

### Reload the add-in from an MCP script instead of asking for Stop -> Run
**Fix:** `s = [x for x in app.scripts.itemsByName('FRCTools') if x.isAddIn][0]; s.stop(); s.run()`. `run()` is
queued -- `isRunning` reads False until the script returns; check it in the next call. Then open a dialog with
`commandDefinitions.itemById(CMD_ID).execute()` and inspect it with the `activeCommand` read query.

### Smooth manipulator drags: draw a cached stand-in, don't rebuild the part per tick
Every triad drag step reruns `executePreview` from scratch, so rebuilding the part per tick is jerky. **Fix:** after
each full preview, `TemporaryBRepManager.copy()` the new bodies (a proxy copies in world space; `tbm.transform` them
back to the part frame) -- transients survive the preview rollback. On ticks where the triad was the changed input,
skip the build and draw them with `customGraphicsGroups.add().addBRepBody(temp)` + `entity.transform = triad.transform`
(`CustomGraphicsAppearanceColorEffect` keeps the look). Copy/draw/move each < 1 ms. Leave `isValidResult` False.
`commands/PartsGen/entry.py` (`_capture_stand_in`, `_draw_stand_in`)

### Let the user move a new part *inside* the dialog: `TriadCommandInput`, and *create* the occurrence there
Parts built at the origin vanish inside the robot. **Fix:** `addTriadCommandInput(id, Matrix3D.create())` (hide
scaling/flips) and read **`triad.transform`** -- `positionTransform` stayed identity while dragging. Pass it to
`occurrences.addNewComponent(xform)` for the part's top-level occurrence; that position survives `computeAll`. Moving
it afterwards does not: a `transform2` set is an uncaptured position that the next compute reverts (the preview never
moved), and inside a command `snapshots.hasPendingSnapshot` reads False so it can't be captured either. Code that
then places children with `child.transform2 = worldXform` must compose with the child's current pose.
`commands/PartsGen/placement.py`, `entry.py` (`_run_part_creation`), `shaft_gen.py` (`_add_bearing`)

### CAM adaptive ramp angle comes from the tool, not the op
`adaptive2d`'s `rampAngle` defaults to the expression `tool_rampAngle` (the tool preset's `ramp-angle`, 2 deg), and
ramp feed is `tool_feedRamp`. **Fix:** set `rampAngle` (e.g. `'5 deg'`) and `tool_feedRamp` on the op explicitly.
Other speed knobs on the op: `retractionPolicy` (default `'full'`), `stayDownDistance`, `useFeedOptimization`.
`commands/CamSetup/cam_builder.py` (`add_adaptive`)

### CAM face-contour selections default to AllLoops + StartOutside -- set loop and side types explicitly
A 2D adaptive pocket picked by its floor face cleared the whole plate around the pocket: the outer loop was cut
on its outside. **Fix:** `loopType = OnlyOutsideLoops`, `sideType = AlwaysInsideSideType` on each
`FaceContourSelection` (check the result with a top screenshot of the generated toolpath).
`commands/CamSetup/cam_builder.py` (`add_adaptive`)

### Measure a plate's thickness under the feature, not "nearest opposite face anywhere"
Tab & Slot took the slot plate's nearest +n face on the whole body; a 0.2" inlet pocket elsewhere on the Back made
it 0.5" of 0.7", so every slot came out blind (and the depth lost its parameter). **Fix:** sample points along the
joint and keep only faces that contain them (`face.evaluator.getParameterAtPoint` + `isParameterOnFace`).
`commands/TabSlot/tab_slot_gen.py` (`_slot_plate_thickness`)

### Don't trust which of TWO selection inputs a re-`addSelection` lands in
Edit Tab & Slot re-picked 6 tab + 2 slot plates in `activate`: Tab Plates showed 8 (the slot plates landed in BOTH
inputs, even with `hasFocus` set first), so the edit check failed and Rebuild greyed out. **Fix:** when editing,
check only that the de-duplicated union of picks equals the saved plates, and use the saved split.
`commands/TabSlot/entry.py` (`_current_picks`)

### Read-only MCP scripts roll back Python changes too
Monkeypatching an add-in module function from a `readOnly: true` script didn't stick. Read-only scripts can't
leave hooks behind for later inspection.

### Never hot-reload an add-in module (`stop()` / `importlib.reload` / `start()`) from an MCP script
It crashed Fusion outright (socket reset, process gone). **Fix:** have the user Stop -> Run the add-in in
Scripts and Add-Ins (Shift+S), then drive the command.

### Geometry that must follow ANOTHER part: build a tool body in that part, Combine-cut across components
Slots sketched in the slot plate stayed put when a joint moved the tab plate. **Fix:** NewBody extrude in the tab
plate's component, then `rootComponent.features.combineFeatures` (target = slot proxy, tools =
`body.createForAssemblyContext(occ)` for every copy, Cut, last one `isKeepToolBodies=False` consumes them). Healthy
through thickness/length/joint changes, copies and box (mutual) runs. A multi-profile extrude makes one body PER
disjoint region -- pass `feature.bodies`, not `.item(0)`.
`commands/TabSlot/tab_slot_gen.py` (`_build_slot_tool`, `_cut_slots`)

### Spread sketch items along an edge: expressions of a DRIVEN dimension, never spacer lines + equal
Margin spacers to both edge ends + equal gaps flipped to the wrong side of a corner when the edge shrank 20 -> 15 in
(a distance dim has no sign). **Fix:** `addDistanceDimension(a0, a1, ..., False)` on the edge (driven dims can be used in
expressions and update), then every item = distance from the fixed start corner, `m + k*(dNN - 2m - w)/(N-1)`.
Also: a line drawn with `addByTwoPoints(projectedLine.endSketchPoint, ...)` lost that link on recompute -- draw from
`.geometry` and add explicit coincidents.
`commands/TabSlot/tab_slot_gen.py` (`_space_along`)

### Never project ANOTHER component's geometry into a generated sketch -- link plates through parameters
Fusion resolves a cross-component projection against the other part's FINAL state, so in a multi-run design (A's
slots from B, B later gets more features) it made CIRCULAR_DEPENDENCY errors, lost fillets and "No target body" on
user features -- even one-way. **Fix:** drive dims by expressions (`dim.parameter.expression = 'd268'`; model params
work from any component's sketch), project only the sketch's own body. Same-component `project2(..., True)` is fine.
`commands/TabSlot/tab_slot_gen.py` (`_project_lines`, `tab_length_expression`, `_thickness_expression`)

### Make an old generated feature parametric IN PLACE -- don't rebuild it mid-timeline
Rebuilding runs mid-timeline (roll back, delete, recreate) changed topology later features depended on: fillets lost
edges, cuts lost bodies. **Fix:** set expressions on the existing dims/extents (no shape change today), and re-tie
fixed sketch anchors to a projected own-body edge with `obj.timelineObject.rollTo(False)` then `moveToEnd()`.
`commands/TabSlot/tab_slot_gen.py` (`make_run_parametric`, `anchor_tab_axes`)

### Plate thickness parameter: the NewBody extrude that made the body
`ext.bodies` contains the (native) body and `extentOne.distance` is its thickness parameter (`d268`, expression
`Plywood_3_4`). `profile.parentSketch` comes back as an occurrence PROXY -- `nativeObject` before `sketchToModelSpace`.
`ext.participantBodies` raises "Didn't roll editing feature back" at the end of the timeline; use `ext.bodies`.
`commands/TabSlot/tab_slot_gen.py` (`_plate_extrude`, `_fixed_side`)

### Extent choice decides whether fillets survive a parameter change
A join `ToEntityExtentDefinition` (to the plate's far face) made every downstream corner-round fillet lose its edges on
recompute; a distance extent with a parameter expression did not. A one-side through-all tab relief failed both ways
on a plain test plate. **Fix:** distance extents with `thickness_param (+ 0.01 cm)` expressions.
`commands/TabSlot/tab_slot_gen.py` (`_extrude`, `_param_depth`)

### Sketch API quirks: `project2` on a deferred sketch, and constraint order against a projected line
`project2` raises InternalValidationError while `sketch.isComputeDeferred` is True -- lift it around the call.
`addCoincident(pt, projectedLine)` then `addParallel(line, projectedLine)` raises VCS_SKETCH_OVER_CONSTRAINTS;
parallel FIRST, then coincident, works. A zero `addOffsetDimension` isn't allowed -- use point-on-line instead.
`commands/TabSlot/tab_slot_gen.py` (`_project_lines`, `_rect_on_axis`)

### MCP scripts: a failed script rolls back as one unit, but undo steps are finer-grained
An exception in an MCP `script` rolled the whole script's changes back; a long script can time out on the MCP side
while Fusion still finishes it -- re-check state before retrying. Undoing one script can take several `undo` calls:
check a fingerprint (run ids, feature expressions, health) after each, and `redo` once to make sure you didn't overshoot.

### CamSetup: 2D Adaptive leaves material in bit-sized corners -- follow it with a 2D contour
Adaptive won't drive into a corner close to the tool radius, so Tab & Slot dogbones (bit + 0.004") kept a sliver
and the tab wouldn't seat. **Fix:** adaptive leaves `CUTOUT_FINISH_STOCK` radial, then `add_inside_profile(..., tabs=False)`
on the same chains finishes the wall. Don't enlarge the dogbones instead; the adaptive still won't go into them.
`commands/CamSetup/cam_builder.py` (`build_plate`, `build_tube`)

### CamSetup: derive the bit-choice corner cutoff from the bit, never hard-code it
A typed-in `SMALL_TOOL_RADIUS = 0.130` sent Tab & Slot's 1/4"-bit dogbones (r = 0.125 + 0.002 = 0.127) and hand
0.125" fillets to the 1/8" bit, so a whole battery box ran on the 1/8". **Fix:** cutoff = `TOOLS['1/4']` radius −
`CORNER_FIT_TOL` (0.0005). Note `_concave_radius` returns `inf` for a loop with *sharp* inside corners (no arcs).
`commands/CamSetup/feature_finder.py` (`_cutout_tool`)

### CAM: `contour2d` chain selections follow the same cut-on-the-LEFT rule as `adaptive2d`
An inside profile of a through cut-out works with `createNewChainSelection` + `isReverted = ff.material_on_left(...)`,
the same as adaptive. Checked live: flipping `isReverted` on the built op made its feed path ~6" longer (outside).
Wood 10x8 test plate, old → new (CIC bits, inside profiles for cut-outs ≥1" wide, one tool change): 3/4" 26.6 → 8.4 min,
1/2" 17.7 → 6.3, 1/4" 9.3 → 3.9. `cam.getMachiningTime` takes feedScale in **%** (100) and rapid in **cm/s**.
`commands/CamSetup/cam_builder.py` (`add_inside_profile`)

### A/B test CamSetup code changes: exec the HEAD file under the package name with the old `cam_data` swapped in
`git show HEAD:...cam_builder.py` to a scratch file, `spec_from_file_location(pkg + '.cam_builder_old', path)`, set
`sys.modules[pkg + '.cam_data']` *and* `pkg_module.cam_data` to the old cam_data while you `exec_module` (relative
`from . import cam_data` reads the package attribute), then restore them. Run one or two plates per MCP call --
six generations in one script timed out the MCP request and its output was lost.

### Multi-pick on copies of one component: build per NATIVE body once, measure everything up front
Six `Battery_Dividers:N` are one component -- tabs added to one copy land on all six, and re-measuring copy 2 then
finds the tabbed edge. **Fix:** `find_joint` every pick pair *before* building; group joints by native
(body, face) -- `BRepFace ==` works on native faces -- so tabs build once per end face (check the copies' spans match
in native coords) and all slots on one face share one sketch + one cut. Re-find a face by point + normal
(`evaluator.isParameterOnFace`) if an earlier unit invalidated it. Tag the batch as one run so Edit rebuilds it all.
`commands/TabSlot/tab_slot_gen.py` (`find_joints`, `plan_units`, `build_many`, `_live_face`)

### Right-clicking a timeline GROUP gives `markingMenuDisplaying` an entity of `None` -- you can't tell which group
`args.selectedEntities` / `ui.activeSelections` hold `None` for a right-clicked group (seen live; reading `.objectType`
on it threw), and `TimelineObject` has no selected flag. **Fix:** treat a `None` entity as "maybe a group": show the
Edit item when the design has any tagged run, and let the edit dialog pick the run from a dropdown (newest first).
Right-clicking a plate or a feature inside an expanded group still identifies it directly (attributes).
`commands/TabSlot/entry.py` (`ui_marking_menu`, `_switch_run`)

### Rebuilding a grouped run in place: `TimelineGroup.deleteMe(True/False)` raises -- delete the items instead
Tab & Slot's Edit rolls back to its run and rebuilds it there. `group.deleteMe(True)` and `deleteMe(False)` both threw
`InternalValidationError : res` (live). **Fix:** `group.isCollapsed = False` (collapsed items have no index), note the
first item's index, `entity.deleteMe()` each item newest-first (features before sketches -- the empty group goes with
them), `timeline.markerPosition = start`, re-resolve the bodies by token, build, regroup, `timeline.moveToEnd()`.
Find a run's items by tagging every sketch/feature with one id attribute; a `TimelineGroup` has no `attributes`, so
read them off `group.item(k).entity`. A group's own `healthState` reads 5 (unknown) -- check its items, not the group.
`commands/TabSlot/tab_slot_gen.py` (`tag_run`, `read_run`, `rebuild_run`)

### Rounding the cusps a dogbone leaves: fillet the cut's cylinder edges that run along the cut axis
Where a dogbone circle crosses a straight side (or two overlapping dogbones meet) the material is a sharp convex
point. **Fix:** a feature fillet on the straight edges of `cutFeature.faces` cylinders parallel to the cut direction
-- every such edge is a cusp, narrow overlapping slots included. Far easier than sketch fillets on circles. Gotcha:
reading `FilletFeature.edgeSets.item(0).edges` afterwards raises "Didn't roll editing feature back"; use `feat.faces`.
`commands/TabSlot/tab_slot_gen.py` (`_round_cusps`)

### `inputChanged` sees the previous preview's geometry -- don't measure picked bodies there
Tab & Slot re-detected its joint on every input change and got 1.141 in for a 10 in joint (a shoulder piece between
the preview's tabs); the layout check then failed, validation blocked, and the preview never came back to fix it.
**Fix:** measure in `executePreview` (old preview already rolled back) and cache it per pick pair; `inputChanged`
reuses the cache. Don't let a possibly-stale measurement disable OK. Also: an exception in `commandCreated` (here,
indexing an empty list left over from the last run) leaves a dialog with only the inputs made before it.
`commands/TabSlot/entry.py` (`_joint_for`, `_refresh`, `command_preview`)

### API `addThreePointRectangle` adds NO constraints, `line.isFixed` leaves its endpoints free, `project()` of another sketch's line returns nothing
Found while making the Tab & Slot sketches fully constrained (checked live, curve-by-curve `isFullyConstrained` dump).
**Fix:** add `parallel(top, bottom)` + `perpendicular(each side, bottom)` yourself; fix an anchor axis by setting
`startSketchPoint.isFixed`/`endSketchPoint.isFixed`; instead of projecting, give each sketch its own fixed axis and
put corner points on it (`addCoincident(pt, axis)` + aligned distance from the axis start).
`commands/TabSlot/tab_slot_gen.py` (`_rect_on_axis`, `_Sk.axis`, `build`)

### Dogbone relief: circle of radius r centred r from the corner along the open quadrant's bisector
It passes through the sharp corner, so the bit (radius <= r) reaches it. Slots: bisector points into the slot. Tab
roots: away from the tab and towards the mating plate. Check the bit fits the slot width too (1/4" bit vs 1/8" plate
slot fails). Sketch each plate on its own face and cut/join through its thickness: that matches what the CNC cuts.
`commands/TabSlot/tab_slot_gen.py`

### A/B test CamSetup feeds without editing files: swap `cam_data.FEEDS[...]` in one MCP script
Reload `cam_data` + `cam_builder` (by `sys.modules` key), set `FEEDS['shapeoko'][mat]` to the old dict, `build_all` on a
scratch plate in a new doc, sum `cam.getMachiningTime(setup, 1, rapid, 0)`, `doc.close(False)`, repeat with the new
dict. SRPP 6x8 test plate: 473 s -> 146 s at 200 IPM. Through cut-outs (adaptive clears the whole slug) are ~65% of it.
`commands/CamSetup/cam_data.py`

### Placing inserted parts by `transform2`: add the snapshot *before* any as-built joint, or they snap back
Set `transform2` on 7 new inserts, then added rigid as-built joints in the same script: every part returned to its
insert position (identity) and the joints locked that in. **Fix:** set transforms -> `design.snapshots.add()` (check
`hasPendingSnapshot`) -> verify `occ.boundingBox` in a new script -> then add joints. Also: an 80-20 bearing pivot
(`bearing_gusset` + `1/2 Thunder Hex Bearing`) sticks the bearing 0.115" past the 1/8" plate, so a 1" arm can't sit
between gussets on a 1" post; and `Thunder Hex 0.5` is 36" stock -- insert it unlinked and set its `AlongDistance`
params to cut it to length. (Catapult arm pivot in Argos CAD.)

### As-built joints between proxies land in the lowest common component, not where you called `add`
`root.asBuiltJoints.add()` on two occurrences from the same sub-assembly stores the joint in *that* sub-assembly, so
`root.asBuiltJoints.count` undercounts. **Fix:** count across `design.allComponents`. Rigid as-built joints need
`geometry=None`. For a revolute joint, use `JointGeometry.createByCurve(circularEdge, CenterKeyPoint)` with
`ZAxisJointDirection` (the circle normal).

### Assembling library parts: `addExistingComponent(xrefComp, M)` lands at `M` only if the template was inserted at identity
A referenced component remembers its first `addByInsert` transform, and copies made with `addExistingComponent` came out
offset by it, even after the first copy was deleted. Components taken from *inside* another xref (e.g. bolts in
`80_20_Standard_Config`) ignored `M` entirely, and that config also pinned older versions of shared parts (1x1_1ft,
L_gusset) whose geometry was rotated. **Fix:** insert each part file directly with `addByInsert(df, identity)`, clone
it with `addExistingComponent`, then delete the template. If copies are already wrong, set
`occ.createForAssemblyContext(parentOcc).transform2 = M` and add a snapshot. Verify with `occ.boundingBox` in a
*separate* script, because it reads 0 in the same run that created the occurrence.
(Built the `catapult` design in Argos CAD this way.)

### CAM: 2D Contour's default lead-out arcs into uncut stock on an outside profile
The 90 deg lead-out arc swings away from the part into fresh sheet -- a full-width cut that loads the bit.
**Fix:** `doLeadOut` = `false`; the tool retracts straight up inside its own slot.
`commands/CamSetup/cam_builder.py` (`add_profile`)

### CAM: Bore ignores `threadPitch` -- `useAngle` (Use Ramp Angle, 2 deg) defaults on and overrides it
Changing the pitch from 0.01 to 1 in left the toolpath identical (`threadPitch.isEnabled` is False). **Fix:** set
`useAngle` = `false` before `threadPitch`. Also `nullPass` is "Repeat Passes" and doubles the bore time.
`commands/CamSetup/cam_builder.py` (`add_bore`)

### CAM: API-made 2D Contours default `maximumRampZStepdown` to `maximumStepdown` -- the ramp spirals at plunge feed
A 4-part profile took 135 min, 121 of it at the 10 ipm ramp feed: every layer ramped from the ramp clearance height
(above stock top) dropping only one stepdown per lap. UI-made ops default it to `tool_fluteLength`. **Fix:** set
`maximumRampZStepdown` to `tool_fluteLength`. To find time sinks, post each op and bucket G-code distance by `F`.
`commands/CamSetup/cam_builder.py` (`add_profile`)

### CAM: the Carbide 3D post rejects `tool_coolant='air'` ("Unsupported 'air' coolant")
It only maps flood (M7) and off. **Fix:** write `'flood'` or `'disabled'` for Shapeoko jobs.
`commands/CamSetup/cam_data.py` (`COOLANT`)

### CAM: the CAM product doesn't exist until Manufacture is opened -- and `itemByProductType` raises, not None
A fresh doc threw "failed to find product" from `doc.products.itemByProductType('CAMProductType')`. **Fix:** catch
`RuntimeError`, `ui.workspaces.itemById('CAMEnvironment').activate()`, then fetch it again.
`commands/CamSetup/cam_builder.py` (`get_cam`)

### CAM: `Setup.workCoordinateSystem` is in MILLIMETRES, and the stock box corners number 1=-X-Y 2=+X-Y 3=-X+Y 4=+X+Y
Unlike every other API length (cm), the WCS matrix origin came back 10x too big. Box-point corners (`wcs_origin_boxPoint`
= `'top 1'`..`'bottom 4'`) were verified live in the setup's own X/Y. Parameter choices are listed by
`param.value.getChoices()`; write CAM params by expression with units (`"0.25 in"`, `"27 in/min"`, `"18000 rpm"`,
`"'adaptive2d'"` with quotes for choices) -- all accepted. `commands/CamSetup/cam_data.py` (`PLATE_WCS_POINT`)

### CAM: an API `ChainSelection` cuts on the LEFT of its first edge -- even a closed loop in `adaptive2d`
No auto side detection via the API: a bearing hole whose circle edge ran clockwise got cleared *outside* (whole sheet).
Edge direction differs part to part (CW in one design, CCW in another). **Fix:** step 0.2mm left (`up x tangent`) of
the first edge and test it against the loop polygon built by chaining the edges' strokes; set `isReverted` when that's
material. Don't test with `face.evaluator` -- on bodies inside moved components it said "off face" every time.
Profiles: `createNewSilhouetteSelection`, but its default `loopType` is AllLoops -- every hole got a profile pass too;
set `loopType = LoopTypes.OnlyOutsideLoops`, `sideType = SideTypes.AlwaysOutsideSideType`. Round holes: `bore` `circularFaces` / `drill` `holeFaces`.
Proxy for "which side got cut": `cam.getMachiningTime(op, 1, rapid, 0)` -- outside clearing is ~20x longer.
`commands/CamSetup/feature_finder.py` (`material_on_left`), `commands/CamSetup/cam_builder.py` (`add_adaptive`)

### CAM: set curve selections on the *added* op; parameter names worth knowing
`pv = CadContours2dParameterValue.cast(op.parameters.itemByName('pockets').value)`, `sels = pv.getCurveSelections()`,
add, `pv.applyCurveSelections(sels)`. Dump `OperationInput.parameters` to find names: tabs `group_tabs`, spring pass
`nullPass`, bore pitch `threadPitch`. `commands/CamSetup/cam_builder.py`

### Passing a SketchPoint as an arc's center doesn't share it -- the arc gets its own free center
`addByCenterStartSweep(centerPt, ...)` left `arc.centerSketchPoint != centerPt`, so the whole outline could slide (found
by a probe dimension being *accepted*). **Fix:** `addCoincident(arc.centerSketchPoint, centerPt)` when they differ.
Also: after `parallel(top, bottom)` + `perpendicular(right, bottom)`, `parallel(left, right)` made a later
`addOffsetDimension(left, centerPt)` throw OVER_CONSTRAINTS while `left` was still free -- `perpendicular(left, bottom)` works.
`commands/BoltPattern/entry.py` (`_draw_kraken_outline`, `_draw_maxplanetary_outline`)

### Motor/gearbox outline dimensions (Kraken X60/X44, MAXPlanetary) -- from the vendor drawings
Kraken (WCP-0940/0941): body Ø2.367/Ø1.732", 2.498/1.866" overall to the wire bump's flat, bump on the missing-hole side;
bump sides aren't dimensioned -- taken as tangent at 45° (matches the drawing). MAXPlanetary (REV-21-2100/2101): 2.000"
square, sides parallel to the 0/180° face holes, 0.34" 45° chamfers on two corners, R0.155" ears flush with the face
on the other two (2.44" across). A sketch circular pattern runs CCW (checked live), so the code's MAXPlanetary holes
land at 0/45/180/225° = REV's view mirrored; the outline is mirrored to match.
`commands/BoltPattern/entry.py`

### "Click anywhere on the sketch" in a command: `command.mouseClick` + a ray onto the sketch plane
A `SelectionCommandInput` can't pick empty space. **Fix:** handle `Command.mouseClick` and use
`futil.viewClickToSketchPoint` (ray from the camera onto the sketch plane; ~1e-3 cm ortho, ~0.02 cm perspective, checked
live). Gotcha: a *native* sketch in a moved sub-component reports `sketchToModelSpace`/`origin` in its component's frame,
not world, so the helper swaps in the occurrence proxy first. Let a click on the current pick keep it
(`futil.sketchEntityViewDistance` <= 10 px), since whether mouseClick or the selection fires first isn't documented.
The click also sets a read-only StringValueInput, meant to re-trigger validate/preview (not yet confirmed in the live dialog). In a script, the camera you just
set reads stale until a few `adsk.doEvents()` calls.
`lib/fusionAddInUtils/geom_utils.py`, `commands/BoltPattern/entry.py`, `commands/CCDistance/create_cmd.py`

### Apply's pre-empted dialog still owns cleanup of the part it committed
After a C-C gear pair was committed with Apply, the next dialog's (pulley) Offset From couldn't pick the gear: its
bodies were still `isSelectable = False` from the preview ghosting. `command_destroy` bailed out early for the
pre-empted dialog (so it wouldn't clobber the new dialog's handlers) and skipped `_restore_preview_selectable`.
**Fix:** in that early-return branch, skip only the per-dialog state (handlers, highlight) -- still undo design-level
side effects left on the committed result.
`commands/PartsGen/entry.py` (`command_destroy`)

### Don't park picks in a hidden `SelectionCommandInput` -- they get dropped
C-C Auto Gen filled the (hidden) belt End Circles input: `addSelection()` returned True, yet the count was 0 right
after, and focus stayed on the hidden input so the user's next clicks vanished. An entity also can't sit in two
selection inputs at once. **Fix:** keep the input that holds the picks visible, and clear the source pick before
handing the same entity to another input.
`commands/PartsGen/entry.py` (`_handle_cc_auto_pick`)

### An MCP script can't open a command dialog -- `CommandDefinition.execute()` and `fireCustomEvent` are both swallowed
From a `fusion_mcp_execute` script, neither `execute()` nor firing Parts Gen's Apply custom event opened the dialog
(`activeCommand` stayed `SelectCommand`). **Fix:** don't try; test the logic a dialog calls (e.g. `getCCLineFromEntity`
on the real C-C lines) from a script, and leave the click-through to a manual check. Reload one command with
`mod.stop(); importlib.reload(mod); mod.start()`.
`commands/PartsGen/entry.py` (`_handle_cc_auto_pick`)

### Anything you set on preview geometry survives into the result when `isValidResult = True`
Click-through preview bodies (`isSelectable = False`) of a gear pair stayed unpickable after OK, so a belt's Offset
From couldn't select the 60T gear. **Fix:** tag each changed body with an attribute and undo the change for every
tagged body (`design.findAttributes`) in `command_destroy`; the tags only survive on a kept preview.
`commands/PartsGen/entry.py` (`_make_preview_unselectable`, `_restore_preview_selectable`)

### Build generated groups in the active component, not the root
Gears/belts/chains always landed in the root even with a sub-assembly active. **Fix:** `futil.add_occurrence_in_active`
(returns a root-context proxy; converts a world placement to the parent's frame). Anything that read `worldGeometry` of a
native entity or treated `transform2.translation` as "moved from 0" must go through the proxy's `transform2`.
`root.joints.add(...)` with a sub-component active files the joint in that component -- fine, left as is.
Every generator's top-level occurrence must use it (tube/sprocket/pulley/shaft were missed at first and still landed
in the root). Confirmed live: with the parent moved+rotated, `comp.sketches.add(root.xYConstructionPlane, proxyOcc)`
and `comp.sketches.addWithoutEdges(root.xYConstructionPlane)` both still put the part exactly at the world transform.
`lib/fusionAddInUtils/general_utils.py`, `commands/PartsGen/belt_gen.py` (`_cc_joint_offset_cm`, `_add_cc_joint`)

### A command dialog's OK/Cancel row can't hold custom buttons
There's no API to add an "Apply" button next to OK — `Command` only exposes `okButtonText`,
`cancelButtonText` and `isOKButtonVisible`. **Fix:** add a button-style `BoolValueCommandInput`
(`isCheckBox=False`) as the *last* input so it sits right above OK.
`commands/PartsGen/entry.py` (`apply_btn`)

### "Apply" (commit + keep going): re-execute the command def, never `doExecute(True)` from a CustomEvent
`doExecute(True)` fired from a CustomEvent logs "API Command destroyed during a callback" and leaves
Fusion's command state broken — after a few Applies, commits silently stop happening (preview still
builds) and autosave reports "Global command is running". **Fix:** from the CustomEvent, just call
`cmdDef.execute()` on the same command: the open dialog is pre-empted, and pre-empted commands with
valid inputs are executed like OK (`Command.isExecutedWhenPreEmpted`, default True). Restore saved
inputs in `commandCreated`, and disable the button when `areInputsValid` is False (invalid = dropped).
**Gotcha:** the new dialog's `commandCreated` fires *before* the pre-empted one's `destroy`, so a
module-level `local_handlers = []` reset in `destroy` wipes the new dialog's handlers (blank
BrowserCommandInput, dead inputs). Give each dialog its own list and only reset if it's still current.
`commands/PartsGen/entry.py` (`_on_apply_event`, `_restore_apply_state`, `command_destroy`)

### Thumbnail for a *generated* part: capture the viewport, not the cloud
A generated part (a Hardware spacer) has no DataFile for `.thumbnail`. **Fix:** build it alone at the
origin in a scratch doc (every other occurrence, origin and joints folders hidden), set an iso camera
and `fit()`, `saveAsImageFileWithOptions` (256px, `isBackgroundTransparent`), then
`futil.downscale_png` to 128. The result matches the white picker tiles.
`commands/PartsGen/hardware_thumbs.py` (`_preview_path`: a part's `thumb` key)

### Building a PartsGen part inside a folder component: add it to the native component, then proxy it
To file spacers under the Hardware folder, `_create_shaft(parent_occ=...)` uses
`(parent_occ.nativeObject or parent_occ).component.occurrences.addNewComponent(m).createForAssemblyContext(parent_occ)`.
Hole-rim placement, joints and full constraining all worked unchanged inside it (checked live). Read
every selection before the first build when making one part per pick.
`commands/PartsGen/hardware_gen.py` (`create_spacers`)

### Pictures of library parts in a dialog: `DataFile.thumbnail`, pre-scaled, no PIL
`DataFile.thumbnail` is a `DataObjectFuture` (poll `.state` with `adsk.doEvents()`, then
`.dataObject.saveToFile(png)`) giving a 256x256 RGBA PNG; all 12 hardware parts took ~3 s.
`ImageCommandInput`/icons show PNGs at actual size and Fusion's Python has no PIL. **Fix:** cache per
part, box-downscale with `futil.downscale_png` (pure zlib). For a *clickable* thumbnail grid (ButtonRow
icons are too small) use `addBrowserCommandInput` + `command.incomingFromHTML`: page sends 'ready', is
answered via `args.returnData`; later updates go by `browserInput.sendInfoToHTML`. Pass the page as
`pathlib.Path(p).as_uri()` -- a bare Windows path's backslashes arrive as `%5C` ("site can't be reached").
`commands/PartsGen/hardware_thumbs.py`, `commands/PartsGen/resources/hardware_picker.html`

### Origin-modelled library parts (bolts, washers): joint the component origin, no face-finding
The Bolt and Washers files have their origin on the seat, +Z away from the face, bodies in one sub-occurrence (read
geometry via the proxy occurrence tree, not `component.bRepBodies`). **Fix:** `setWithCoordinateSystem(center, x, y,
out)` on `transform2`, then a rigid joint of `createByPoint(comp.originConstructionPoint.createForAssemblyContext(occ))`
to the rim; check origin + Z afterwards, retry flipped. A bolt-on-washer joint lands in the Hardware folder's `joints`.
A Z offset goes in `JointInput.offset` on a pre-offset placement; try both offset signs x both flips (`_rigid_joint`).
`commands/PartsGen/hardware_gen.py` (`_joint_origin`, `_washer_top_rim`)

### MCP test scripts DO persist in the user's open design -- clean up with `deleteAllAfterMarker`
Test plates and parts from `fusion_mcp_execute` runs were all still in the timeline on the next call (this contradicts
an older entry below). **Fix:** before testing, note `timeline.count`. Afterwards, check each item past that count is
yours, then set `markerPosition` to it and call `deleteAllAfterMarker()`. Parts go into the *active* component's
Hardware folder.

### Library parts are found by lineage URN, which survives moving the file between folders
Reorganising Parts_Gen into subfolders didn't break any insert, only the paths quoted in error text.
**Fix:** keep a `folder` key per part dict for messages; get the real path live by walking
`app.data.findFileById(urn).parentFolder` up (the project's root folder carries the project's name).
`commands/PartsGen/shaft_gen.py` (`PARTS_GEN_PATH`, `_insert_bearing`)

### A "folder" component per sub-assembly: component names are design-unique, so find it by attribute
Filing hardware in a `Hardware` component inside the active component: the second one Fusion silently named
`Hardware (1)`. **Fix:** tag it with an attribute and look it up by that (name match only as a fallback).
`design.activeOccurrence` is already a root-context proxy -- build under it and pass
`folder.createForAssemblyContext(active)` down; seating/joints in a rotated sub-assembly then work unchanged.
`commands/PartsGen/hardware_gen.py` (`_hardware_folder`)

### Joint a library part to a hole rim: check the seat's position + axis afterwards, not the full transform
A planar-face (CenterKeyPoint) to hole-edge rigid joint re-clocks a round part to the edge's X axis, so a whole-matrix
"did it move?" check read every correct joint as wrong and swapped a nested-plate bearing to the flipped (upside-down)
one. **Fix:** after `add()` compare only the seat's world centre and true normal to the placement; retry flipped only if
those changed. Into-the-part = minus the rim's flat neighbour face's true normal (native face, `_world_xform`). One cloud
insert + `occurrences.addExistingComponent(comp, identity)` per extra hole: 4 bearings in ~0.9 s.
`commands/PartsGen/hardware_gen.py` (`_moved`, `_hole_frame`, `create_hardware`)

### Hardware sometimes came out upside down: read the *part's* seat natively too, and keep the best joint try, not the last
The hole side was read natively, but the inserted part's seat face was read through its proxy `.geometry` (centre and
normal). For a second+ copy (`addExistingComponent`) that put `_place` off for 8 of 9 holes; in the live dialog it made
`_moved` reject every joint ("moved the part every way; kept the last one"), and the last try is `isFlipped=True`.
**Fix:** `_world_seat` reads `_native(seat)` and maps it through `_world_xform`. `_place` applies its move on top of the
current `transform2`.
Bolts still flipped about half the time in the dialog even though the post-add check *passed*, so that check can't be
trusted there. **Fix:** compute it up front: `isFlipped = part_axis · rim_normal < 0` (part_axis = the part
geometry's world Z, i.e. seat true normal or the bolt's +Z; rim_normal = `_world_circle(edge)` from native data), and
the offset sign = sign(out · rim_normal). 96/96 correct first try (bolts + bearings, both rims, offsets ±0.1 in,
plate 2 levels deep under rotated occurrences), also with the check forced blind. The JointGeometry
`primaryAxisVector` version of the same formula was wrong for half the rims (deep pick → local axis).
`commands/PartsGen/hardware_gen.py` (`_world_seat`, `_place`, `_rigid_joint`)

### `importlib.reload()` of a PartsGen module silently kills its commandTerminated sync hook
Editing a chain's C-C distance/tooth counts left the sprockets (and chain name) stale. The code was fine: `chain_gen`
and `belt_gen` had been reloaded from an MCP test script, which re-runs `_chain_sync_registered = False` /
`_chain_sync_handlers = []`, dropping the only reference to the live handler (garbage-collected, no error). `gear_gen`,
not reloaded, still synced. **Diagnose:** read `mod._chain_sync_registered` / `len(mod._chain_sync_handlers)` via
`sys.modules`. **Fix:** Stop -> Run the add-in (or call `register_*_sync()` again after any reload of `belt_gen`,
`chain_gen` or `gear_gen`). `commands/PartsGen/chain_gen.py` (`register_chain_name_sync`)

### `Sketch.referencePlane` raises for a sketch on a BRepFace unless the timeline is rolled back
Deleting a label cut + its sketch (`ConstructionPlane.cast(sk.referencePlane)`) threw "referencePlane is a BRefFace -
need to roll timeline back", which sent the sprocket's in-place update to its delete-and-rebuild fallback (user joints
lost). **Fix:** wrap the read in `try/except RuntimeError` and treat it as "no plane to delete".
`commands/PartsGen/sprocket_gen.py` (`_delete_cut`)

### Curved text on a round face: face sketch + `setAsAlongPath` on a fixed arc centred on the sketch's -Y
SketchArcs always run CCW and along-path text reads in the path's direction, so an arc over the top gives upside-down
text. **Fix:** sketch on the face (`sketches.add(face)`, normal points out, so both faces read right from outside with
no mirroring), draw the arc across the bottom (-Y) with its 3 points fixed, `setAsAlongPath(arc, True, Center, 0)`: text
sits *inside* the arc, tops towards the centre. Sketch every face before cutting any (a cut remakes faces).
`commands/PartsGen/sprocket_gen.py` (`_sketch_arc_label`)

### WCP double-hub sprocket geometry (measured off WCP's STEP files)
#25 (WCP-0558/0560/0581/2106): 0.375in hub-to-hub, 0.110in plate centred; #35 (WCP-0973/0975): 17/32in, 0.169in plate.
Both: Ø0.750in hubs, ~0.02in end chamfer, 0.039in hub-plate fillet, 1/2in hex; OD = ANSI P(0.6 + cot(180/N)) (not pitch
+ roller dia). Teeth are chamfered both sides at 1:4 (75.96 deg cone): 1/32in x 1/8in (#25), 3/64 x 3/16 (#35) -- skip it
and a smooth plate looks far too thick next to the real part even at the right width. STEP links are on each WCP product
page (`wcproducts.info/files/frc/cad/WCP-xxxx.step`); import with `importManager.createSTEPImportOptions`.
`commands/PartsGen/sprocket_gen.py` (`WCP_DOUBLE_HUB`, `_taper_rim`)

### A two-distance chamfer's distance order can't be predicted -- try both flips and check the removed volume
`addTwoDistancesChamferEdgeSet(edges, d1, d2, isFlipped, ...)` on a disk's rim: which face gets d1 isn't knowable up front
(and differs for the top and bottom edge). **Fix:** one feature per edge; add it, compare `body.volume` drop to the
revolved triangle `pi*d1*d2*(R - d2/3)`, `deleteMe()` and retry flipped if off. Chamfers survive a later diameter change.
`commands/PartsGen/sprocket_gen.py` (`_taper_rim`)

### Fusion can't nest timeline groups -- a sub-part that groups itself breaks the parent's group
`group_timeline_features` for a chain failed ("failed to create timeline group") because each sprocket had already
grouped its own features inside the chain's range. **Fix:** a `group_timeline=False` flag on the sub-part builder when
called from a parent that groups; verified live the chain and belt groups then form (belt with a 3D-print adapter too).
`commands/PartsGen/sprocket_gen.py` (`create_sprocket_for_chain`), `commands/PartsGen/pulley_gen.py` (`create_pulley_for_belt`)

### A commandTerminated sync that refuses an update must say so -- it fails silently otherwise
Switching a C-C gear to a motor pinion (drawn at 12T) left the 40T gear unchanged: `update_gear` refused
because 1/2in hex needs 17T or more, and only logged it, again after every command. **Fix:** fall back to a bore that
fits (SplineXS, 12T or more) and popup once per (gear, count). When testing a sync live via MCP, stub out
`futil.popup_error` or the modal box blocks the script. `commands/PartsGen/gear_gen.py` (`_sync_bore_type`)

### Jointing a part nested in a group component to a root sketch -- pass proxies, reset the native transform
Gear pairs live in a `Gears_...` group component, but the C-C circle is in root, so the joint must be a
root joint. **Fix:** `gear_occ.createForAssemblyContext(group_occ)` for the joint geometry; for the
flip-retry reset, set `proxy.nativeObject.transform2` (group at identity = world). Verified live; the
C-C sync via `root.allOccurrences` proxies still works. Also: never define a top-level `run` in an MCP
script -- the harness calls it and reports a bogus `TypeError` (and may roll the script back).
`commands/PartsGen/gear_gen.py` (`_create_gear_pair`, `_add_gear_cc_joint`)

### An exception in `command_created` leaves a dead dialog -- and `CommandInput.name` is read-only
Setting `dropDown.name = ...` threw in a helper called before the `futil.add_handler(...)` lines, so the
dialog still opened but no handler was wired: changing Part Type did nothing. **Fix:** labels are fixed
at `add*Input`; check the Text Command window for a `CommandCreatedEventHandler` traceback.
`commands/PartsGen/gear_gen.py` (`update_gear_dialog`)

### The MCP script tool closes a document the script created -- the *next* script runs on the user's doc
A test script did `app.documents.add(...)`; when it returned, the harness closed that doc and reactivated
another open doc ("Untitled (~recovered)"), so a follow-up "hide everything but the gears" script hid a
real doc's parts (undone). **Fix:** do every check *and* the picture (`viewport.saveAsImageFile`, then Read
the PNG) inside the script that made the doc; `assert app.activeDocument == doc` before any edit.

### An in-place resize needs no `rollTo` when no profile has to change -- drive the dimension parameters
Gear C-C sync: `SketchDiameterDimension.parameter.value` on the OD/pitch/hub circles, then delete and
re-add only the label/bore cuts at the end of the timeline. Faces survive; a user rigid joint to the
gear face stayed healthy through 18T->24T. (Pulleys with teeth still need the rollTo + profile swap.)
`commands/PartsGen/gear_gen.py` (`update_gear`)

### Text on a side face (e.g. a belt's back): sketch on the face, `setAsAlongPath` on a fixed construction line
A multi-line text box is axis-aligned to the face sketch's arbitrary x axis. **Fix:** `sketches.add(face)`, draw a
construction line along the face (`modelToSketchSpace`), fix both ends (sketch is then fully constrained), and
`setAsAlongPath(line, True, Center, 0)` -- text sits *above* the path, so drop the line half a text height; point it
along `up x outwardNormal` to read upright from outside. The face sketch's normal is outward, so cut Negative.
`commands/PartsGen/belt_gen.py` (`_add_belt_label`)

### `Path.create` fails on a sub-component's native sketch curves -- use `comp.features.createPath`
Belt teeth pattern: `adsk.fusion.Path.create(curves, noChainedCurves)` on the belt sketch's curves (native to the new
belt component, no assembly context) threw `InternalValidationError : Utils::getObjectPath`, so no toothed belt was
ever built. **Fix:** `workingComp.features.createPath(curves, False)` (the component that owns the feature), or proxies
via `curve.createForAssemblyContext(occ)`. `root.features.createPath` fails the same way.
`commands/PartsGen/belt_gen.py` (`extrudeBelt`)

### `futil.print_*` dumpers make their API calls even with `DEBUG` off
They build their f-strings (geometry, `isFullyConstrained`, ...) before `log()` drops them -- dozens of COM calls
per preview tick. **Fix:** guard them with `if config.DEBUG:` on preview paths. For a generator too heavy to rebuild on
every click, add an opt-out "Live Preview" checkbox (off = preview returns early and `isValidResult` stays False), not a
preview that quietly hides detail (see the tube-holes entry). Belt teeth-on preview: ~360 -> ~210 ms.
`commands/PartsGen/belt_gen.py`, `commands/PartsGen/entry.py` (`command_preview`, `tb_live_preview`)

### Test scripts: use the `__main__...FRCTools_py` modules, and have results written to a file
`sys.modules` holds stale copies of the add-in from past test sessions (`frcj.`, `frctest.`, `frcbelt.` ...), and
the MCP `script` tool can return an old traceback instead of this run's output. **Fix:** pick the key that starts
with `__main__` and ends with the module name; exec the file on disk into a new module to compare against the
old one; write results to a scratchpad file and read that. Don't `doc.close()` from a script -- one such close
timed out and Fusion crashed right after; leave scratch docs open for the user to close.

### `JointGeometry.primaryAxisVector` is component-native even 1 level deep -- check a joint's result, not its frames
Belt pulleys' C-C joints: for a C-C sketch in a component turned upside down, both geometries reported +Z (world was
-Z), so an offset sign taken from them sent the belt 4.45 cm the wrong way. **Fix:** add the joint, then measure the
moved part (orientation kept? displacement along its normal = +offset?); if the offset went the wrong way,
`joint.offset.value = -joint.offset.value` works right after `add()` (unlike `isFlipped`). Redundant joints
(revolute + belt-internal revolutes + cylindrical on the other pulley) solve healthy.
`commands/PartsGen/belt_gen.py` (`_add_cc_joint`)

### A `commandTerminated` sync hook fires for every dimension edit *inside* a sketch -- skip it while a sketch is open
Editing a pulley's diameter in a C-C sketch hung Fusion: each in-sketch dimension edit ended a command, and the belt
hook rebuilt the belt and `rollTo`'d the timeline for each pulley with the sketch still open (the doc showed 30T *and*
36T label groups from one session). **Fix:** return early while `Sketch.cast(design.activeEditObject)` is set (the
sync then runs once, on Finish Sketch), on cancelled commands, and on re-entry (module flag in `try/finally`).
`commands/PartsGen/belt_gen.py` (`should_run_part_sync`), `commands/PartsGen/chain_gen.py`

### Regenerating a part by delete + rebuild kills every joint the user made to it -- edit its features in place
Edit C-C's tooth-count change deleted the belt pulley's group and rebuilt it; the user's joints to its flange faces
went with it. **Fix:** keep the occurrences and features and edit them. The traps, all hit live:
(1) an item in a *collapsed* timeline group has no index, so `rollTo` raises "Associated feature is invalid" --
set `group.isCollapsed = False` first; (2) handles taken before `rollTo` misbehave after it ("value not in this
sketch", `InternalValidationError : curProfile`) -- re-fetch features/sketches with `itemByName`; (3)
`ExtrudeFeature.profile` can't be set once its current profile's curves are deleted -- draw the new profile in a
*new* sketch, swap, then clear the old one; (4) construction planes' `entityToken`s never compare equal.
Diameter changes via `SketchDiameterDimension.parameter.value` keep the flange faces, so joints to them survive.
(5) A sketch is only auto-hidden when a feature is first built from it -- one swapped in via `.profile` stays
visible, so set `sketch.isLightBulbOn = False` afterwards.
`commands/PartsGen/pulley_gen.py` (`update_pulley_teeth`)

### A world-space face search on a part inside a moved parent matches the wrong face
The belt pulley's adapter was jointed 1.03 cm high: `_bottom_flange_face` looked for z = -flange thickness in world
space, and with the user's belt jointed 1.03 cm down it matched the underside of the *top* flange (0.9 + 0.1346).
**Fix:** search `occ.component.bRepBodies` (local frame) and return `face.createForAssemblyContext(occ)`. Place a
child relative to a sibling with `local.transformBy(sibling_root_proxy.transform2)`, set on the root proxy --
`transform2` on a native nested occurrence raises "can only be set on Occurrence proxy from root component".
`commands/PartsGen/pulley_gen.py` (`_bottom_flange_face`, `_add_adapter`)

### Walk the component tree first, then modify -- a rebuild mid-walk ends the scan silently
`_scan_and_update_belt_names` rebuilt one pulley while walking, the deleted component threw, the blanket `except`
swallowed it, and the belt's other pulley was never updated. **Fix:** collect `(comp, attr)` pairs, then process
each (`comp.isValid` check).
`commands/PartsGen/belt_gen.py` (`_scan_and_update_belt_names`)

### Solver-built profiles (rough geometry + tangents + `dim.value =`) fail at some sizes -- place points in closed form and fix them
The timing-pulley tooth sketches threw `VCS_SKETCH_OVER_CONSTRAINTS` for GT2 36-60T and `SOLVING_FAILED` for HTD 64/100T:
the solver had to drag rough guesses too far. **Fix:** solve one tooth in Python (tangent circles/lines, a bisection
for HTD's flank), fix its points, `addCircularPattern` about `sketch.originPoint`. Matched the old geometry to 1e-9 mm,
works 8-120T, 3-7x faster. Two traps: `addByThreePoints` rejects a ~0.008 mm arc (use `addByCenterStartSweep`), and
`JointGeometry.createByCurve(arc, CenterKeyPoint)` refuses an open arc -- keep a construction circle for joints.
`commands/PartsGen/pulley_gen.py` (`_htd_tooth_curves`, `_gt2_tooth_curves`, `_draw_tooth_profile`)

### Engrave text without exploding it: pin `SketchText.definition.rectangleLines` and extrude the SketchText
An exploded "18T" is ~50 loose curves (sketch never fully constrained) and was cut one profile per feature (~0.15 s
each, and the 8's counters got cut out too). **Fix:** fix each `rectangleLines[i].startSketchPoint` (4 calls ->
`isFullyConstrained` True), then `extrudes.createInput(sketchText, Cut)` + `participantBodies` in one feature. Pulley
build 3.7 s -> 0.5 s. Check `healthState` (text off the body = "No target body").
`commands/PartsGen/pulley_gen.py` (`_engrave_label_face`)

### A jointed part + adapter nested in another part's component: build both at identity, joint last
Belt-generated pulleys live inside the belt component and are revolute-jointed to its pitch circles; adding the
3D print adapter there worked (checked live, both bore types) by building the "<pulley>_Group" at identity in
the belt comp, passing `_add_adapter` root-context proxies (`group.createForAssemblyContext(belt_occ)`, then the
pulley through that), and adding the revolute joint *after* -- it moves pulley + rigidly-jointed adapter together.
The joint side must be the pulley as seen from the belt comp (`pulley.createForAssemblyContext(native_group)`).
`commands/PartsGen/pulley_gen.py` (`create_pulley_for_belt`)

### A planar-face joint (CenterKeyPoint) undoes a part's pre-placed clocking -- pass it as `JointInput.angle`
The SplineXS pulley adapter was pre-rotated 12 deg to line up its bore; `Joints.add()` snapped it back to 0 because
both faces' joint X axes read world X (`secondaryAxisVector` ignored the occurrence's rotation). **Fix:**
`joint_input.angle = clock * target_n.z` -- the angle is about the joint's Z (the target face's normal, -Z for the
pulley's bottom face), so it's the negated +Z turn. Confirmed live: transform unchanged by the joint.
`commands/PartsGen/pulley_gen.py` (`_add_adapter`)

### Combine Cut across components: add it in the *target's* component with root-context proxies
Pocketing a pulley with a linked 3D-print adapter: `pulleyOcc.component.features.combineFeatures.createInput(
pulleyOcc.bRepBodies.item(0), [adapter_proxy_body])`, `CutFeatureOperation`, `isKeepToolBodies = True` works with
both occurrences inside a group component (healthy; volume drops by exactly the adapter's). Check `healthState`.
`commands/PartsGen/pulley_gen.py` (`_add_adapter`)

### A cut extrude in a new component also cuts *other* components' bodies it overlaps
Pulleys are built at the origin; a second pulley's bore/label cuts went through the first one (and into a user's
existing pulley), and deleting the test occurrence left broken cached-geometry cuts behind. **Fix:** always set
`ext_in.participantBodies = [comp.bRepBodies.item(0)]` on cuts (`addSimple` can't). Test in a scratch doc
(`app.documents.add(...)`, `close(False)`) — MCP `undo` after scripts that build several parts only partially undoes.
`commands/PartsGen/pulley_gen.py` (`_add_bore`, `_engrave_label_face`)

### WCP SplineXS geometry isn't published — measure it off WCP's own STEP
WCP docs only give Ø0.313 (8 mm); their drawings are rasters. **Fix:** open a WCP part with the bore (e.g. WCP-1021
SplineXS to 3D Print Adapter) and section it with `TemporaryBRepManager.planeIntersection`: 15 lands on Ø0.2808",
involute flanks ≈ straight lines tangent to an R0.0105" bottom arc (≤0.0006" error). Offset = grow both radii, shift
flank along its normal (stays tangent).
`commands/PartsGen/pulley_gen.py` (`SPLINEXS_*`, `_splinexs_bore_points`)

### In a big assembly every API call costs ~0.1 s -- count calls on the preview path
Tube preview took 4.9 s in a 314-feature doc (0.9 s in a small one). **Fix:** fewer calls, not smarter geometry:
`sketches.add(face)` already projects the face's edges (don't `project()` them again); draw geometry at its final spot
and add dimensions only on the committed build (no `.value =`); wrap drawing in `sketch.isComputeDeferred`; merge
sketches/features where one profile does the job (outer+inner rect -> one sketch, extrude the 2-loop profile). Profile
with cProfile via the MCP script tool; `adsk._fusion.*` tottime shows the expensive calls. Got 4.9 s -> 1.8 s.
`commands/PartsGen/tube_gen.py` (`_create_tube`, `_add_face_holes`)

### Don't use a sketch line as a rectangular-pattern direction and flip it with a negative spacing
Which way the pattern runs along a (projected) sketch line doesn't reliably follow start->end, and `-1 in` flipped it on
one face but not another; instances off the body are silently dropped (health stays OK). **Fix:** draw a construction
line from the corner pointing the way you want. Verify patterns by counting cylinder faces, not `healthState`.
`commands/PartsGen/tube_gen.py` (`_add_face_holes`)

### MCP `readOnly` scripts can still add an undo step
Cleaning up test geometry with `fusion_mcp_update undo` once undid an empty step instead of the test script's
transaction. **Fix:** after each undo, re-check the timeline count/names before undoing again.

### `ThroughAllExtentDefinition` cuts can fail with "No target body!" -- use a sized `DistanceExtentDefinition`
In a big assembly doc, tube seed-hole cuts from a sketch on the body's face computed as "No target body!"
(health warning, nothing cut) whatever the direction or participantBodies; the feature pattern of that cut then
throws `PATTERN_FEATURES_NO_PASTE_INT_EDGES`. **Fix:** a distance cut of the body's depth along the face normal
(+ margin) works. Check `feature.healthState` after `add()` -- a failed cut doesn't raise.
`commands/PartsGen/tube_gen.py` (`_add_face_holes`)

### Hide a generated joint with `joint.isLightBulbOn = False` on the object `Joints.add()` returns
Setting it while walking `design.allJoints` / `rootComponent.joints` throws `InternalValidationError :
parentJointOccs` for many existing joints (nested/imported). **Fix:** set it right after `add()` on the
returned joint -- works for root and group-component joints alike; wrap it, it's cosmetic.
`commands/PartsGen/shaft_gen.py` (`_hide_joint`)

### "Joint left the shaft unrotated" is not "joint kept it as built" when the build frame was native
Shaft came out backwards: the profile-joint safety net saw a rotated occurrence and re-added the joint flipped,
but the shaft had been built in the hole's native frame (entry below), so the *correct* joint rotates it by the
plate's tilt. **Fix:** compare which side of the hole the body lies on -- raw hole read + as-built body before the
joint, `_world_circle` + body through `transform2` after -- and only fall back to `_is_unrotated` without a hole.
`commands/PartsGen/shaft_gen.py` (`_shaft_side`, `_create_reference_joint`)

### In the live dialog a deep pick's `.geometry` comes back native -- rebuild world values from `nativeObject` + `assemblyContext.transform2`
Bearing seats silently came out 0 (flanges sunk into the plate): the picked hole on `Hood_Group:1+Hood_Plates:1`
reported its centre in Hood_Plates' native frame inside the dialog, while the proxy body's edges read world, so
no rim matched. A script run never reproduces it. **Fix:** never mix proxy reads across entities; take
`entity.nativeObject` geometry and transform it by `entity.assemblyContext.transform2` (full world transform,
confirmed 0.0 error 3 levels deep), and run B-Rep searches on the native body with world inputs mapped back.
`commands/PartsGen/shaft_gen.py` (`_world_xform`, `_world_circle`, `_bearing_seat_depth`)

### To group generated parts in a parent component, build them inside it -- don't `moveToComponent` afterwards
`Occurrence.moveToComponent()` on a jointed shaft + bearings reset the shaft to its pre-joint transform
and left the bearing joints with `occurrenceOne/Two = None`. **Fix:** create the group occurrence first
(identity transform), add children via `group.component.occurrences.addNewComponent/addByInsert`, and
use `child.createForAssemblyContext(group)` everywhere a root-level occurrence was used -- joints,
face proxies and `transform2` then work unchanged (Fusion files the bearing joints under the group).
`commands/PartsGen/shaft_gen.py` (`_create_shaft`, `_insert_bearing`, `shaft_outer_occurrence`)

### Adding a library part (e.g. a bearing): insert by lineage URN, pre-place it, then use a no-op rigid joint
`app.data.findFileById('urn:adsk.wipprod:dm.lineage:...')` (no `?version=` = latest) +
`occurrences.addByInsert(file, identity, True)` took ~0.2 s live. Linked insert fails across projects,
so fall back to `isReferencedComponent=False`. **Fix:** find the mating face by generic geometry, not
per-part radii, so one finder serves every bearing/bushing: largest circle = flange → its planar face
at the part's axial extreme = outer flange face → smallest coplanar annulus (`loops.count >= 2`, min
area) = bearing inner race / bushing flange face. Walk `occ.childOccurrences[..].bRepBodies` (reliable
2 levels deep). Set `transform2` from `Matrix3D.setToRotateTo(n_part, n_shaft)` + translation; then
`Joints.add` with `isFlipped = true_n_a · true_n_b < 0` moves nothing. Tag the occurrence with an
attribute so Edit can delete it (deleting the shaft only cascades away the joint).
`commands/PartsGen/shaft_gen.py` (`_add_bearing`, `_find_bearing_face`, `delete_shaft_bearings`)

### Seat a flanged part on the *outside* of a plate, whichever plate face was picked
Collect the body's circular edges coaxial with the shaft, then `body.pointContainment()` a probe
just outside the hole wall, a hair outward from the pick: inside = material continues outward,
so the seat is the nearest rim beyond the pick (never a tube's far wall); outside = the pick is
already the outer face. Extend the ref end with `OffsetStartDefinition` (sign is along the
*sketch's* z) and the far end with a plane offset past Face 2.
`commands/PartsGen/shaft_gen.py` (`_bearing_seat_depth`, `_reliable_body`)

### A joint on a `Profile` uses the sketch normal as its axis; a new joint's flip can't be edited
Once the shaft starts behind its sketch plane, its start face is off the Reference Point, so
joint via `JointGeometry.createByProfile(profile.createForAssemblyContext(occ), None, Center)`.
Computing the no-op flip from the start face's outward normal gave a rotated shaft; the sketch
normal (`xDirection × yDirection`) is correct (verified both sketch orientations). Setting
`joint.isFlipped` right after `add()` raises "Cannot be edited before rolling back". **Fix:**
delete, reset `occ.transform2` to identity, re-add flipped.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### `ConstructionPlaneInput.setByOffset(face, d)` offsets along the face's *true* normal
The shaft fallback plane computed `d` from the raw `Plane.normal`, so a reversed Face 2 put the
shaft on the far side of it (seen live: 10..19 instead of 1..10). **Fix:** use `_true_face_normal`
for a BRepFace base plane when computing `d`.
`commands/PartsGen/shaft_gen.py` (`_offset_plane_parallel_to`)

### A default-on option that validation rejects hides the whole preview
`areInputsValid = False` suppresses `executePreview` entirely, so PartsGen Shaft in Custom Length
(Create Joint defaults on, needs a Reference Point) showed no shaft at all in an empty design.
**Fix:** don't let a *default* value fail validation -- uncheck Create Joint on entering Custom
Length when no Reference Point is picked.
`commands/PartsGen/entry.py` (`command_input_changed`)

### Once inputs live in a GroupCommandInput, `InputChangedEventArgs.inputs` is only that group
`args.inputs` in `inputChanged` is the collection holding the *changed* input, so `itemById` misses
inputs in other groups. **Fix:** use `args.input.parentCommand.commandInputs` (or
`args.command.commandInputs` in execute/preview), whose `itemById` searches every group.
`commands/PartsGen/entry.py` (`_add_dialog_groups`), `commands/CCDistance/create_cmd.py`

### Drilling a tube: one through-all seed cut per wall *direction*, not one wall-thick cut per face
Tube holes were sketched/cut/patterned on all 4 outer faces, each cut only `wall_thickness` deep. **Fix:**
keep one outer face per normal direction (skip faces with `|n·kept_n| > 0.5`) and cut with
`ThroughAllExtentDefinition` + `participantBodies=[body]` so it drills both walls without touching
other bodies — 2 sketches + 2 patterns. Verify by counting cylinder faces (2×1×10": 60, 2×2×10": 80).
`commands/PartsGen/tube_gen.py` (`_add_face_holes`)

### `ConstructionPlaneInput.setByOffset`/`setByOffsetThroughPoint` take a ConstructionPlane, not just a BRepFace -- reuse the same fallback-plane helper for a picked point with no face to be parallel to
Extending PartsGen Shaft's "Create Joint" to Custom Length mode (previously Between-Two-Faces
only) meant a Reference Point could now be positioned with no Face 2 around to be parallel to.
The existing fallback helper (for a Reference Point with no usable hole axis) already built its
plane via `ConstructionPlaneInput.setByOffsetThroughPoint(face2, point)` / `setByOffset(face2,
dist)` -- confirmed via `apiDocumentation` that `planarEntity` on both methods is typed `Base` and
documented as "a planar BRepFace, ConstructionPlane, or Plane object", so passing
`rootComp.xYConstructionPlane` instead of a real face works identically. **Fix:** generalized
`_offset_plane_parallel_to_face2` to `_offset_plane_parallel_to(workingComp, base_plane, entity,
world_point)`, reused with `face2` in Between-Two-Faces mode and `rootComp.xYConstructionPlane` in
Custom Length mode -- no new construction-plane logic needed, just a generic parameter. Live-tested
via the Fusion MCP server (hand-built fake module tree, see the entry below on that technique):
Custom Length + a picked hole edge built coaxial with the hole (reusing the existing axis-face
path, unaffected), Custom Length + a picked flat face built normal to that face directly, and a
picked point with neither (fell through to this generalized helper) built parallel to world XY --
all three joined successfully afterward, since the joint only ever needed the Reference Point
entity, never the sketch plane.
`commands/PartsGen/shaft_gen.py` (`_offset_plane_parallel_to`, `_create_shaft`)

### `Joints.add()`'s default `isFlipped=False` does not mean "leave the part where it was built" -- and `BRepFace.geometry.normal` lies about direction even at zero occurrence depth
A regular Joint's default orientation is not "unflipped relative to how the part was already
placed" -- it's just whichever of the two valid alignments falls out of each side's own,
arbitrary raw axis sign. Live-tested with fully controlled geometry (two identical blocks, known
face orientations): joining two faces whose *true* outward normals point the same way needs
`isFlipped=False` to stay put and `isFlipped=True` to flip 180; two faces whose true normals
point opposite ways need the reverse. Confirmed the same rule holds for a real planar-face
(shaft end) vs. circular-edge (bearing bore) pair -- the actual PartsGen case. **The "true
normal" part is its own trap:** `Plane.cast(face.geometry).normal` can report the *identical*
raw vector for a shape's two opposite faces (confirmed live: a block's top and bottom both came
back `(0,0,1)`) -- this is the documented `isParamReversed` gotcha (see the extrude-direction
entry below), and it bites here **regardless of occurrence depth**, unlike the other proxy-depth
findings in this file. **Fix:** correct every raw face normal with
`if face.isParamReversed: normal.scaleBy(-1)` before comparing anything, then compute the
"no-op" `isFlipped` as `(sideA_true_normal.dotProduct(sideB_axis) < 0)` -- verified live to
floating-point precision (an exact identity rotation matrix), so a dialog's Flip checkbox can be
defined as "flip away from the already-built preview" instead of an unexplained coin flip.
`commands/PartsGen/shaft_gen.py` (`_true_face_normal`, `_natural_joint_axis`, `_create_reference_joint`)

### Fusion has no parametric "point at an edge's midpoint" or "point at a face's centroid" construction-point input
Widening PartsGen Shaft's Reference Point picker to accept any edge/face (to match the native
Joint tool's picking, not just points and circular edges) broke the existing "plane through the
point, parallel to Face 2" fallback: `ConstructionPointInput` only has `setByCenter` (circular/
spherical only), `setByPoint` (existing vertex/SketchPoint only -- a raw `Point3D` is rejected
outside direct-edit mode), `setByTwoEdges`, `setByThreePlanes`, and `setByEdgePlane` -- nothing
that takes an arbitrary edge or face and returns its midpoint/centroid as a parametric point.
`ConstructionPlaneInput.setByOffsetThroughPoint` has the same restriction on its `point` arg.
**Fix:** for the entity types that already have a real parametric point (vertex/sketch/
construction point, or a circular edge via `setByCenter`), keep using
`setByOffsetThroughPoint` (fully associative). For a straight/general edge or any face, resolve
the already-computed world `Point3D` (`_point_from_entity`, using `BRepFace.centroid` -- which
works for planar *and* non-planar faces alike, confirmed live -- and `BRepEdge.evaluator`'s
parameter-extents midpoint for a non-circular edge) and feed it to
`ConstructionPlaneInput.setByOffset(face2, ValueInput.createByReal(signedDistance))` instead,
computing `signedDistance` as `plane.origin.vectorTo(worldPoint).dotProduct(plane.normal)`. This
still places the shaft correctly, it just isn't associative if the picked geometry moves later
(verified live: residual distance came out exact to 1e-6 cm on a known offset).
`commands/PartsGen/shaft_gen.py` (`_offset_plane_parallel_to_face2`, `_plane_offset_point`, `_point_from_entity`)

### A regular `Joints.createInput`/`.add()` needs `JointGeometry` on both sides -- no `None` shortcut like `AsBuiltJoint` has for rigid
Confirmed via `apiDocumentation`: `Joints.createInput(geometryOrOriginOne, geometryOrOriginTwo)`
always takes two real `JointGeometry`/`JointOrigin` objects, unlike `AsBuiltJoints.createInput`
which accepts `None` for a rigid joint. Build geometry for both sides unconditionally, then still
call `setAsRigidJointMotion()`/`setAsRevoluteJointMotion(...)` the same way afterward. Also
confirmed live: `JointGeometry.createByNonPlanarFace` requires `MiddleKeyPoint` for a
cylindrical/conical face and `CenterKeyPoint` for a spherical/toroidal one -- passing
`CenterKeyPoint` for a cylinder is invalid per the API docs, so branch on the face's surface type
(`adsk.core.Sphere`/`Torus` vs. everything else), not a single hardcoded keypoint.
`commands/PartsGen/shaft_gen.py` (`_joint_geometry_from_entity`)

### A picked face 2+ occurrence levels deep can report a wrong Plane (origin AND normal) from `.geometry` -- confirmed for a plain `BRepFace`, not just `JointGeometry`
Live-debugged a real user report: PartsGen Shaft "Between Two Faces" with the Reference Point set
to a hex bushing's bore rim, 2 occurrence levels deep (`Shooter_Base:1+Bushing ...:2`), built the
hex shaft **1.9 cm (~0.75 in) away from the true bore axis** -- confirmed live via the Fusion MCP
server that the bushing's own bore is a single, perfectly straight axis (three stepped-diameter
rims along it all reduce to one line once each is transformed by the occurrence chain), so there
was no "picked the wrong hole" ambiguity to blame. Re-running the real, already-loaded
`_create_shaft` against the exact same stored `entityToken` reproduced the identical wrong offset
down to 4 decimal places -- not a one-off recompute race, a deterministic bug. Root cause, isolated
by comparing `_axis_plane_face`'s returned face against the same face read a different way
(`occurrence.bRepBodies` proxy): `Plane.cast(candidate_face.geometry)` on the face returned by
`_axis_plane_face(entity, axis)` (which walks `entity.faces` off the picked, already-proxied
`BRepEdge`) reported `normal=(0,-1,0)`, `origin=(8.91,-10.96,16.75)` -- while the *same face*, read
by indexing `occurrence.bRepBodies[i].faces` directly, correctly reported `normal=(-0.163,-0.987,0)`,
`origin=(7.01,-12.26,16.75)` (the true world plane, confirmed against the bore's own known-good
axis). Both faces have `area == 2.3964` and the same `assemblyContext.fullPathName`, so it's the
exact same face -- only the access path differs. **This generalizes the existing "2+ levels deep
reads a local, component-native frame" finding (previously only confirmed for `JointGeometry`'s
computed axis) to a plain `BRepFace.geometry` Plane reached via `edge.faces` on a proxy.** **Fix
status: not yet fixed** -- `_axis_plane_face`'s face is still usable for the *is-it-perpendicular*
test (that only compares directions, and happened to still pass here), but sketching directly on
it (`workingComp.sketches.addWithoutEdges(sketch_plane)`) bakes in whatever wrong frame
`.geometry` returned. A fix needs to get the plane's true world origin/normal from a source proven
reliable at 2+ levels (e.g. re-fetch the face through `occurrence.bRepBodies`/`.faces` indexing
instead of `edge.faces`, or derive the plane from the already-correct `ref_axis` + `centroid1`
instead of trusting the found face's own `.geometry`) before this ships to more users than the one
who reported it.
`commands/PartsGen/shaft_gen.py` (`_axis_plane_face`, `_create_shaft`)

### SUPERSEDED (shaft joint is a regular Joint again by explicit product decision) -- Don't fight `Joints.add()` to keep a part still -- use an `AsBuiltJoint`, which never moves either occurrence
*The shaft's joint moved back to a regular `Joints.add()` -- the user explicitly wants the joint-point
picking AND the resulting joint to behave exactly like Fusion's native Joint command, which includes
accepting that the shaft may reposition/rotate to align the two joint frames. That was the whole
problem this entry was fighting; it's now the intended behavior, not something to avoid. See
`_create_reference_joint` and `_joint_geometry_from_entity` in `shaft_gen.py`. The technical findings
below (proxy/axis behavior) are still accurate and worth knowing if this ever needs revisiting.*
`Joints.add()` **always** repositions its first occurrence so the two joint frames coincide, so
jointing a part that is already exactly where it belongs means hunting for an `isFlipped`/`angle`
pair whose repositioning happens to be a no-op. The four entries below are that hunt; it is
unwinnable whenever the picked entity is 2+ occurrence levels deep, because Fusion reads (and
internally uses) its local component-native axis -- live, every candidate rotated the shaft by the
same ~48 degrees (`rot_err=0.744`) and the user got a popup instead of a joint. Worse, probing is
not free: `joint.deleteMe()` does **not** restore the occurrence transform (confirmed live on a
shaft left behind by a failed run -- it was still carrying the last probe's 180-degree flip, which
a symmetric hex shaft hides perfectly). **Fix:** `rootComp.asBuiltJoints.createInput(occ1, occ2,
geometry)` -> `setAsRevoluteJointMotion(ZAxisJointDirection)` / `setAsRigidJointMotion()` ->
`add()`. It adds the same motion without moving anything, which deletes the whole problem rather
than tolerating it. Notes confirmed live: geometry must be `None` for rigid; `add()` returns null
on failure instead of raising; a `createByPlanarFace` JointGeometry **is** accepted; the
`AsBuiltJoint` doc's `rollTo` requirement applies only to the post-creation `setAs*JointMotion`
methods, not to `AsBuiltJointInput`'s; `AsBuiltJoint.timelineObject` exists, so timeline grouping
needs no change; and deleting the occurrence cascades the joint away, so right-click Edit's
delete-and-rebuild needs no sweep. Pass the **leaf** occurrence as `occurrenceTwo` (walk
`entity.assemblyContext` up only if it fails) -- jointing to the top-level group instead leaves the
shaft behind when a sub-assembly pivots.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`, `_joint_occurrence_chain`)

### SUPERSEDED (shaft joint is a regular Joint again, see entry above) -- Take a joint's axis from geometry you built at root, not from the user's deep pick
*Moot now that the shaft's occurrence is expected to move/reorient when the joint is created --
there's no longer a "silently wrong rotation axis" to hide, since a wrong axis would now show up
as a visibly wrong final position, same as it would with the native Joint tool. Still keeping the
shaft's own start face as one side of the joint geometry (see `_create_reference_joint`), since it
costs nothing and is reliably root-adjacent -- just not required for correctness anymore.*
Follows from the entry above: since an as-built joint no longer *moves* anything, the deep-proxy
axis bug (entry below) stops showing up as a visibly wrong position and starts hiding as a silently
wrong rotation axis -- much harder to notice or report. **Fix:** build the revolute geometry from
the **shaft's own** start face (`ref_face.createForAssemblyContext(workingOcc)`), not the picked
hole edge. The shaft's occurrence is a direct child of root with an identity transform, so its axes
are reliably world-space; its face centre is the Reference Point and its normal is the shaft axis,
so `ZAxisJointDirection` means "about the shaft". Verified live: rotation axis came out exactly
along the shaft, joint bound to the bearing itself.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### To sketch normal to a hole's axis, sketch on the face the hole is drilled through
Fusion has no parametric "construction plane through a point, normal to an axis":
`ConstructionPlaneInput.setByPlane` is direct-modeling only, and nothing else in
`ConstructionPlaneInput`/`ConstructionAxisInput` derives orientation from a bare vector.
**Fix:** a circular edge's own planar neighbour is by definition perpendicular to its axis, so
find it (`edge.faces`, keep the one whose `Plane.cast(f.geometry).normal` is parallel to
`Circle3D.cast(edge.geometry).normal`; the parallel test also rejects a chamfered rim) and sketch
straight onto it. The Reference Point is the circle's centre and lies exactly on that face, so no
offset plane is needed at all -- which also avoids a zero-distance `setByOffsetThroughPoint`.
This is what makes a PartsGen shaft coaxial with the bearing it passes through instead of merely
perpendicular to Face 2.
`commands/PartsGen/shaft_gen.py` (`_ref_axis`, `_axis_plane_face`, `_create_shaft`)

### Read an extrude's direction off the *sketch*, never off the face or plane it sits on
`ExtentDirections.Positive/Negative` is measured against the sketch's own normal, while a
`BRepFace.geometry.normal` flips with `isParamReversed` -- so deriving the direction from the face
is a latent 180-degree bug that only shows up on some faces. **Fix:**
`sketch.xDirection.crossProduct(sketch.yDirection)`; both are documented to be in model space.
`commands/PartsGen/shaft_gen.py` (`_extrude_direction` callers)

### A proxy's `.geometry` can report component-native values while the design is mid-recompute
Reading a picked circular edge's normal right after an undo gave `(-0.744, 0.668, 0)`; the same
read on the same entity after the design settled gave the true world `(0, 1, 0)`. Self-consistent
comparisons between two reads of the *same* entity stay fine (which is why the face search above is
safe), but don't mix such a read with one from a different component. **Fix:** where a world vector
really matters, take it from something unambiguous -- a sketch's `xDirection`/`yDirection`, or a
`SurfaceEvaluator` normal.
`commands/PartsGen/shaft_gen.py` (`_create_shaft` length attribute)

### SUPERSEDED (shaft joints are as-built now, see top) -- A picked entity 2+ occurrence levels deep makes `JointGeometry`'s axis wrong -- but `isFlipped` still comes out right, so add `angle=pi` to the candidate sweep instead of trying to fix the axis
*The sweep it feeds is gone -- an as-built joint moves nothing, so no axis has to agree. The live finding about `JointGeometry`'s axis being local for a deep pick still holds and is why the joint geometry now comes from the shaft itself.*
Live-debugged a real user report: Shaft's "Create Joint at Reference Face" against a bearing bore
picked through `Hood_Group:1+Bearing ... :13` (two occurrence levels deep) failed every single
time, not intermittently -- the existing 6-candidate `isFlipped`/`angle` sweep (see the three joint
entries below) always exhausted itself. Root cause, confirmed live via the Fusion MCP server against
the user's real open document: `JointGeometry.primaryAxisVector`/`secondaryAxisVector` return the
entity's **local, component-native axis**, not the properly world-composed one, once the entity sits
2+ occurrence levels deep -- confirmed by reproducing the exact "wrong" reported value as
`(native edge normal) transformed by only the entity's OWN occurrence, ignoring its parent's`. This
reproduced identically for `createByCurve` on the edge and `createByNonPlanarFace` on the edge's own
cylindrical face, so it's the axis computation itself, not one particular constructor. Meanwhile
`.origin`, and raw B-Rep reads (`BRepEdge.geometry.normal`, `Cylinder.axis`,
`Plane.cast(face.geometry).normal`) all correctly compose through the *full* proxy chain and agree
with physical reality -- only `JointGeometry`'s own computed frame is wrong. **Counterintuitive
finding:** switching `_frame_correction`'s `isFlipped` decision to use the reliable raw normal
instead did **not** fix it (tried both flip choices with the reliable axis, both landed ~90-180
degrees off) -- `Joints.add()` demonstrably uses the *same wrong, local* axis internally that
`primaryAxisVector` reports, not the true world one, so no external isFlipped choice computed from
correct data can compensate. What *did* work, confirmed live down to `rot_err ~ 1e-32`: keep
`_frame_correction`'s existing (buggy-but-internally-consistent) `isFlipped` computation exactly as
it was, and just make sure `angle = pi` is always one of the tried candidates, in addition to
whatever `angle` `_frame_correction` guesses from the (equally unreliable)
`secondaryAxisVector`-based math. Once `isFlipped` correctly forces the two Z axes onto the same
line (which it still does, since the bug is self-consistent), whatever residual clocking is left
turned out to be a *clean half-turn* about that shared axis in this case, not a continuous
angle -- `{0, pi}` covers it regardless of what the unreliable computed `angle` said. **Caveat also
observed live:** even the winning candidate left a small (~0.5 cm) translation residual, most likely
unrelated pre-existing drift between this shaft's `ref_plane` (parametric, built once through
`setByOffsetThroughPoint`) and the bearing's *current* position in a 40-joint assembly that's kept
evolving since -- the existing code already tolerates this (it only pops the "left unjointed" error
when the *rotation* can't be resolved, and logs+ships a rotation-correct joint with any leftover
translation), so it wasn't chased further here.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint` candidate list)

### SUPERSEDED (shaft joints are as-built now, see top) -- The shaft-joint 180-degree flip, actually solved: read both `JointGeometry` frames *before* `Joints.add()` and compute `isFlipped`
*No joint of this kind is created any more. The live finding -- a hole has a rim edge at each end with opposite circle normals -- still holds.*
The two entries below chased this by trial and error and never got it. Real cause: a hole has a rim
edge at each end, with **opposite circle normals** (confirmed live -- the same hole offers
Z=(0,-1,0) and Z=(0,1,0)), so which rim the user clicked decided whether the solver flipped the
shaft. **Fix:** a `JointGeometry` publishes its computed frame before any joint exists --
`primaryAxisVector` is its Z, `secondaryAxisVector` its X, both world-space -- so set
`isFlipped = z1.dotProduct(z2) < 0.0` outright instead of probing. Verified live across all four
rims of one hole x Rigid/Revolute: 8/8 left the occurrence at exactly `rot_err=0, trans_err=0`,
with `isFlipped` False for the matching rim and True for the opposed one.
`commands/PartsGen/shaft_gen.py` (`_frame_correction`, `_create_reference_joint`)

### SUPERSEDED (shaft joints are as-built now, see top) -- `Matrix3D.isEqualTo` is an exact float compare -- it rejects a *correctly* corrected joint
*The identity-probing this describes is deleted. Its general warning about `Matrix3D.isEqualTo` having no tolerance still holds.*
This was what actually shipped the wrong shaft. The no-op case (`isFlipped=False`, nothing to
solve) is bit-exact and passes; the corrected case makes Fusion compute a rotation, which leaves
~1e-16 of dust, so `occ.transform.isEqualTo(Matrix3D.create())` says "still wrong" and the retry
loop falls through to its worst candidate. **Fix:** compare with tolerances, and score the 9
rotation elements separately from the translation length -- different units, and orientation is
what matters (a flip reads as `rot_err == 2.0`). Rank probes by `(rot_err, trans_err)` and keep the
*best*, never the last.
`commands/PartsGen/shaft_gen.py` (`_identity_deviation`)

### SUPERSEDED (shaft joints are as-built now, see top) -- `JointInput.angle` rotates about the joint's *primary* axis, so it can never undo a direction reversal
*Still true of `Joints`, but PartsGen no longer uses `isFlipped`/`angle` at all.*
`angle` spins about the joint's Z -- for a shaft joint that is the shaft's own axis -- so a
half-turn only re-clocks the flats. Sweeping `isFlipped x angle in {0, pi}` therefore has just two
distinct orientations, two wasted probes, and a fallback (`isFlipped=True, angle=pi`) that composes
the residual flip with a half-turn into a *different* 180-degree error. Only `isFlipped` changes
which way the part points; use `angle` solely to align the secondary axes.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### Persist a dialog's entity picks with `entityToken` + `Design.findEntityByToken`, and re-select them from `activate`, not `commandCreated`
PartsGen's right-click Edit used to drop Between-Two-Faces entirely (rebuilding the shaft at the
world origin and silently losing its joint) because the picks weren't stored. **Fix:** save
`entity.entityToken` as a component attribute; `findEntityByToken` returns a list and **preserves
the assembly context**, so a token taken from a selection proxy comes back as that same proxy
(verified live for both a `BRepEdge` and a `BRepFace`). Unlike `Component.entityToken`, BRep tokens
are reliable for this. `SelectionCommandInput.addSelection()` does nothing while inputs are still
being built, so re-select in a `command.activate` handler and stash the resolved entities in a
module global. Guard `entityToken` itself in try/except -- it throws on transient entities.
`commands/PartsGen/entry.py` (`_resolve_entity_token`, `edit_command_activate`)

### A shaft's stored length was the distance to Face 2's bounding-box *centre*, not its plane
`ATTR_LEN_EXPR` used the straight-line distance from the Reference Point to `_bbox_center(face2)`,
which overstates the shaft whenever Face 2 is wider than the shaft and the pick is off-centre --
so the Custom-Length fallback on Edit rebuilt it too long. **Fix:** project onto Face 2's plane:
`abs((p - plane.origin) . plane.normal)`. Verified live: 7 in for a 7 in span.
`commands/PartsGen/shaft_gen.py` (`_create_shaft` attribute block)

### SUPERSEDED (see the top three joint entries) -- The reference-face-joint 180-degree flip has (at least) two independent causes, not one -- `isFlipped` alone didn't cover both
*The four-combination sweep this prescribes was the bug, not the fix: it kept its worst candidate
because `isEqualTo` rejected the good one. Kept for the live evidence it records.*
The `isFlipped`-retry fix (previous entry) resolved the flip for a simple test box with a
directly-sketched hole, but a real user's tube -- whose hole came from
`rectangularPatternFeatures` (see `tube_gen.py` `_add_face_holes`), not a plain sketched circle --
still came out 180 degrees wrong (confirmed live: measuring the occurrence transform's rotation
angle via its trace gave exactly 180.0 degrees, about an axis unrelated to the one `isFlipped`
alone corrected in the simpler case). **Fix:** don't rely on a single boolean toggle. Try every
combination of `JointInput.isFlipped` (False/True) *and* an explicit `JointInput.angle` half-turn
(0/pi radians) -- four attempts total -- deleting each failed one before the next, keeping
whichever leaves the occurrence at identity. If somehow none of the four work, log a warning
(`futil.log`) instead of silently shipping a wrong orientation with no signal. Never assume a
single geometry-based reproduction proves a fix generalizes to how the same-looking geometry was
actually built (sketched vs. patterned vs. otherwise) -- confirmed live these behave differently
here even though the resulting circular edge looks identical either way.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### `SelectionCommandInput.selectionCount >= 1` does not guarantee `selection(0)` succeeds
PartsGen Shaft's `_create_shaft` guarded its Face 2 read with `face2Sel.selectionCount < 1`
before calling `face2Sel.selection(0).entity`, mirroring the existing "defensive guard" pattern
for transient preview state -- but it still hit `RuntimeError: 3 : invalid argument index` on
`selection(0)`, confirmed live via a real user reproduction (a preview tick landed exactly
mid-click, right as a selection was being made). The count and the indexer can be
momentarily inconsistent, not just "either the count is 0 or the read succeeds". **Fix:** don't
trust the count as a precondition for the read; wrap `selection(0).entity` itself in
`try/except RuntimeError` and treat a failure exactly like "nothing selected yet" (return
`None`), same as any other transient/incomplete input state `executePreview` can call this
function with.
`commands/PartsGen/shaft_gen.py` (`_selected_entity`)

### SUPERSEDED (see the top three joint entries) -- A `Joint` between a `createByPlanarFace` side and a `createByCurve`/`createByPoint` side can silently rotate the whole occurrence 180 degrees -- detect it, don't assume a fixed `isFlipped`
*Its prescription (probe and retry) is replaced by computing `isFlipped` from the two geometries'
`primaryAxisVector`s up front. The live observations below still hold.*
Building the Shaft "Reference Point" joint (`_create_reference_joint`), the resulting shaft
occurrence sometimes came out **flipped 180 degrees and translated**, even though the joint's own
recorded origin coordinates matched exactly on both sides -- confirmed live: `occ.transform`
after `Joints.add()` was `[[-1,0,0,20],[0,-1,0,10],[0,0,1,0]]`, not identity, sending the shaft's
extrude the wrong direction (backward into the part it started from) even though nothing about
the extrude/positioning code itself was wrong. Root cause: `JointGeometry.createByPlanarFace`
(the shaft's own reference face) and `JointGeometry.createByCurve`/`createByPoint` (the other
part's point/circular edge) each pick their own default in-plane axes with no guarantee they
agree, and `Joints.add()` reorients the whole occurrence -- not just its position -- to reconcile
them. This reproduced identically for both Rigid and Revolute joints, so it's not specific to one
joint type. **Fix:** don't guess a fixed `JointInput.isFlipped` value. Build the joint, check
whether the occurrence stayed at its as-built identity transform
(`occ.transform.isEqualTo(Matrix3D.create())`), and if not, `joint.deleteMe()` (confirmed live
that this cleanly reverts the occurrence back to identity) and rebuild with the opposite
`isFlipped`. Confirmed live this self-corrects regardless of which way Fusion's default axis
inference happened to go for a given geometry combination.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### `ConstructionPlaneInput.setByOffsetThroughPoint` builds a shaft's sketch plane from a point instead of a picked face
Asked to change Shaft's "Reference Face" into a "Reference Point" (so the joint's target didn't
need a second, separate face pick -- see the point-vs-face-center entry below), the sketch still
needs an actual plane to be drawn on, not just a point. **Fix:**
`ConstructionPlaneInput.setByOffsetThroughPoint(face2, point)` creates a plane parallel to the
existing `face2` (the shaft's other end), offset so it passes exactly through the picked point --
`point` accepts a `BRepVertex`/`SketchPoint`/`ConstructionPoint` directly (a `Point3D` is only
valid in direct-edit/non-parametric mode and would fail here), and a circular edge needs
`ConstructionPointInput.setByCenter(edge)` first to get a usable point entity.
`ConstructionPlaneInput.setByPlane(plane)` -- the seemingly obvious "point + normal" constructor
-- explicitly fails in parametric mode per its own doc string, so it was never an option. The
resulting plane's own `.geometry.normal` (read *after* creating it, not assumed in advance) feeds
the existing face-to-face extrude-direction sign check unchanged.
`commands/PartsGen/shaft_gen.py` (`_plane_offset_point`, `_extrude_direction`)

### A SECOND confirmed Fusion crash from `cmdDef.execute()` + `doEvents()` in an MCP script -- this rule was already written down and got ignored anyway
An earlier entry below ("`fusion_mcp_execute` scripts can't drive a live interactive command
dialog" / "Driving Fusion's UI via script... can crash the app") already documented this exact
failure mode. It still got re-tried -- this time trying to probe whether `'CircularEdges'` is a
valid `SelectionCommandInput.addSelectionFilter` string by opening a throwaway command definition
via `cmd.execute()` and pumping `adsk.doEvents()` in a loop -- and it crashed Fusion again, this
time taking an unsaved user document with it. **Fix: there is no live-script way to test command
dialog behavior, full stop.** Answer "is this filter string valid" from Autodesk's own published
API docs/forum reference instead of probing live, and if a dialog-only behavior truly can't be
confirmed statically, say so to the user and have *them* test it interactively -- never call
`.execute()` on a command definition, or `doEvents()` in a loop, from any MCP script, for any
reason, even a read-only-seeming probe. This class of mistake is worth over-indexing on: the cost
of guessing wrong is an app crash and potential data loss in whatever document is open.
`commands/PartsGen/entry.py`

### A generator module can be live-tested via MCP even when the add-in isn't running at all
Verifying the new Shaft "Create Joint at Reference Face" option (`shaft_gen.py`) needed a real
Fusion session, but FRCTools wasn't loaded in it (no add-in to reuse via the usual
`sys.modules` suffix-lookup + `importlib.reload` trick). **Fix:** in one `fusion_mcp_execute`
script, hand-build a minimal fake package tree (`types.ModuleType` for each package level,
registered in `sys.modules` *and* set as an attribute of its parent so `from X import Y`
resolves either way) mirroring the real `commands.PartsGen.shaft_gen` -> `...lib import
fusionAddInUtils` relative-import chain, then `importlib.util.spec_from_file_location` +
`exec_module` the real files into it. This loads the *actual* `futil` and generator code with
zero add-in state touched. Combine with a duck-typed `CommandInputs` stub (`itemById` ->
small stub objects exposing just `.value`/`.expression`/`.selectedItem.name`/`.selection(i)
.entity`/`.selectionCount`) to call `_create_shaft(stub_inputs, constrain=True)` directly and
assert on real created geometry/joints — then `occ.deleteMe()` everything created, all inside
the same script call (a separate call starts a fresh Python process with nothing carried over).
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### Shaft reference-face joint: an explicit point beats a face's "center" keypoint for the far side
Live user testing of the first version (both sides built from `JointGeometry.createByPlanarFace(...,
CenterKeyPoint)`) confirmed the caveat noted in the entry below is a real problem, not just a
theoretical one -- the other part's face is rarely a clean symmetric rectangle/circle in a real
design, so its area-centroid "center" keypoint doesn't reliably land where the part was actually
built. **Fix:** keep `CenterKeyPoint` for the shaft's own reference face (it's always a symmetric
profile the code just drew, so its centroid is exactly where it should be), but require the user to
explicitly select a **point** (`BRepVertex`/`SketchPoint`/`ConstructionPoint`, via a `SelectionCommandInput`
filtered to `Vertices`/`SketchPoints`/`ConstructionPoints`) for the other part's side, and build that
side with `JointGeometry.createByPoint(point)` instead of a face. Also renamed the "Face 1" dialog
label to "Reference Face" since that's what it actually is/positions the shaft from.
`commands/PartsGen/entry.py` (`joint_point_selection`), `commands/PartsGen/shaft_gen.py`
(`_create_reference_joint`)

### `JointGeometry.createByPlanarFace`'s middle argument is a required `BRepEdge`, not optional in signature but `None` is valid for `CenterKeyPoint`
The 3-arg signature is `(face, edge, keyPointType)` -- `edge` is only used to place the keypoint
along an *edge* (Start/Middle/EndKeyPoint); for `CenterKeyPoint` on the whole face it must be
passed as `None`, not omitted (the call is not overloaded to 2 args). Confirmed live: with
`None`, the returned geometry's `.origin` lands exactly at the face's bounding-box center for a
symmetric rectangular face -- matching the point the shaft was actually positioned at
(`_bbox_center(face1)`), so a joint built this way does not move either side. This alignment is
only guaranteed for a face whose area centroid coincides with its bbox center (rectangles,
circles); an irregular `face1` could in principle land its `CenterKeyPoint` somewhere slightly
off from where the shaft was actually built, since `_create_shaft` positions the shaft at
`_bbox_center(face1)` while `CenterKeyPoint` uses the face's true area centroid -- not yet hit in
practice, but worth knowing if a joint ever appears to snap a picked face1 slightly out of place.
`commands/PartsGen/shaft_gen.py` (`_create_reference_joint`)

### A persistent per-face color needs `BRepFace.appearance`, and it's safe to write from `command_execute` — just not from preview/inputChanged
PartsGen's reference-face indicator needed to survive after OK is clicked, not just during the
live preview. A `CustomGraphicsGroup` overlay (the right tool for the *live* preview highlight,
see the mesh-calculator entry below) is always transient — Fusion clears it on every preview
rebuild and it isn't a real design property, so it can't be what's still colored after the dialog
closes. **Fix:** copy an appearance out of `app.materialLibraries.itemByName('Fusion Appearance
Library')` into `design.appearances` via `addByCopy`, retint it through
`appearance.appearanceProperties.itemByName('Color').value = adsk.core.Color.create(...)`, and
assign it directly to `face.appearance` — confirmed live, and it renders on just that one face,
not the whole body. Do this only in the command's real `command_execute` (i.e. where
`_create_shaft`/`_create_tube` already run with `constrain=True`, their signal for "this is the
final build, not a preview tick") — unlike the `Occurrence.appearance` case earlier in this file,
which failed specifically because it was written from a live-preview/inputChanged context, this
same class of write is a normal, already-proven-safe design mutation once it's inside execute.
`commands/PartsGen/shaft_gen.py`, `commands/PartsGen/tube_gen.py` (`REF_FACE_COLOR`),
`lib/fusionAddInUtils/general_utils.py` (`get_or_create_appearance`)

### `BRepFace/BRepBody.meshManager.displayMeshes.bestMesh` throws on geometry created moments earlier — use `createMeshCalculator()` instead
Building a CustomGraphics highlight (PartsGen's reference-face indicator) for a body/face created
earlier in the *same* script or `executePreview` call: `displayMeshes.bestMesh` threw
`RuntimeError: 2 : InternalValidationError : count > 0` (confirmed live) because Fusion hadn't
cached a display mesh for the brand-new geometry yet — that cache only exists for geometry Fusion
has already rendered at least once (e.g. pre-existing bodies a user selected, as in
JointInspector). **Fix:** call `entity.meshManager.createMeshCalculator()`,
`.setQuality(adsk.fusion.TriangleMeshQualityOptions.NormalQualityTriangleMesh)`, `.calculate()` —
this computes the mesh synchronously on demand instead of depending on a cache, and works
immediately after the entity is created. `ExtrudeFeature.startFaces` itself is fine to query
right after a later participant-body cut on the same body (confirmed live: `.count` stayed 1
across the cut) — it's specifically the mesh cache that's unreliable on fresh geometry.
`commands/PartsGen/entry.py` (`_calc_mesh`)

### A component-naming live-sync must check for a user override before it renames on every geometry edit
PartsGen Timing Belt/Chain rename their component on every `commandTerminated` sync (`_update_belt_name`,
`_update_chain_name`) so the name always reflects the current tooth/link count as the user drags the
C-C distance. Adding an optional "Component Name" field meant that override would get silently
clobbered the next time the geometry changed. **Fix:** keep the geometry rebuild unconditional, but
add an early `return` right before the actual rename — guarded on a stored `custom_name` component
attribute — so a user-supplied name survives live edits while the body still rebuilds correctly.
`commands/PartsGen/belt_gen.py` (`_update_belt_name`), `commands/PartsGen/chain_gen.py` (`_update_chain_name`)

### A hand-built reference part's bore clearance is a fixed radial offset, not a scale factor — read it straight off the B-rep, don't guess
Asked to add a "Hex Spacer" option to PartsGen's Shaft Type dropdown (round OD, hex bore -- the
inverse of the same-size hex shaft) matching an existing hand-modelled part (`Hood_Spacer` in the
"Double Wheel Shooter" design) exactly. Read the part's actual `ExtrudeFeature.profile.profileLoops`
(not just the sketch's raw curve list, which also picks up unrelated projected/reference geometry
sharing the same sketch — see next entry) and compared its bore's measured apothem/corner-radius
against `SHAFT_HALF_HEX_FLATS_CM`/`SHAFT_HALF_HEX_ROUND_DIA_CM`. The difference was a **constant
0.008in** on both numbers, not a uniform percentage scale (0.032/0.030 — close but not equal, which
would be the wrong conclusion to draw from just eyeballing two ratios). Confirms clearance was
designed as a per-side radial offset (same "constant wall thickness offset" idea already used for
the MAXSpline bore), so `HEX_SPACER_CLEARANCE_IN = 0.008` is added to the apothem and corner-circle
radius separately, not multiplied through the whole profile.
`commands/PartsGen/shaft_gen.py` (`_hex_spacer_bore_dims_cm`)

### `ExtrudeFeature.profile` is the ground truth for "what's actually in this body" — a shared sketch's raw curve list isn't
Reading `Hood_Spacer`'s sketch curves directly (`sketchCurves.sketchLines`/`sketchArcs`/
`sketchCircles`) returned 4 unrelated hex/circle groups at 4 different centres — the sketch is
shared with (or has projected geometry from) other nearby parts in the assembly, all coexisting in
one `Sketch` object. Naively picking "the biggest circle" or "the arcs near the right coordinates"
would have used the wrong group. **Fix:** read `extrudeFeature.profile.profileLoops` instead — it's
the exact loop set Fusion resolved for that specific feature, with `loop.isOuter` distinguishing
the boundary from holes, and `loop.profileCurves[i].geometry` giving plain `Line3D`/`Arc3D`/
`Circle3D` with concrete start/end/center/radius — no sketch-wide filtering/guessing needed.
`commands/PartsGen/shaft_gen.py`

### `importlib.reload()` is safe when a change only *adds* names — the staleness trap is specifically about deletions
A separate entry below (`importlib.reload` in an MCP test script leaves ... stale`) warns that
reloading doesn't clear names the new source deleted. Adding the Hex Spacer shaft types only added
new constants/branches to `shaft_gen.py`, never removed any, so `importlib.reload(sg)` on the
already-imported module (looked up by suffix, `[m for m in sys.modules if
m.endswith('commands.PartsGen.shaft_gen')][0]` — Fusion's add-in loader mangles the real module name
into something like `__main__<url-encoded-full-path>`, not the plain `FRCTools...`) picked up the
edited `_create_shaft` cleanly. This let the *real* function (not a re-typed copy) be exercised live
with a duck-typed fake `CommandInputs` (`itemById` returning small stub objects with `.value`/
`.expression`/`.selectedItem.name`) to build an actual part and verify its geometry, then clean up
with `occurrence.deleteMe()` — no dialog, no Stop→Run, no restart.
`commands/PartsGen/shaft_gen.py`

### Multi-radius wavy profiles: `addTangent` between arcs can snap to the wrong branch — fix every point instead
Building the REV MAXSpline profile (6 lobes, each flank a major-arc + minor-arc joined by two
off-axis blend arcs) by chaining `addCoincident` + `addTangent` between the blend arcs looked
correct on paper but the solver kept collapsing the whole loop or flipping a blend to the wrong
side, because two arcs of known radius sharing one fixed point still leaves an angular DOF that
`addTangent` resolves ambiguously once several such joints interact in one solve. **Fix:** since
every vertex (including each blend arc's off-axis centre) has a closed-form polar formula anyway,
skip dimensions/tangency entirely and set `sketchPoint.isFixed = True` on every arc's start, end,
*and* centre point — same trick `_anchor_point` already uses for one point, just applied to the
whole profile. Zero solver ambiguity, verified with `sketch.isFullyConstrained`.
`commands/PartsGen/shaft_gen.py` (`_draw_maxspline`)

### REV MAXSpline profile has no public tooth-count/blend-radius spec — read it off the STEP B-rep live in Fusion
REV's drawing (REV-21-2520-DR.pdf) only gives major/minor OD (34.9/28.55 mm) and calls the bore a
plain 25.4 mm round hole; it never states the tooth count or the two blend-arc radii that make up
each flank, and the raw STEP text is too ambiguous to hand-parse (repeated near-duplicate radii
from float noise). **Fix:** `importManager.importToNewDocument()` the STEP in a scratch Fusion doc,
then read `face.loops[i].edges[j].geometry.{radius,center}` on a planar end face directly — this
gives exact arc radii/centers/angles straight from the real B-rep. That's how the 6-tooth count,
the two blend radii, and the junction angles below were confirmed (the bore turned out to be a
matching scalloped shape too, constant ~0.062" wall thickness — simplified to a plain round hole
in the add-in since REV's own drawing does the same).
`commands/PartsGen/shaft_gen.py` (`_draw_maxspline`)

### Sketch curves drawn at identical coordinates are NOT merged — you get zero constraints
Building a closed loop by passing the same `Point3D` to consecutive `addByTwoPoints` /
`addByThreePoints` calls yields a valid single profile, but `sketchPoints.count` shows every
endpoint still separate and `geometricConstraints.count == 0`, so the "closed" loop can be dragged
apart and can never be fully constrained. **Fix:** explicitly
`addCoincident(curve.endSketchPoint, nextCurve.startSketchPoint)` around the loop, then constrain
the rest. Check the result with `sketch.isFullyConstrained` rather than assuming.
`commands/PartsGen/shaft_gen.py` (`_draw_rounded_hex`)

### Constraining a sketch costs ~13 ms per constraint — too slow for executePreview
Fully constraining the 12-curve rounded hex (30 constraints/dimensions) took ~400 ms vs ~11 ms for
the bare geometry, and `isComputeDeferred` does not help — the cost is per API call, not solving.
**Fix:** give the draw helpers a `constrain` flag, skip it when called from preview, and set
`args.isValidResult = False` so `command_execute` rebuilds the committed part fully constrained.
`commands/PartsGen/entry.py` (`_run_part_creation`, `command_preview`)

### Dimensions added to already-correct geometry lock in what is there — no value-flipping
`addAngularDimension` picking the wrong quadrant, or a radial dim snapping to the wrong side, is a
non-issue if you build the geometry at exact coordinates *first* and then add dimensions without
setting `.value`. Each one captures the current measurement. Only the dimension's `textPoint`
matters — for an angular dim it selects which of the four quadrants is measured.
`commands/PartsGen/shaft_gen.py` (`_draw_rounded_hex`)

### WCP "rounded hex" = hex flats truncated by a circle; get the numbers from WCP's STEP files
The shaft-stock page only lists `.500" OD` / `.375" OD` and never the bearing-pilot diameter.
**Fix:** download the STEP from the product page's CAD table (WCP models in inches) and read the
radii straight out of it — 1/2" is 0.500" across flats ∩ Ø13.74 mm, 3/8" is 0.375" ∩ Ø10.24 mm,
both with a .159" bore. Draw it as 6 lines + 6 arcs whose endpoints all come from one polar
formula at the corner radius, so shared points land exactly on each other and the profile closes.
`commands/PartsGen/shaft_gen.py` (`_draw_rounded_hex`)

### `importlib.reload` in an MCP test script leaves `from ... import name` bindings stale
Reloading a generator module to test an edit without Stop→Run updates the module dict but not
`entry.py`'s already-bound `_create_shaft`, so the stale function hits NameError on any renamed
module global. **Fix:** rebind the importer's attribute after reloading
(`entry._create_shaft = sg._create_shaft`), or just Stop→Run the add-in.
`commands/PartsGen/entry.py`

### "Joints on this linked component" means boundary-crossing joints, not joints whose side *is* it
A pick inside a linked/external-reference component should answer "what mounts this link into my
design?", so Joint Inspector rolls the target up to the outermost ancestor with
`Occurrence.isReferencedComponent` True. Matching joints against that container occurrence exactly is
wrong both ways: the real mount usually hangs off a *child* of the link (confirmed live -- "FOV Off
v6:3" has **zero** joints on the container yet is jointed to a frame rail through its Camera_Mount
child), while joints whose side *is* the container are the linked document's own internal joints to
that document's root component, proxied into this context. **Fix:** match joints where exactly one
side is in the link's subtree (`fullPathName == root or startswith(root + '+')`) and take the inside
side as "this side".
`commands/JointInspector/entry.py` (`_linked_root`, `_find_boundary_joint_matches`)

### `Occurrence.bRepBodies` is not recursive -- a sub-assembly occurrence usually reports zero bodies
Every top-level linked sub-assembly in the user's robot reports `bRepBodies.count == 0`; all its
geometry belongs to child occurrences. Code that washes/inspects "the bodies of an occurrence" gets
nothing for exactly the assemblies it matters most for. **Fix:** walk `Occurrence.childOccurrences`
recursively and collect `bRepBodies` at each level -- and cap the result, since one CustomGraphics
mesh per body over a few hundred bodies stalls the viewport on every preview rebuild.
`commands/JointInspector/entry.py` (`_occurrence_bodies`)

### `Component.allJoints`/`allAsBuiltJoints` throws outright -- for the *whole design* -- once a linked/external-reference component is in the tree
Selecting a body inside a linked component (the chain-link icon in the browser, e.g. an "Insert
linked" reference to another document) made Joint Inspector's `_find_joint_matches` crash with
`RuntimeError: 3 : object does not belong to the occurrence's component`, raised directly from
Fusion's own `Component__get_allJoints` getter -- confirmed live via the Fusion MCP script tool that
`list(design.rootComponent.allJoints)` fails this way on a real 1206-occurrence assembly containing
such a link, with **zero** joints returned, not just the ones touching the link. The bug isn't
target-specific: it reproduces for *any* selection once the design contains such a component, because
the failure is in flattening the whole design's joints, not in matching a particular occurrence.
**Fix:** don't rely on the bulk `allJoints`/`allAsBuiltJoints` properties alone. Try them first (fast
path, works for every design without a link), and on `RuntimeError` fall back to building the same
flattened, root-proxied list by hand: walk `root.allOccurrences`, read each occurrence's *native*
`comp.joints`/`comp.asBuiltJoints`, and proxy each one individually via
`joint.createForAssemblyContext(occ)` inside its own try/except -- a joint that can't be proxied
through one bad occurrence is just skipped and logged, instead of taking down every other joint in the
design with it. Confirmed live on the same assembly: the fallback recovered 734 of 747 joints (13 more
came straight off the root component), with only the 59 genuinely unproxyable ones skipped.
`commands/JointInspector/entry.py` (`_all_joints_flat`)

### Don't drive `DcEditJointAssembleCmd` (or terminate it) from a script -- it crashed Fusion
Tried, with a joint selected, to invoke the internal "double-click edit joint" command definition
(`ui.commandDefinitions.itemById('DcEditJointAssembleCmd')`) via the MCP script tool to see if it
would open the real Edit Joint dialog pre-bound to that joint (hoping it behaved differently than
`EditJointAssembleCmd`, which was already confirmed to open blank -- see `_joint_to_edit` in
`commands/JointInspector/entry.py`). It did open a dialog, but bound to nothing (same blank/new-joint
state, confirmed via screenshot), and calling `ui.terminateActiveCommand()` on it right after crashed
Fusion outright. **Fix: don't.** There is no known API path to open the native Edit Joint dialog
pre-loaded with an existing joint -- stick with select + `FindInBrowser` (previous entry) and let the
user double-click it themselves.
`commands/JointInspector/entry.py`

### Selecting an entity doesn't expand its collapsed browser ancestors -- run `FindInBrowser` too
`ui.activeSelections.add(entity)` highlights the entity in the browser tree only if its parent
folders (component, Joints folder, etc.) are already expanded; if they're collapsed nothing visibly
happens. **Fix:** select the entity first, then execute the built-in command definition
`ui.commandDefinitions.itemById('FindInBrowser')` -- this is exactly what right-click > "Find in
Browser" runs, and it expands every collapsed ancestor and highlights the item. It acts on the
current selection, so the select-then-execute order matters.
`commands/JointInspector/entry.py`

### `activeViewport.refresh()` inside a command event can crash Fusion
`refresh()` pumps Fusion's message loop, so calling it from `executePreview`/`inputChanged` lets a
queued event run **re-entrantly** on top of the design writes the current pass is still holding --
Fusion dies outright rather than raising. **Fix:** never refresh from inside a command event that
modifies the design; `executePreview` is already part of the redraw cycle, so graphics built there
paint without asking. Refresh only from `destroy`, and keep a re-entrancy flag on `executePreview`.
`commands/JointInspector/entry.py`

### `bestMesh` on a hidden/stale body hands back a mesh that crashes `addMesh`
A body that is invisible, suppressed or mid-recompute returns an empty or inconsistent display mesh,
and `CustomGraphicsGroup.addMesh` takes the process down with it instead of raising. **Fix:** skip
`not body.isVisible`, and validate the mesh before drawing -- non-zero node count,
`len(normals) == len(points)`, `max(indices) < nodeCount`. Same for anything cached across preview
rebuilds: check `.isValid` first, because reading a rolled-back entity crashes rather than raises.
`commands/JointInspector/entry.py`

### Table rows must be created from `TableCommandInput.commandInputs`, and need unique ids
`TableCommandInput.clear()` only detaches rows; inputs built from the *dialog's* `CommandInputs`
stay alive there forever, so rebuilding the table reuses ids like `joint_row_0`. Fusion doesn't
reject the duplicate -- `itemById()` then returns the stale input while events arrive from the new
one. **Fix:** create rows from `tableInput.commandInputs` and stamp a generation counter into every
id (`joint_row_<gen>_<i>`), ignoring events whose generation is stale.
`commands/JointInspector/entry.py`

### Grouping occurrences by `Component` is O(n^2) unless you bucket by name first
`Component` has no usable hash and a colliding `entityToken`, so identity needs a linear `==` scan --
which on a 194-occurrence assembly is tens of thousands of COM calls *per preview rebuild*.
**Fix:** bucket by `comp.name` (a plain string) first and run the `==` scan only inside the bucket;
walk `root.allOccurrences` flat instead of recursing `childOccurrences`.
`commands/JointInspector/entry.py`

### Writing to the design from `inputChanged` suspends a command's whole compute pipeline
**Root cause of "Joint Inspector ghosts correctly but never shows the orange/green highlight."**
Ghosting applied `Component.opacity`/`Occurrence.isLightBulbOn` from `inputChanged`. The writes
themselves succeed (101 components really did dim), but afterwards Fusion **stops firing
`validateInputs` and `executePreview` for the rest of that dialog's life** while `inputChanged`
keeps working -- so the dialog looks alive and responsive while the OK button greys itself out,
`target_entity` silently loses its selection (`activeCommand` reported `selectionCount: 0` with the
joint table still populated and no `inputChanged` fired for it), and every CustomGraphic silently
never draws. **Nothing is logged, because the draw is never reached** -- this is not an exception
being swallowed. Confirmed by A/B: with `ghost_others` unchecked *before* picking, the identical
code path draws the highlight perfectly and OK is enabled. It is also why unchecking the box
mid-session didn't recover -- `_clear_ghosting()` is itself another `inputChanged` design write.
**Fix:** `inputChanged` may only *record intent* (an index, a flag); `executePreview` is the one
handler that may modify the design, and it re-applies both the ghosting and the graphics on every
rebuild. Two corollaries: (1) a preview's design writes can be rolled back before the next rebuild,
so the "already applied, skip" guards must re-assert the value when it has drifted and record the
original only once, or the ghost silently stops re-applying; (2) don't gate `areInputsValid` on
anything optional in a command whose `executePreview` owns on-screen state -- an invalid command
gets no `executePreview`, stranding whatever was last drawn with no handler left to clean it up.
**Diagnosing this class of bug:** empty log + `customGraphicsGroups.count == 0` +
`_highlight_group is None` means the draw never ran -- look at what stopped the *handler* firing,
not at the renderer. All three are readable from a `readOnly: true` MCP script while the dialog is
open, which is safe (unlike walking a live command's `commandInputs`).
`commands/JointInspector/entry.py` (`command_preview`, `_update_ghosting`, `command_validate_input`)

### There is no per-occurrence opacity at all -- `Occurrence.isLightBulbOn` is the only genuinely per-instance display control
Chasing "Joint Inspector ghosts the entire model": `Component.opacity` is the **only** settable
opacity in the API. `Occurrence.visibleOpacity` is read-only and its own doc says so outright ("To set
the opacity use the opacity property of the Component object"), and `Occurrence.appearance` -- the one
thing that *could* dim a single instance -- is unusable near a live dialog (entry below).
`Occurrence.isIsolated` is no help either: only one occurrence can be isolated at a time. That leaves
`Occurrence.isLightBulbOn`, confirmed live to be genuinely independent per instance (hid
`Thunder Hex 0.375 v7:1` of 4; `:2`/`:3`/`:4` stayed visible, `Component.opacity` still 1.0, explicit
restore came back clean). **Consequence for any "dim everything except X" feature:** a per-*component*
ghost rule is unusable in a real FRC assembly -- 132 of that design's 194 occurrences belong to
multi-instance components, so "ghost if any occurrence is unrelated" ghosted both sides of the joint
too and washed out the whole model, while "keep if any occurrence is related" left every instance of a
shared part lit. **Fix:** decide per component in three cases, not two -- all occurrences related ->
leave lit; none related -> dim via `Component.opacity` (keeps context); **mixed** -> leave the
component lit and hide only its unrelated occurrences via `isLightBulbOn`. Track hidden ones by
`Occurrence.fullPathName` and restore explicitly.
`commands/JointInspector/entry.py` (`_apply_ghosting`, `_collect_component_keep_status`, `_hide_occurrence`)

### `adsk.fusion.Component` objects can't be dict keys or set members, and `entityToken` is unsafe too
`Component` overrides `==` (two separate `occ.component` accesses for the same underlying component
compare equal) but has no matching `__hash__`, so Python makes it unhashable -- `some_dict[comp] = x`
raises `TypeError: unhashable type: 'Component'` at runtime, confirmed live. The obvious fix, keying
by `comp.entityToken` instead, is **also broken**: confirmed live in a real 194-occurrence assembly
that `Component.entityToken` collides constantly across totally unrelated components (57 collisions,
e.g. "44x v9" and "4inch_Fairline v2" reporting the identical token) -- silently breaking any
"already handled this one" check keyed by it. `Occurrence.entityToken` *is* reliably unique (0
collisions, same assembly), but keying by it doesn't help either when the goal is deduplicating by
*component*. **Fix:** `Occurrence.fullPathName` (a plain string) is a reliable, hashable identity for
per-occurrence tracking -- see the ghosting entries below, which key off it instead of any
Component/Occurrence object or token.
`commands/JointInspector/entry.py` (`_hidden_occurrences`)

### `Component.opacity`/`BRepBody.opacity` are shared per shared definition, not per occurrence -- the API doc's wording for `BRepBody.opacity` is misleading
Setting `Component.opacity` dims every occurrence that references it *and* everything nested inside
those. Confirmed live via the Fusion MCP server that `BRepBody.opacity`, even read/written through an
occurrence-scoped `occ.bRepBodies.item(i)` proxy, behaves the same way: setting it on one occurrence's
proxy also changed the opacity read back from a *different* occurrence's proxy of the same body --
both for two sibling occurrences under the same parent and for two occurrences of the same component
nested under entirely different top-level parents. This directly contradicts the literal
`BRepBody.opacity` API doc text ("different instances of the same body can display using different
opacity levels") -- **do not trust that wording without live-testing it first**. Practical
consequence: an FRC assembly reuses the same bearing/spacer/fastener/pulley `Component` at many
occurrences, so no opacity-based mechanism (`Component` or `BRepBody`) can tell occurrences of the
same shared part apart -- ghosting one unrelated instance either also ghosts every other instance
(including a joint's own occurrence, if it happens to be one of them), or has to exempt the whole
component from ghosting, leaving every instance lit up together (a real reported bug: selecting one
of four `Thunder Hex 0.375` instances kept all four un-ghosted; later, ghosting a joint whose own side
was a 10-instance pulley dimmed that side too). Neither is acceptable when a joint's own part is a
shared/patterned component, which is common in an FRC assembly (gears, pulleys, spacers). **Fix:**
`Occurrence.appearance` was tried next and turned out to be unusable too (next entry). What actually
works is splitting the decision three ways and hiding -- not dimming -- the unrelated instances of a
shared part via `Occurrence.isLightBulbOn`; see the top entry of this file.
`commands/JointInspector/entry.py`

### `Occurrence.appearance` is genuinely independent per occurrence, but is unsafe to write anywhere near this command's live dialog -- even deferred
An appearance *override* set via `occ.appearance = someAppearance` is confirmed live to be genuinely
independent per occurrence (an override on one sibling occurrence of a shared Component does not
affect another occurrence of it, even across different top-level parents) while still cascading down
to every body nested inside that occurrence's subtree -- exactly the per-occurrence granularity
`Component.opacity` can't provide (previous entry). That part works -- **but only from a plain script
outside any command, or once Fusion is idle with no command open.** Two attempts to use it for
ghosting while Joint Inspector's dialog is open were each confirmed live to break something different:
1. Calling it *directly* from `command_input_changed`/`command_destroy` throws `RuntimeError: 3 :
   Cannot modify the design from a read-only context` -- silently leaving the ghost appearance stuck
   on every previously-ghosted occurrence forever (the tracking dict resets on the next
   `command_created`, orphaning them).
2. Deferring it to a `CustomEvent` handler (mirroring `_EDIT_JOINT_EVENT_ID`'s already-proven pattern
   for a *different* "can't do X from inside this event" restriction -- there, `ui.
   terminateActiveCommand()` raising "can not terminate command during a command event") escapes error
   #1, but introduces a worse problem: the write still happens while Joint Inspector's dialog is open,
   and doing so destabilizes the still-live `target_entity` `SelectionCommandInput` -- confirmed live
   (reported by the user, reproduced from their screenshots) that the selection browser shows the pick
   succeeding for a moment ("1 joint(s) found") and then reverts to "Select a body" a second later, as
   if the selection were silently cleared.
**Conclusion:** don't write `Occurrence.appearance` from anywhere reachable while this command's
dialog is open, deferred or not -- use `Component.opacity` plus per-occurrence `isLightBulbOn` for
ghosting instead (top entry of this file). Before trusting *any* property write inside an interactive
command handler, verify it live in that *exact* context if at all possible -- a script run outside a
command, or a direct call to the same function bypassing the dialog entirely, proves nothing about
what's allowed while a command's dialog is actually open, and this bug shipped twice in a row because
of exactly that gap in testing.
`commands/JointInspector/entry.py`

### `importlib.reload()` on a live add-in module doesn't remove functions/globals the new source deleted
Confirmed live via the Fusion MCP server: after editing `entry.py` to delete a function (`_get_ghost_
appearance`) and reload the already-imported module with `importlib.reload(mod)`, `hasattr(mod, '_get_
ghost_appearance')` still returned `True` -- the stale function object from the previous version was
still bound in the module's namespace, since `reload()` only re-executes the module's top-level code
and overwrites/adds names the new source defines, it doesn't clear names that are simply absent from
it now. **Fix:** don't trust `importlib.reload()` plus `hasattr`/behavior checks as proof that old code
is gone -- a full add-in **Stop -> Run** does a fresh import and is the only way to get a truly clean
module state matching the current file on disk.
`commands/JointInspector/entry.py`

### Driving Fusion's UI via script (opening a real command with `cmdDef.execute()`) can crash the app -- don't do it for live verification
Tried, while debugging the entry above, to open a real command dialog via `ui.commandDefinitions.
itemById(CMD_ID).execute()` from an MCP script (to get a genuine `command_input_changed` context to
test property writes in) and then kept issuing further script calls into Fusion while that dialog sat
open. This left the Fusion MCP server unresponsive and Fusion itself crashed shortly after, confirmed
by the user's own Fusion crash-reporter dialog. **Fix:** never call `.execute()` on a command
definition from a script for verification purposes, and never issue additional script calls while any
command dialog might be open as a result of a prior script -- there is no safe way found yet to
reproduce a real interactive-command context from outside Fusion's own UI thread. When a fix depends
on behavior that only manifests inside a live command's event handlers, ship the change based on
sound reasoning from already-proven patterns in the codebase, then ask the user to test it themselves
through the normal UI rather than trying to script-drive the dialog.
`commands/JointInspector/entry.py`

### Live MCP script writes to `.opacity`/`.appearance` aren't reliably reverted by the Fusion MCP server's `undo`
Confirmed live: setting `BRepBody.opacity` via a script, then calling the Fusion MCP server's `undo`
feature (even twice in a row), left the value unchanged -- unlike `Component.opacity`, which a
previous test confirmed IS undo-stack tracked (one undo reverted it). **Fix:** when a live-testing
script mutates opacity/appearance for verification, explicitly write the property back to its
original value in a follow-up script rather than trusting `undo` to clean up after it, and read the
value back afterward to confirm the design is actually clean before moving on.
`commands/JointInspector/entry.py`

### `AsBuiltJoint` has no `geometryOrOriginOne`/`Two` and its shared `geometry` can be `None`
`adsk.fusion.AsBuiltJoint` is a distinct class from `adsk.fusion.Joint` (check with
`joint.objectType == adsk.fusion.AsBuiltJoint.classType()`), found in a separate
`Component.allAsBuiltJoints` collection (not `allJoints`) -- has to be unioned with `allJoints` to
find every joint touching a body. It shares `occurrenceOne`/`occurrenceTwo` (same `_joint_occurrence`
ground-handling applies), but instead of two per-side `geometryOrOriginOne`/`Two` it has one shared
`geometry` (the joint's computed coordinate system, since an as-built joint is captured from parts
already in position rather than assembled by picking two geometries) -- and confirmed live that
`.geometry` can be `None` even on a real as-built joint between two solid bodies, so guard it. **Fix:**
for as-built joints, highlight by washing every body in each side's occurrence (there's no per-side
geometry entity to trace back to one specific body) and only draw the exact face/edge/marker when
`.geometry` isn't `None`.
`commands/JointInspector/entry.py` (`_draw_asbuilt_highlight`, `_occurrence_bodies`)

### There is no API way to open Fusion's native "Edit Joint" dialog pre-loaded for an existing joint
Selecting a `Joint` (`ui.activeSelections.add(joint)`) -- with or without first rolling the timeline
to it via `joint.timelineObject.rollTo(False)` -- and then executing `EditJointAssembleCmd` (the
built-in "Edit Joint " command definition) always opens the dialog blank, with both Component 1/2
"Snap" pickers empty, exactly as if creating a brand new joint. Confirmed live repeatedly, with and
without the timeline roll, and neither changed the result. Fusion's real double-click/right-click
"Edit Joint" in the browser isn't exposed as an equivalent scriptable call -- Autodesk's own docs and
forums only describe editing an existing joint's *values* directly through its API properties/methods
(e.g. `joint.setAsRigidJointMotion()`), never popping the creation dialog pre-bound to it. **Fix:**
don't try to auto-open it. The best an add-in can do is select and reveal the joint (roll the
timeline to it, select it) and leave the actual dialog-opening double-click to the user.
`commands/JointInspector/entry.py` (`_reveal_joint_for_edit`)

### Don't script `timelineObject.rollTo()` immediately followed by executing a command definition
Rolling the timeline then, in the same `fusion_mcp_execute` script, immediately capturing a
`commandCreated` handler and enumerating the new command's `commandInputs` (`inputs.item(idx)`,
`ci.selection(0).entity`, etc.) crashed the whole Fusion application once (native crash reporter, not
a Python exception). Doing the same rollTo + select + execute sequence *without* that inputs
enumeration afterward, or checking state via the `activeCommand` read query instead, did not
reproduce it -- so the risky part looks like introspecting a freshly-created command's inputs from a
script, not the rollTo/execute themselves. **Fix:** to inspect a live command's dialog from a script,
use the `fusion_mcp_read` `activeCommand` query (safe, confirmed live) rather than walking
`args.command.commandInputs` yourself in the script that created it.
`commands/JointInspector/entry.py` (`_reveal_joint_for_edit`)

### `Command.doExecute()` can't be called from inside that command's own event handler
Calling `args.firingEvent.sender.doExecute(True)` directly inside an `inputChanged` handler (to close
the dialog when a button is clicked) raises `RuntimeError: 3 : can not terminate command during a
command event` -- confirmed live. Same family of restriction as `ui.terminateActiveCommand()`, which
is explicitly documented as unsupported inside command-related events. **Fix:** defer it with a
`CustomEvent`: `app.registerCustomEvent(id)` once at add-in `start()`, fire it with
`app.fireCustomEvent(id)` from inside the input handler instead of calling `doExecute`/
`terminateActiveCommand` directly, and do the actual termination + follow-up work in the custom
event's handler -- per the API docs, a fired custom event is queued and only runs "when the
application is idle", i.e. outside the original command event's call stack.
`commands/JointInspector/entry.py` (`_EDIT_JOINT_EVENT_ID`, `_on_edit_joint_event`)

### `fusion_mcp_execute` scripts can't drive a live interactive command dialog
Opening a command via `ui.commandDefinitions.itemById(id).execute()` from an MCP `script`, then
pumping `adsk.doEvents()` in a loop to interact with its `commandInputs` (select something, click a
row, read a textbox), looks like it should work -- `commandCreated` fires and `args.command.isValid`
is `True` at that instant -- but the command is torn down (`isValid` flips to `False`) within a
couple of `doEvents()` calls, before any further interaction happens. Confirmed this is not specific
to any one command: an untouched, unmodified command (`Team4698_FRCTools_TubifyDialog`) dies the
same way. **Fix:** there isn't one from the script side -- treat this as a hard limitation of the
MCP script harness and fall back to manual interactive testing (Scripts and Add-ins reload, then
click through the command by hand) for anything that needs a dialog to stay open across more than
one round of events. Live-testing *pure logic* (helper functions, geometry math) via a script is
still fine; it's specifically a multi-step *interactive dialog* session that can't be automated
this way.
`commands/JointInspector/entry.py`

### Single-select list in a dialog: `TableCommandInput` + one checkbox `BoolValueCommandInput` per row
This codebase had no precedent for a persistently-visible, clickable list (every other command uses
`DropDownCommandInput`/`TextListDropDownStyle`). Built one for Joint Inspector's joint list instead
of a dropdown: `addTableCommandInput(id, name, 1, '1')`, then one
`addBoolValueInput(f'row_{i}', label, True, '', i == 0)` per row placed via
`table.addCommandInput(rowInput, i, 0)`. Checkboxes are independent by default -- nothing stops more
than one being checked -- so `inputChanged` for a row that just got checked must manually set every
other row's `.value = False` to fake single-select/radio behaviour. Guard that unchecking loop with a
module-level re-entrancy flag in case Fusion re-fires `inputChanged` synchronously for each
programmatic `.value` write it causes.
`commands/JointInspector/entry.py` (`_set_selected_row`)

### Draw CustomGraphics from `executePreview`, never from `inputChanged`
**This is the root cause of JointInspector's "only the first joint ever shows" bug** -- three earlier
diagnoses below (missing `Viewport.refresh()`, solid-body occlusion, selection-highlight colour clash)
were all real defects but none of them were it. Fusion destroys every `CustomGraphicsGroup` on the
design each time it rebuilds a command's preview. Proven live by logging state from `validateInputs`:
right after a draw the group was `isValid=True, count=7, cgGroups=1`, and on the very next
`validateInputs` it was `isValid=False, cgGroups=0` -- with no `_clear_highlight()` of ours in between.
Graphics drawn from `inputChanged` therefore flash up and are wiped on the next rebuild (the user's
report of "a very fast flicker of the correct faces, then it goes away" was the whole diagnosis).
**Fix:** have `inputChanged` record *what* should be shown (an index) and add an `executePreview`
handler that does the drawing -- Fusion re-invokes it after every rebuild, so the highlight is
re-created as fast as it is destroyed. Set `args.isValidResult = False` since nothing is being built.
A read-only command still needs `executePreview`; "creates no geometry" is not a reason to skip it.
`commands/JointInspector/entry.py` (`command_preview`, `_selected_idx`)

### Diagnose "it flickers" as a lifetime problem, not a drawing problem
Chasing JointInspector's invisible highlight, several rounds went into *how* it was drawn (colour,
opacity, depth, occlusion, camera) because a script that called the draw helpers directly always
produced correct output. The giveaway was the user saying the right thing appeared for a split second
first -- that rules out every drawing theory at once and means something is deleting the graphics
afterwards. **Fix:** when output is briefly correct then disappears, stop tuning the renderer and
instrument *lifetime* instead -- log object `isValid`/collection counts from a handler that fires
repeatedly (`validateInputs` is ideal) and dump `traceback.extract_stack()` in the teardown path to
prove whether your own code or Fusion is doing the deleting.
`commands/JointInspector/entry.py`

### Fusion's own selection highlight swamps translucent CustomGraphics -- never highlight in blue
Another real defect found while chasing the same symptom, but not its root cause either (see the
executePreview entry above). A `SelectionCommandInput` keeps the picked body selected for as long as
the dialog is open, and Fusion paints that body with its blue selection highlight *over* custom
graphics. A green "this side" wash at 0.35 opacity vanished under it and a blue "other side" wash was
indistinguishable from it. This only reproduces with a live selection -- driving the draw helpers from
a script looked perfect, which is what made it so slippery. **Fix:** reproduce the real condition in a
test script with `ui.activeSelections.add(body)` before screenshotting (safe when no command dialog is
open -- see the `activeSelections` entry below for why it is *not* safe while one is), pick colours
that cannot collide with selection blue (orange reads unambiguously), and push body-wash opacity to
~0.65.
`commands/JointInspector/entry.py` (`_OTHER_SIDE_COLOR`, `_BODY_OPACITY`)

### Don't swallow draw errors in a command's redraw path
`_draw_joint_highlight` failures were routed to `handle_error(show_message_box=False)` with no other
trace, which made a genuinely broken highlight indistinguishable from a correctly-drawn-but-invisible
one -- and sent several rounds of debugging after rendering theories instead. **Fix:** keep the modal
off (it would fire on every preview rebuild) but always route through `futil.handle_error`, which
writes the traceback to the Text Command window and the Fusion log. Note the draw now happens in
`executePreview`, so the error can't be written into a command input from there -- the log is the
channel. When a highlight misbehaves, read the Text Command window first.
`commands/JointInspector/entry.py` (`command_preview`)

### CustomGraphics are depth-tested against solids -- there is no "draw on top"
A real defect found while chasing that symptom, though not its root cause (see the executePreview
entry above). A joint highlight can be drawn at perfectly correct world coordinates and still be
completely invisible, because it is buried inside the solid bodies: geometry attached to a face or
edge pointing away from the camera renders hidden, while a camera-facing face looks fine. Proven by
re-rendering the hidden edge from the opposite camera, where it appeared in full. The whole
`CustomGraphicsEntity` API is
`deleteMe`/`get|setOpacity`/`isVisible`/`isSelectable`/`depthPriority`/`viewScale`/`viewPlacement` --
`depthPriority` only orders custom graphics against **each other**, not against model geometry, so it
cannot rescue an occluded highlight. **Fix:** don't rely on exact geometry being visible -- give each
side a translucent whole-body wash (`body.meshManager.displayMeshes.bestMesh` -> `addMesh`) that is
too big to hide, and size point markers with `CustomGraphicsViewScale.create(pixels, anchor)` so they
stay a constant on-screen size instead of shrinking to a speck (a fixed 0.6cm crosshair was ~8px on an
assembly).
`commands/JointInspector/entry.py` (`_highlight_body`, `_add_marker`, `_highlight_side`)

### `Joint.occurrenceOne`/`occurrenceTwo` raise instead of returning None for a grounded side
Reading either property throws `RuntimeError: 2 : InternalValidationError : jointOcc` when that side of
the joint is attached to the root component rather than to an occurrence. Unguarded it aborted the
whole `target_entity` handler, so `_current_matches = _find_joint_matches(...)` never assigned and the
joint dropdown stayed empty for that pick **and every pick after it**. **Fix:** read both through one
helper that catches and returns `None` -- "attached to the root" is exactly the ground case the rest of
the code already means by `None`.
`commands/JointInspector/entry.py` (`_joint_occurrence`)

### CustomGraphics edits need an explicit `Viewport.refresh()` -- and only one per redraw
JointInspector's viewport highlight (see the entry below) worked the first time a joint was picked but
never updated when switching to a different joint in the dropdown -- no error, the graphics were
provably being rebuilt correctly (confirmed live: `design.rootComponent.customGraphicsGroups.count`
and each group's `.count` matched expectations after every switch), they just weren't being repainted.
The first draw happened to get painted for free because picking the body itself causes Fusion to
repaint the view (selection highlight changes); a pure dropdown change doesn't touch selection, so
nothing told the viewport to repaint the new custom graphics. **Fix:** call
`app.activeViewport.refresh()` once after every redraw. Two traps found doing this: (1) calling
`refresh()` from inside `_clear_highlight()` *and* again at the end of the draw that immediately
follows it triggered an exception on the delete call often enough to matter, which a bare
`except: pass` then swallowed -- the deleted group's Python reference was already nulled out before the
exception, so the group silently leaked (confirmed live: `customGraphicsGroups.count` stayed at 1
after a `_clear_highlight()` call that should have brought it to 0). Refresh **once**, only after the
new group is fully built, not once per intermediate step. (2) Null out the module's group reference
*before* calling `deleteMe()` (not after, and not only on success) so a delete that raises can't leave
a stale reference in the way of the next redraw -- log the exception text instead of silently passing.
`commands/JointInspector/entry.py` (`_refresh_viewport`, `_clear_highlight`)

### `CustomGraphics` is the right way to show "what a joint connects to" -- not `ui.activeSelections` or text
JointInspector originally described a joint's attachment geometry (face/edge/point on each side) as an
HTML text block, because an earlier attempt to highlight it via `ui.activeSelections` was abandoned (see
the entry below). `CustomGraphicsGroup` on `design.rootComponent` sidesteps that whole problem -- it's a
separate display layer that never touches `ui.activeSelections` or the undo stack, so it's safe to draw
from inside `command_input_changed` even while `target_entity`'s `SelectionCommandInput` is still on
screen. Recipe per entity type: `BRepFace` -> `face.meshManager.displayMeshes.bestMesh` gives an
already-computed `TriangleMesh` (`nodeCoordinatesAsDouble`/`nodeIndices`/`normalVectorsAsDouble`) to feed
straight into `group.addMesh(...)`, no new tessellation needed; `BRepEdge` -> `group.addCurve(edge.geometry)`;
a bare point (`BRepVertex`/`ConstructionPoint`/`SketchPoint.worldGeometry`) -> a small 3D crosshair built
from `group.addLines(...)`, which (unlike a screen-facing point-image marker) reads correctly from any
camera angle. Gotchas confirmed live via the Fusion MCP script executor: (1) `CustomGraphicsGroups.add()`
raises `RuntimeError: 3 : Cannot modify the design from a read-only context` if the calling script/handler
context is read-only -- a real command handler is never read-only, so this only bites ad hoc test scripts,
not the shipped feature; (2) `CustomGraphicsMesh.setOpacity(value, isOverride)` takes **two** required
positional args, not one. Always `group.deleteMe()` the whole group (not each entity) to tear the highlight
down in one call -- do it on every joint-selection change and in `command_destroy`, mirroring how the
`_current_matches` list itself is reset.
`commands/JointInspector/entry.py` (`_draw_joint_highlight`, `_highlight_face`, `_highlight_edge`, `_add_marker`)

### `ui.activeSelections.clear()`/`.add()` fights a live `SelectionCommandInput`
JointInspector called `ui.activeSelections.clear()` (to reset a "highlight the connected geometry"
feature) from inside its own `target_entity` input's `inputChanged` handler, at the very top before
even reading the new selection. `ui.activeSelections` turned out to be the same underlying store a
focused `SelectionCommandInput` is reading from while it gathers a pick — clearing it there wiped
out the very click that triggered the event, so nothing could ever be selected (confirmed live: an
otherwise-identical command with no `activeSelections` calls, e.g. Tubify, selected the same body
fine). **Fix:** don't mutate `ui.activeSelections` at all while a command's own `SelectionCommandInput`
is still active/gathering picks — there's no known-safe sequencing for it, so the viewport-highlight
feature was dropped rather than chased further.
`commands/JointInspector/entry.py`

### An overlooked one-line side effect can look like an intractable Fusion/environment bug
Debugging JointInspector's "clicking never selects anything," a real-but-irrelevant Fusion quirk
(`ui.activeCommand` reports the generic `SelectCommand` while any `SelectionCommandInput` is actively
armed, not the actual running custom command) led several rounds of live MCP diagnosis toward "this
must be environment/session-wide," including a full Fusion restart, before a plain side-by-side
against a known-working command (Tubify, same filter, same fresh document) isolated it back down to
one line of JointInspector's own code (see the `activeSelections` entry above). **Fix:** when a
custom command misbehaves, A/B it against another already-working command on the exact same input
before trusting an environment-level theory — it's a five-minute check that rules out a whole class
of wrong turns.
`commands/JointInspector/entry.py`

### SUPERSEDED (they DID persist on 2026-09-27, see top) -- Fusion MCP `fusion_mcp_execute` script mutations don't persist across separate calls
Building a test assembly in one `fusion_mcp_execute` script call, then reading it back in a
following call, consistently showed 0 occurrences/joints even though the first call's own prints
showed the objects existed and worked. **Fix:** each script execution appears to run in its own
disposable context — do setup *and* assertions inside a single script call when verifying Fusion
API behavior via MCP; don't rely on state created by one call being visible to the next.
`commands/JointInspector/entry.py`

### Joint API: `allJoints`, ground sides, and JointOrigin vs. JointGeometry
`design.rootComponent.allJoints` (not `.joints`, which only returns joints owned directly by that
component) flattens every joint in the whole tree as proxies — the one call needed to enumerate all
joints from the root. `Joint.occurrenceOne`/`occurrenceTwo` can legitimately be `None` (the joint is
grounded to the root component, not another occurrence) — guard for it. `Joint.geometryOrOriginOne`/
`Two` can be either a plain `JointGeometry` or a `JointOrigin` wrapping one — always unwrap via
`JointOrigin.geometry` before touching `.entityOne`/`.entityTwo`/`.origin`. To identify which
occurrence a joint side refers to, compare `.fullPathName` strings rather than `.entityToken`
(Autodesk's own docs warn against treating token equality as an identity check) — verified live
against a real two-component rigid joint plus a duplicate occurrence instance of one of the
components (to confirm same-component-different-instance doesn't false-positive-match).
`commands/JointInspector/entry.py`

### `executePreview` calls the same creation code as `execute`, with no validity gate
PartsGen's `command_preview` handled Shaft/Tube/Pulley/Sprocket by just calling
`command_execute(args)` and then hardcoding `args.isValidResult = True` — regardless of whether
creation actually succeeded. `executePreview` fires continuously as the user types/drags, including
on transient states `command_validate_input` would reject (e.g. a tooth-count field mid-edit), and
the underlying `_create_*` functions already show a blocking `ui.messageBox` on failure via
`futil.handle_error(show_message_box=True)` — so a bad transient value produced a message box on
every preview tick while still reporting success. **Fix:** factor the dispatch into a helper that
returns success/failure and takes a `show_message_box` flag; `command_preview` passes `False` (log
only) and sets `isValidResult` to the real result, `command_execute` keeps `True`. Also add cheap
guard clauses at the top of each `_create_*` function (tooth count, OD/ID, wall thickness) that
silently `return` rather than raise, since preview can call them with values the dialog itself would
never allow through the OK button.
`commands/PartsGen/entry.py` (`_run_part_creation`, `command_preview`)

### A fixed-size feature must be checked against the part's own computed size, not just a tooth-count floor
PartsGen's timing-pulley and sprocket hex bore is always cut at a fixed 0.5in across-flats,
regardless of tooth count. `command_validate_input` only floors the tooth count (pulley ≥8, sprocket
≥9) to keep the *tooth profile itself* from degenerating — it says nothing about whether the
resulting tooth-OD circle is actually bigger than the hex bore. A low but "valid" tooth count (e.g.
an 8-tooth GT2 pulley) has a tooth diameter smaller than the hex bore's circumradius, so the cut
would self-intersect the outer profile. **Fix:** compare the hex bore's circumradius against the
part's own computed outer/tip diameter right before cutting, and skip the cut with a clear message
instead of attempting invalid geometry.
`commands/PartsGen/pulley_gen.py` (`_add_hex_bore`), `commands/PartsGen/sprocket_gen.py`
(`_add_hex_bore_sprocket`)

### Zero-length-vector guards belong in the shared helper, not re-derived at every call site
`geom_utils.twoPointUnitVector`/`lineNormal` divided by the vector's magnitude with no zero check.
PartsGen's belt/chain pitch-loop construction (`_buildPitchLoop`) is reachable from the *initial
creation* path with no distinct-circles check, even though the *rebuild* path (triggered when a CC
distance is edited) already guards the equivalent condition (`cc < abs(r1 - r2)`) — an easy
inconsistency to introduce when a feature grows a "rebuild on edit" path after the fact. **Fix:**
raise a clear `ValueError` in the shared helper itself (so any future caller is protected for free),
and additionally add the same explicit `cc`-distance check used on rebuild right before the initial
build call, so the user gets a clean `popup_error` instead of an unhandled exception.
`lib/fusionAddInUtils/geom_utils.py` (`twoPointUnitVector`, `lineNormal`),
`commands/PartsGen/belt_gen.py`/`chain_gen.py` (`_create_belt`/`_create_chain`)

### A bounding-box center is not a reliable stand-in for "inside the body"
FaceFillet's convex/concave edge test (`_edge_is_convex`) decided which side of an edge's
face-normal bisector was "inside the body" by comparing against the body's *bounding-box*
center. That only works for roughly box-shaped, symmetric solids — confirmed wrong live on
a "staple" shape (a wide short base with two long thin prongs, gap between them): the
bbox center sits out in the open gap between the prongs, and the two corners where the
base meets each prong were misclassified as concave when they're actually convex
(independently confirmed via the polygon's own winding direction). **Fix:** use the body's
real mass centroid (`body.physicalProperties.centerOfMass`) instead, computed once per
call and passed down rather than recomputed per edge (it was previously recomputed from
scratch inside the per-edge function). Note this bug is easy to *miss* with test geometry:
a simple symmetric L-bracket did **not** reproduce it — for a shape symmetric about a
diagonal, the bbox center and mass centroid end up on the same side of every corner's
test plane regardless of the approximation error, so proving the fix required an
intentionally lopsided body and comparing against the pre-fix heuristic directly.
`commands/FaceFillet/entry.py` (`_edge_is_convex`, `_body_centroid`), regression test at
`commands/FaceFillet/dev_scripts/regression_test.py` (`_test_asymmetric_convexity`)

### A rolling-ball tangent-chain fillet is far more forgiving than "radius <= face width"
Tried to force FaceFillet's all-at-once fillet attempt to fail on just *some* edges (to
test the per-edge fallback) by making one edge's adjacent face much narrower than the
requested radius (a 0.05in-wide tab with a 1.0in radius, filleted as part of one
`addConstantRadiusEdgeSet` call with `isRollingBallCorner=True`/`isTangentChain=True`
covering all edges at once) — it still succeeded every time. A single multi-edge rolling-
ball fillet call is evidently able to blend away geometry far more aggressively than a
naive "radius must fit within the adjacent face" model predicts. **Fix, if you need a
guaranteed partial failure for testing:** don't try to construct a geometrically-tight
face; instead just request a radius larger than a plain symmetric box's own half-width
(e.g. a 2x2x2in box with a 3in radius) — confirmed live and deterministic across repeated
runs that the all-at-once attempt fails and the per-edge fallback then succeeds for 2 of
the 4 corners and fails the other 2, which is enough to exercise the fallback path without
needing exotic geometry.
`commands/FaceFillet/entry.py` (`_apply_fillet`), regression test at
`commands/FaceFillet/dev_scripts/regression_test.py` (`_test_fillet_partial_fallback`)

### A copy-pasted range check silently stops validating the second variable
`command_validate_input`'s cog-teeth range check in CCDistance's create/edit dialogs tested
`cog1Teeth.value < 100` twice instead of checking `cog2Teeth.value`'s upper bound — invisible in
normal use because the integer spinner UI itself hard-clamps to 6-100, so it only bites if that
range ever changes or the value is set another way. **Fix:** when a validation condition has the
same shape repeated for two inputs, grep for the second variable name in your own check afterward;
don't trust that "it looks right" once is enough. Caught by directly calling
`command_validate_input`/`edit_command_validate_input` with duck-typed stub inputs (`.value`,
`.itemById()`, `.areInputsValid`) — no real Fusion UI needed to unit-test a validate-handler.
`commands/CCDistance/create_cmd.py`, `commands/CCDistance/edit_cmd.py`

### Regression-test an inverse formula against the equation it solves, not a re-typed copy of itself
CCDistance derives belt/chain center distance by solving a physical equation (belt pitch-length,
chain link-count) for the center distance via a closed-form quadratic. Re-deriving the same
closed-form by hand in a test is easy to get subtly wrong, and re-typing the identical formula
just checks the code against itself. **Fix:** plug the function's returned value back into the
*original* defining equation (e.g. `2*C + pi*(D1+D2)/2 + (D1-D2)**2/(4*C) - beltPitchLengthIN`) and
assert the residual is ~0 — this catches a broken derivation (wrong sign, dropped term, wrong
constant) that a tautological re-implementation would miss.
`commands/CCDistance/dev_scripts/regression_test.py`

### Fill mode's straight-edge row count must subtract the start offset in *both* places it's computed, or it bites a crescent notch off the part
`_build_edge_row_line_fill`'s Fill count was computed from the raw edge length (`length_in / spacing_in`)
instead of the *usable* length after the fixed 0.5" start offset — unlike its sibling
`_build_edge_row_arc`, which already subtracts `HOLE_OFFSET_CM` first. Confirmed live via the Fusion
MCP tools: a 6" edge, 0.5" offset, 0.4" spacing computed `count=15`, and the 15th instance's center
landed at 6.1" — past the edge's far end. Because Fill mode cuts via a feature-level
`RectangularPatternFeature` (translated boolean cuts, not profile-based), that out-of-bounds instance
doesn't just get silently dropped — it bites a real crescent `Arc3D` notch out of the part's boundary
edge. **Fix:** compute `usable_length_in = (length_in * IN_TO_CM - start_offset_cm) / IN_TO_CM` and
derive `count` from that. Only fixing the *initial* count wasn't enough, though — the same function
immediately overwrites `pattern.quantityOne.expression` with a **second**, independently-computed
live formula (`_length_param_name`-driven, for resize support) that had the identical bug baked into
its string template. Both computations needed the same offset subtraction; verified by reading
`pattern.quantityOne.expression`/`.value` back after the fix (`max(1; floor(( d415 - 0.5 in ) / 0.4
in))`) and confirming zero `Arc3D` edges anywhere on a freshly re-cut test body.
`commands/AutoHole/entry.py` (`_build_edge_row_line_fill`)

### `PathPatternFeatureInput.startPoint` breaks the pattern outright when the seed is already positioned correctly — don't set it
Patterning a seed hole cut around a closed offset loop (`_process_loop_fill`) failed on *every*
instance with `PATTERN_FEATURES_NO_PASTE_INT_EDGES — No pattern instances could be intersected with
the original body`, even on a clean test body with no other geometry nearby — confirmed live via the
Fusion MCP tools by reproducing the exact same call against a fresh plate. Bisected it down to one
line: setting `patInput.startPoint` (a 0–1 fraction along the path, meant to phase-match where the
pattern begins) to the seed's own position as a fraction of the total path length. The seed hole was
already physically placed at that exact location before the cut, which is all Fusion needs to align
the pattern to it — also setting `startPoint` creates a conflicting second definition of "where the
pattern starts" that breaks every instance's compute, confirmed by removing just that one line and
rerunning the identical reproduction successfully (all 62 holes, clean wrap around the seam with no
doubling or gap). **Fix:** leave `startPoint` at its default; position the seed feature itself where
you want the pattern to start and nothing else is needed.
`commands/AutoHole/entry.py` (`_process_loop_fill`)

### `PathPatternFeature` can pattern a cut around an arbitrary closed loop, but there's no live "total perimeter" parameter to drive its count
Extending the seed-cut-plus-feature-pattern fix (below) from a straight edge to the outer-edge loop
trace (`_process_loop_fill`) mostly works the same way — `Path.create()` accepts the offset loop's
own `ObjectCollection` of connected lines/arcs directly (multiple curves in one collection skip the
chaining-rule argument entirely, per its docstring), and `comp.features.pathPatternFeatures` patterns
the seed cut around it with `PatternDistanceType.SpacingPatternDistanceType` (see the `startPoint`
entry above for a sharp edge in the same API). Where it *can't* match the straight-edge case: there's
no sketch dimension type for an arbitrary multi-segment path's combined length (unlike one line's
length or one circle's radius), so the pattern's `quantity` has to stay a literal computed once in
Python — resizing the part still needs a re-run of AutoHole, only the immediate cut-vs-sketch
mismatch is fixed. Same suppression trade-off as the straight-edge case applies too.
`commands/AutoHole/entry.py` (`_process_loop_fill`)

### A frozen multi-profile cut extrude can't grow even if its sketch pattern does — needs a feature-level pattern instead
Fill mode's straight-edge row built N sketch circles via a sketch-level `RectangularPatternConstraint`
and cut them all in one multi-profile `ExtrudeFeature`. Upgrading that constraint's `quantityOne` to a
live expression (see the length-parameter trick below) made new circles appear in the sketch on
resize, but the cut never grew to match — an `ExtrudeFeature`'s profile selection is a fixed list of
`Profile` objects captured at creation; Fusion has no "auto-include any future profile" mode, so the
new circles just sat there uncut. **Fix:** cut only the seed hole as its own single-profile extrude,
then replicate *that cut feature* with a feature-level `RectangularPatternFeature`
(`comp.features.rectangularPatternFeatures`) whose `quantityOne` is a live expression — a feature
pattern reruns the underlying cut the given number of times on every recompute, which a sketch
pattern + frozen cut can't do. Trade-off: `PatternElement.isSuppressed`/`suppressedElementsIds`
reliably fails for this feature type (see the entry below), so per-hole "Suppress Holes" can't apply
to a Fill row — hide/disable that input for this specific combination instead of shipping a control
that silently does nothing.
`commands/AutoHole/entry.py` (`_build_edge_row_line_fill`)

### Fill mode's hole count must be re-derived from a live parameter, not baked in as a literal, or it won't track a resized edge
A pattern's count computed once from the edge's length in Python and passed in as a plain int
(`futil.Value(count)`) never updates on a later resize — positions/direction can stay live
(dimensioned off the projected edge), but the count is frozen. **Fix:** after the initial cut, add a
*reference* (`isDriving=False`) distance dimension across the projected edge's own endpoints
(`_length_param_name`, mirrors `_radius_param_name`) to expose its live length as a named parameter,
then rewrite the pattern's `quantityOne.expression` to a formula referencing it
(`max(1; floor(<param> / <spacing> in))`). This alone is necessary but not sufficient for a cut
feature — see the entry above about the frozen-profile-list gotcha it ran into next.
`commands/AutoHole/entry.py` (`_length_param_name`, `_process_circular_edge`, `_build_edge_row_line_fill`)

### A pattern's reference/helper construction line only needs its direction constrained, not its length dimensioned
`_build_edge_row_line` built two invisible construction lines (`dir_line` for the pattern direction,
`ref_line` for the longitudinal-offset dimension to measure from) and pinned each one's length with
its own driving dimension, purely so nothing was left "unconstrained". Those two arbitrary values
(e.g. `1.287`, `6.969`) showed up as real-looking dimensions in the sketch right next to the seed
hole's actual diameter/offset dimensions, making the hole look over-dimensioned to anyone reading
it. Neither dimension was load-bearing: `setDirectionOne` only reads the line's direction, and
`addOffsetDimension` measures perpendicular distance to a line's infinite direction, not its segment
length — both already fully fixed by a parallel/perpendicular constraint plus a coincident start
point. **Fix:** constrain a reference line's direction and start point, and leave its length
undimensioned — don't add a dimension just to make a sketch look "fully constrained" when nothing
downstream actually depends on that length.
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### Reusing a SketchPoint object as a new curve's endpoint doesn't survive the source being re-projected
Passing an existing `SketchPoint` into `addByTwoPoints` makes the new line start there with no
separate coincident constraint — confirmed via `new_line.startSketchPoint is base_line.startSketchPoint`
→ `True` right after creation. That equality is deceptive: it does **not** survive a later recompute
that regenerates the projected edge it came from. Resizing a part so an edge's start vertex moves
showed the projected edge (`sketch.project()`'s result) correctly tracking the new position, while a
helper line that had merely *reused* its old corner point stayed orphaned at the stale location —
silently corrupting every dimension measured off that helper line (and anything patterned from it).
**Fix:** never rely on point-object reuse for anything that must survive a recompute. Create a fresh
point instead, and add an explicit `sketch.geometricConstraints.addCoincident(newPoint, realPoint)` —
an actual constraint is re-solved against the corner's live identity every recompute, not a snapshot
of "whichever object happened to be passed in."
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### Sketch-level `RectangularPatternConstraint.isSuppressed` needs the seed fully dimensioned first, and skip the write when nothing's suppressed
Two traps, both confirmed by direct A/B testing on a live pattern:
1. Assigning `pattern.isSuppressed = [...]` while the seed entity still has *any* unresolved
   DOF (i.e. before it's fully dimensioned) makes Fusion's solver settle on a different, still
   technically-valid solution branch — observed as the *entire* pattern silently reversing
   direction. Fix: fully dimension the seed (diameter + position) before ever touching
   `isSuppressed`.
2. Even with the seed fully constrained, assigning `isSuppressed` with **every value False**
   (i.e. nothing actually suppressed) *still* triggers the same reversal — the act of writing the
   property forces a re-solve, not just the values in it. Fix: only assign `isSuppressed` when
   `any(flags)` is true; skip the write entirely otherwise.
Unrelated to the feature-level `PatternElement.isSuppressed` failure below — this sketch-level
constraint's suppression genuinely works (and even removes the suppressed copy's geometry from the
sketch entirely, confirmed via `sketchCircles.count`), it's just order/timing-sensitive.
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### `RectangularPatternConstraintInput.setDirectionOne`'s distance reads the document's display unit, not cm
Nearly every other `ValueInput.createByReal(x)` call in the Fusion API takes `x` as raw internal
centimeters. This one specific parameter doesn't: passing `createByReal(2.54)` meaning "2.54 cm"
produced a live pattern whose `distanceOne.value` read back as `6.4516` cm — i.e. it had actually
interpreted `2.54` as **inches** in this inch-default document, then stored the cm equivalent.
**Fix:** use `ValueInput.createByString(f'{spacing_cm} cm')` for this parameter specifically, never
`createByReal`, to remove the ambiguity regardless of the document's display unit.
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### `PatternElement.isSuppressed` / `suppressedElementsIds` failed every time in testing
Tried to programmatically suppress individual instances of a `RectangularPatternFeature` (both via
`element.isSuppressed = True` and via `feature.suppressedElementsIds = [...]`) to give AutoHole's
straight-edge row native per-hole suppression. Every attempt failed with the same
`RuntimeError: 3 : Didn't roll editing feature back.` — on element 0 *and* element 1, in the same
script right after `.add()` and in a separate later script call, regardless of an unrelated
`quantityTwo` default-value quirk (see below) also present at the time. Never found a combination
that worked from script. **Don't spend more time on this path** — if it's ever worth revisiting,
test interactively from the Fusion UI first (right-click → Suppress) before assuming the API will
cooperate; a real user doing that by hand is unaffected by whatever this is.
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### `RectangularPatternFeatureInput.quantityTwo` silently defaults to a nonzero value
Never calling `setDirectionTwo`/setting `directionTwoEntity` still left `quantityTwo.value` reading
back as `3` (not `1`) and `patternElements.count` as `quantityOne * 3`, even though the resulting
*geometry* only ever reflected `quantityOne` real instances (verified by edge count) — direction two
isn't actually active without a direction entity, this is just a cosmetic/placeholder default.
**Fix, if `patternElements` needs to be enumerated 1:1 with real holes:** explicitly set
`pat_input.quantityTwo = ValueInput.createByReal(1)` before `.add()` rather than trusting the
readback default.
`commands/AutoHole/entry.py`

### Suppressing one hole in a big batch still cost the full batch's work
"Suppress Holes" re-runs the whole row/loop/ring from scratch on every click (Fusion's preview
model rolls back and re-executes the command each time an input changes), so its real cost is per-
click, not one-time. Two anti-patterns made each click pay for the *whole* batch regardless of how
much was already suppressed: (1) every candidate's circle was drawn first and suppressed ones
filtered out *after*, so a suppressed hole still added a curve for every later profile search to
sift through; (2) profile matching called the expensive `profile.areaProperties()` on every profile
in the sketch unconditionally, including the sketch's own large leftover-face profile that can never
match a hole's tiny area. **Fix:** check suppression *before* drawing a hole's circle at all (skip
entirely, don't draw-then-filter), and reject obviously-wrong-sized profiles via the cheap
`profile.boundingBox` before paying for `areaProperties()`. Measured on a 116-hole loop: ~2.2s/click
with nothing suppressed yet, dropping to ~0.3s/click once 100 of 116 were suppressed — before this
fix every click cost the same ~2s+ regardless of suppression count.
`commands/AutoHole/entry.py` (`_match_profiles_to_centers`, `_process_loop_from_edge`,
`_build_edge_row_arc`)

### A "distance-to-center vs radius" inward test only works for a full circle
Deciding which side of a curve has material by comparing a hint point's distance from the curve's
center against its radius is only valid when the circle's inside/outside genuinely spans the whole
local region (a full bore, or the part's own round outer edge). It's wrong for a small arc that's
just one segment of a bigger loop (e.g. a corner fillet) — a hint point far across the face can read
as "outside" that small circle while still being on the *inward* side of the arc's own boundary.
**Fix:** do a local dot-product test at the arc's own midpoint instead (radial direction vs. vector
to the hint point), the same idea `_perp_toward` uses for a line's perpendicular — never compare raw
distances against a size/shape-dependent threshold when a direction (dot-product) test is available.
`commands/AutoHole/entry.py` (`_build_edge_row_arc`)

### `futil.sketchLineNormal`'s `towardPt` hint is a no-op — don't rely on it
It's supposed to flip the returned normal to face `towardPt`, but the flip condition is
`abs(towardUnitVec.angleTo(normal)) > math.pi`, and `Vector2D.angleTo()` only ever returns an
unsigned angle in `[0, pi]` — so the condition can never be true and the hint is silently ignored.
**Fix:** do your own dot-product sign test instead: `perp = Vector2D.create(-dir.y, dir.x)`, then
flip it if `perp.x*(hint.x-from.x) + perp.y*(hint.y-from.y) < 0`.
`lib/fusionAddInUtils/geom_utils.py` (`sketchLineNormal`), worked around in
`commands/AutoHole/entry.py` (`_perp_toward`)

### A non-construction reference curve through a hole's center splits its profile
Placing a hole's center exactly on another real (non-construction) sketch curve — e.g. an offset
curve used only to compute where holes go — makes that curve cut the hole into two crescent
profiles, so area-based profile matching finds zero matches for every hole. **Fix:** set
`curve.isConstruction = True` on any curve that's a computational aid rather than part geometry,
same as the existing pattern-direction `dir_line`.
`commands/AutoHole/entry.py` (`_process_loop_from_edge`)

### An edge on a thin plate can border two planar faces — pick the larger one
A straight/arc edge's `.faces` can include both the flat cap face you want and an incidentally-flat
thin side wall; `next(f for f in edge.faces if isinstance(f.geometry, Plane))` can grab the wrong
one and trace a tiny side-wall loop instead of the part's outer boundary. **Fix:** collect all
planar candidates and take `max(..., key=lambda f: f.area)` — a real part's cap face is normally far
bigger than its edge-band side walls.
`commands/AutoHole/entry.py` (`_process_loop_from_edge`)

### Fusion's expression parser has no `pi` constant
`floor(2 * pi * x / 1 in)` throws `RuntimeError: Expression is invalid` — confirmed by testing
directly against a live parameter's `.expression`. **Fix:** use a numeric literal
(`3.14159265358979`) instead; wrap `.expression` assignments in try/except regardless so a bad
formula degrades to a literal value rather than breaking the feature.
`commands/AutoHole/entry.py` (`_process_circular_edge`)

### RectangularPatternFeatureInput.patternComputeOption default scales terribly with count
Patterning a *cut* feature (not sketch geometry) defaults to `AdjustPatternCompute`, which fully
re-evaluates each instance against the growing body — measured ~30x slower going from 20 to 80
holes in one row, and enough to hang/crash Fusion at ~200 holes across a full perimeter. **Fix:**
set `patInput.patternComputeOption = adsk.fusion.PatternComputeOptions.OptimizedPatternCompute`
before `.add()` — turns superlinear scaling into roughly linear. `IdenticalPatternCompute` is faster
still but failed outright (`PATTERN_FEATURES_NO_PASTE_INT_EDGES`) on these geometrically-identical
translated cuts; `Optimized` is the more tolerant of the two fast options.
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### Python silently keeps only the last def when a function is defined twice
`geom_utils.py` had two `addPoint2D`/`lineNormal` defs (overload-style); Python has no overloading,
so the first def is dead and callers may hit the wrong signature. **Fix:** one def per name; with
no linter in this repo, grep for `def <name>` before adding a "new" helper to a futil module.
`lib/fusionAddInUtils/geom_utils.py`

### Log the caught exception text whenever an except turns into a silent skip
Swallowing an error with `except RuntimeError: return` (no logging) makes an *expected* skip
(e.g. two hole rows colliding) indistinguishable from a real bug eating every result. **Fix:**
always log the exception text at the point of skip, e.g. `except RuntimeError as err: _dbg(f'...: {err}')`.
`commands/AutoHole/entry.py` (`_build_edge_row_line`)

### Write a per-run debug_log.txt instead of relying only on the Text Command window
`futil.log()` only reaches Fusion's Text Command window (needs `config.DEBUG=True`, scrolls away,
not visible outside Fusion). **Fix:** add a local `_dbg()`/`_dbg_reset()` pair that also writes to
`debug_log.txt` next to `entry.py`, truncated at the start of each `_run()`. Log every decision
point so the file can just be read directly.
`commands/AutoHole/entry.py` (`_dbg`, `_dbg_reset`)

### Fusion expression parser separates function args with `;`, not `,`
`max(0, floor(x / 1 in))` fails to parse. **Fix:** use `max(0; floor(x / 1 in))`. Fall back to a
literal value if setting `.expression` throws, so geometry is still correct (just not parametric).
`commands/AutoHole/entry.py`

### Use a lightweight executePreview and let execute rebuild the real result
Full dimensioning + parameter-linking on every preview recompute is slow and flickery. **Fix:**
in the preview handler build only the geometry needed to show the result (skip dims/formulas) and
set `args.isValidResult = False` so Fusion discards it and reruns the full `command_execute` on OK.
`commands/AutoHole/entry.py`

### Sketch dimension parameters share one global bare-name namespace
A qualified expression like `AutoHole.d15` won't parse. **Fix:** reference any model parameter
(including sketch dims) by its bare name (e.g. `d15`, from `dimension.parameter.name`). Use a
reference/driven dimension (`isDriving=False`) when you only need to report a length without
over-constraining an already-defined edge.
`commands/AutoHole/entry.py` (`_length_param_name`)

### Fusion works in centimeters internally
Passing inch values straight into the API makes parts 2.54x too small. **Fix:** convert with
`IN_TO_CM = 2.54` or `futil.inchValue(inches)`; expose inches in dialogs, store/compute in cm.
`lib/fusionAddInUtils/general_utils.py`

### A distance dimension between two names that alias the same stitched point is a silent zero-length dimension, and Fusion reports it as "over constrained"
PartsGen's tube outer/inner rectangles were built from 4 unconnected `addByTwoPoints` lines with no
constraints at all (the classic gotcha at the top of this file) — never actually flagged by
`sketch.isFullyConstrained` because nobody was checking it. Fixing it by porting `shaft_gen`'s
stitch-anchor-dimension pattern (see `_draw_rounded_hex`) to a new `_draw_rectangle` helper hit one
new mistake along the way: after stitching the loop with `addCoincident`, `left.endSketchPoint` is
the *same point* as `bottom.startSketchPoint` (the anchor corner), not the opposite corner — so a
height dimension written as `addDistanceDimension(bottom.startSketchPoint, left.endSketchPoint, ...)`
asks for the distance between a point and itself. Fusion doesn't call this out as degenerate; it
throws `RuntimeError: 3 : VCS_SKETCH_OVER_CONSTRAINTS` on the very next `addDistanceDimension` call,
which reads exactly like a plain over-dimensioning bug. **Fix:** after stitching a loop, always name
the far corner via the *start* point of the line leaving it (`left.startSketchPoint`), not the *end*
point of the line arriving at the anchor — draw the loop's point identities out on paper (or log each
`SketchPoint.geometry` by id) before wiring dimensions to them. Verified live via the Fusion MCP
script tool: reloading the module and calling `_draw_rectangle` directly, checking
`sketch.isFullyConstrained`, catches this in seconds without ever opening the command dialog.
`commands/PartsGen/tube_gen.py` (`_draw_rectangle`)

### Skipping a feature during preview is a UX trade-off, not a free performance win — confirm with the user before assuming it's wanted
`_create_tube` always called `_add_face_holes` — a sketch + dimensions + cut + feature rectangular
pattern *per outer face* (up to 4) — on every `executePreview` tick, not just on OK. Following
`belt_gen`/`chain_gen`'s existing `if is_preview: <cheap extrude>; return` convention for their own
expensive step (tooth patterning), this was changed to skip the hole pattern during preview too:
verified live via the Fusion MCP script tool with a duck-typed `CommandInputs` stub, `constrain=False`
dropped from ~0.93 s to ~0.065 s with 0 pattern features. **But the user rejected this fix on sight**
once it reached the live dialog — with the holes invisible until OK, they could no longer see hole
placement while adjusting width/height/hole size, which they use to "select the correct thing" (verify
positions before committing). Reverted: holes are drawn on every preview tick again, same as before.
**Lesson:** an existing convention elsewhere in the codebase (belt/chain hiding their pattern during
preview) does not mean every generator's expensive step is equally safe to hide — whether the
live-updating detail is load-bearing for the user's workflow is a product judgment, not a performance
one. Ask before applying this pattern to a new command, rather than assuming a measured speedup is
strictly better. The sketch-constraining skip (previous entry) was kept, since it has no visible effect
on the preview either way — only the *visible* hole pattern was walked back.
`commands/PartsGen/tube_gen.py` (`_create_tube`)

### Preview bodies block face picks, and the browser eye can't hide them mid-command -- set `BRepBody.isSelectable = False`
With the belt preview up, its bodies covered the face the user wanted for Offset From, and the eye toggle is locked for preview geometry. **Fix:** at the end of `executePreview`, set `isSelectable = False` on every body of the occurrences the preview added (snapshot `occurrences.count` of the active component first), so clicks go through to the model behind. Verified the property sets on a just-built body; the live dialog itself can't be driven via MCP.
`commands/PartsGen/entry.py` (`_make_preview_unselectable`)

### Ghost a preview only while one pick is active: check `SelectionCommandInput.hasFocus` in `executePreview`
Focusing a selection input fires no event, so the preview can't react to the click itself. **Fix:** auto-focus the pick from `inputChanged` (here: Offset From once both End Circles are in) so the preview that follows sees `hasFocus`, and ghost only while it is focused *and* empty -- the pick fires another preview that goes back to opaque. Set `Component.opacity` on the preview's new components (safe: nothing else shares them).
`commands/PartsGen/entry.py` (`_offset_face_picking`)

### Read every `SelectionCommandInput` pick *before* the first timeline change -- adding an occurrence empties them
PartsGen Tube "Between Two Faces" failed on OK with `RuntimeError: 3 : invalid argument index` at
`face2Sel.selection(0)`, and the dialog then showed Face 2 as unselected. `_create_tube` called
`futil.add_occurrence_in_active(...)` *before* reading the Face 1 / Face 2 picks; that timeline
change clears the live selection inputs, so the later read found nothing. (The Spacer path hit the
same thing via its Hardware folder occurrence.) **Fix:** grab every pick's `.entity` up front --
through `shaft_gen._selected_entity`, which also tolerates the count/indexer race -- and only then
create occurrences, sketches or features. The entities themselves stay valid; only the input empties.
`commands/PartsGen/tube_gen.py` (`_create_tube`), `commands/PartsGen/hardware_gen.py` (`create_spacers`)

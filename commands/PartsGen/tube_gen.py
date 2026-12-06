import adsk.core
import adsk.fusion
import math
from ...lib import fusionAddInUtils as futil
from . import placement
from .shaft_gen import _selected_entity

app = adsk.core.Application.get()

# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------
IN_TO_CM = 2.54

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
PART_TUBE    = 'Tube'
LEN_FACES    = 'Between Two Faces'

THICK_1_16   = '1/16"'
THICK_1_8    = '1/8"'
THICK_CUSTOM = 'Custom'

THICKNESS_MAP = {
    THICK_1_16: 0.0625 * IN_TO_CM,
    THICK_1_8:  0.125  * IN_TO_CM,
}

HOLE_RIVENUT = 'Rivenut (19/64")'
HOLE_10_32   = '10-32 (13/64")'
HOLE_CUSTOM  = 'Custom'

HOLE_SIZE_MAP = {
    HOLE_RIVENUT: (19.0 / 64.0) * IN_TO_CM,
    HOLE_10_32:   (13.0 / 64.0) * IN_TO_CM,
}

HOLE_OFFSET_CM = 0.5 * IN_TO_CM   # 0.5 in from two edges

ATTR_GROUP       = 'FRCTools_PartsGen'
ATTR_PART_TYPE   = 'part_type'
ATTR_TUBE_WIDTH  = 'tube_width_expr'
ATTR_TUBE_HEIGHT = 'tube_height_expr'
ATTR_TUBE_THICK  = 'tube_thickness'
ATTR_CUSTOM_THICK = 'custom_thickness_expr'
ATTR_ADD_HOLES   = 'tube_add_holes'
ATTR_HOLE_SIZE   = 'hole_size'
ATTR_HOLE_DIAM   = 'hole_diam_expr'
ATTR_LEN_EXPR    = 'custom_len_expr'
ATTR_CUSTOM_NAME = 'custom_name'

# Persistent color marking the reference face (the face the part was extruded from) --
# matches entry.py's transient preview highlight so the color doesn't change when the
# dialog closes and this permanent appearance takes over.
REF_FACE_APPEARANCE_NAME = 'FRCTools_PartsGen_RefFace'
REF_FACE_COLOR           = (120, 190, 255)  # light blue

# Every generated tube body is painted Caterpillar yellow, the team's box-tube color
# (matches the yellow powder coat already used on tubes in team designs).
TUBE_APPEARANCE_NAME = 'FRCTools_Tube_CatYellow'
TUBE_COLOR           = (240, 184, 35)


# ===========================================================================
# Helpers
# ===========================================================================

def _bbox_center(face: adsk.fusion.BRepFace) -> adsk.core.Point3D:
    bb = face.boundingBox
    return adsk.core.Point3D.create(
        (bb.minPoint.x + bb.maxPoint.x) / 2.0,
        (bb.minPoint.y + bb.maxPoint.y) / 2.0,
        (bb.minPoint.z + bb.maxPoint.z) / 2.0,
    )


def _anchor_point(sketch: adsk.fusion.Sketch,
                  center: adsk.core.Point3D) -> adsk.fusion.SketchPoint:
    """Return a sketch point at `center` that a profile can be constrained against.

    A sketch on the XY plane is centred on the sketch origin, which is already a fixed
    reference. A sketch on a picked face is centred on that face's bounding box, which
    has no natural reference in the sketch, so anchor it with a fixed point.
    """
    if abs(center.x) < 1e-9 and abs(center.y) < 1e-9:
        return sketch.originPoint
    anchor = sketch.sketchPoints.add(adsk.core.Point3D.create(center.x, center.y, 0.0))
    anchor.isFixed = True
    return anchor


def _draw_rectangle(sketch: adsk.fusion.Sketch,
                    center: adsk.core.Point3D,
                    width_cm: float,
                    height_cm: float,
                    constrain: bool = True) -> list:
    """Draw a fully-constrained rectangle `width_cm` x `height_cm` centred at `center`
    in sketch space. Returns the four sketch lines (bottom, right, top, left).

    Curves created at identical coordinates are *not* merged by Fusion — the loop
    closes only by luck and can be dragged apart — so each corner is stitched with an
    explicit coincident constraint, anchored, and dimensioned (see
    `shaft_gen._draw_rounded_hex` for the original worked example of this pattern).

    `constrain=False` draws the geometry only, for use inside `executePreview`; the
    caller must rebuild with `constrain=True` for the committed result.
    """
    cx, cy = center.x, center.y
    hw = width_cm / 2.0
    hh = height_cm / 2.0

    corners = [
        adsk.core.Point3D.create(cx - hw, cy - hh, 0),
        adsk.core.Point3D.create(cx + hw, cy - hh, 0),
        adsk.core.Point3D.create(cx + hw, cy + hh, 0),
        adsk.core.Point3D.create(cx - hw, cy + hh, 0),
    ]
    lines_col = sketch.sketchCurves.sketchLines
    lines = [lines_col.addByTwoPoints(corners[i], corners[(i + 1) % 4]) for i in range(4)]

    if not constrain:
        return lines

    # --- Constrain ------------------------------------------------------------
    # 16 dof for 4 unconnected lines, removed by exactly the constraints/dimensions
    # below, so the sketch lands fully constrained.
    gc = sketch.geometricConstraints
    sd = sketch.sketchDimensions

    for i in range(4):                                                  # -8 dof
        gc.addCoincident(lines[i].endSketchPoint, lines[(i + 1) % 4].startSketchPoint)

    anchor = _anchor_point(sketch, corners[0])
    gc.addCoincident(lines[0].startSketchPoint, anchor)                 # -2 dof

    bottom, right, top, left = lines
    gc.addHorizontal(bottom)                                            # -4 dof
    gc.addHorizontal(top)
    gc.addVertical(right)
    gc.addVertical(left)

    sd.addDistanceDimension(                                            # -2 dof
        bottom.startSketchPoint, bottom.endSketchPoint,
        adsk.fusion.DimensionOrientations.AlignedDimensionOrientation,
        adsk.core.Point3D.create(cx, cy - hh - 0.3, 0.0))
    sd.addDistanceDimension(
        bottom.startSketchPoint, left.startSketchPoint,
        adsk.fusion.DimensionOrientations.AlignedDimensionOrientation,
        adsk.core.Point3D.create(cx - hw - 0.3, cy, 0.0))

    return lines


def _extrude_direction(face1: adsk.fusion.BRepFace,
                       centroid1: adsk.core.Point3D,
                       centroid2: adsk.core.Point3D):
    """Return the ExtentDirection such that the extrusion goes from face1 toward face2."""
    dx = centroid2.x - centroid1.x
    dy = centroid2.y - centroid1.y
    dz = centroid2.z - centroid1.z
    _, n = face1.evaluator.getNormalAtPoint(face1.pointOnFace)
    dot = dx * n.x + dy * n.y + dz * n.z
    return (
        adsk.fusion.ExtentDirections.PositiveExtentDirection
        if dot >= 0
        else adsk.fusion.ExtentDirections.NegativeExtentDirection
    )


def _extrude_one_side(comp: adsk.fusion.Component,
                      profile: adsk.fusion.Profile,
                      operation: adsk.fusion.FeatureOperations,
                      face2_or_none,
                      custom_len_expr,
                      ext_dir: adsk.fusion.ExtentDirections) -> adsk.fusion.ExtrudeFeature:
    """Extrude `profile` either to face2 (parametric) or by a fixed length."""
    extrudes = comp.features.extrudeFeatures
    extInput = extrudes.createInput(profile, operation)
    if face2_or_none is not None:
        extent = adsk.fusion.ToEntityExtentDefinition.create(face2_or_none, False)
    else:
        extent = adsk.fusion.DistanceExtentDefinition.create(
            adsk.core.ValueInput.createByString(custom_len_expr)
        )
    extInput.setOneSideExtent(extent, ext_dir)
    return extrudes.add(extInput)


# ===========================================================================
# Tube face holes — seed hole + feature rectangular pattern
# ===========================================================================

def _add_face_holes(comp: adsk.fusion.Component,
                    body: adsk.fusion.BRepBody,
                    hole_diam_cm: float,
                    extrusion_axis: adsk.core.Vector3D,
                    custom_len_expr=None,
                    constrain: bool = True):
    """Drill holes through each pair of opposite tube walls.

    Only two adjacent outer faces are sketched (one per wall direction); each
    seed hole is cut the tube's full depth, so it passes through both the near wall and
    the opposite wall.  One seed hole is sketched and extruded, then a **feature** rectangular
    pattern replicates that cut.  Because the replication lives at the
    feature level (not the sketch level), Fusion re-drives every cut
    instance on each recompute — so when ``custom_len_expr`` is a user
    parameter the hole count updates automatically alongside the tube length.

    Pattern quantity along the tube axis:
      - Custom Length mode: ``floor(expr / 1 in)`` — fully parametric.
      - Between-Faces mode: computed once from the actual face edge length.
    """
    futil.log(f'_add_face_holes: starting, diam={hole_diam_cm:.4f} cm, faces={body.faces.count}')

    bb = body.boundingBox
    body_cx = (bb.minPoint.x + bb.maxPoint.x) / 2.0
    body_cy = (bb.minPoint.y + bb.maxPoint.y) / 2.0
    body_cz = (bb.minPoint.z + bb.maxPoint.z) / 2.0

    # --- Collect one outer wall face per wall direction ---------------------
    # A full-depth cut from one face also drills the opposite wall, so a face
    # parallel to one already kept is skipped -- leaving two adjacent faces.
    outer_faces  = []
    kept_normals = []
    seen_ids     = set()

    for face in body.faces:
        _, face_normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
        if abs(face_normal.dotProduct(extrusion_axis)) > 0.5:
            continue
        face_center = _bbox_center(face)
        to_face = adsk.core.Vector3D.create(
            face_center.x - body_cx,
            face_center.y - body_cy,
            face_center.z - body_cz,
        )
        if to_face.dotProduct(face_normal) <= 0:
            continue
        fid = face.tempId
        if fid in seen_ids:
            continue
        seen_ids.add(fid)
        if any(abs(face_normal.dotProduct(n)) > 0.5 for n in kept_normals):
            continue
        kept_normals.append(face_normal)
        outer_faces.append(face)

    futil.log(f'_add_face_holes: {len(outer_faces)} outer faces (one per wall direction)')

    holeArea = hole_diam_cm ** 2 * math.pi / 4.0

    for face in outer_faces:
        try:
            # --- Sketch: seed hole ------------------------------------------
            # Every API call costs ~0.1 s in a big assembly and this runs on each
            # preview tick, so: reuse the edges sketches.add() already projects
            # (a separate project() per edge doubled them), draw the circle at its
            # final spot (no dimension values to set), and defer sketch compute
            # while drawing.
            sketch: adsk.fusion.Sketch = comp.sketches.add(face)
            sketch.name = 'SeedHole'

            edge_list = [l for l in sketch.sketchCurves.sketchLines if l.length > 1e-4]
            if len(edge_list) < 2:
                futil.log('  _add_face_holes: insufficient edges, skipping face')
                continue

            edge_list.sort(key=lambda e: e.length, reverse=True)
            longEdge  = edge_list[0]
            shortEdge = edge_list[-1]

            lengthIn = longEdge.length  / IN_TO_CM
            widthIn  = shortEdge.length / IN_TO_CM

            if widthIn < 0.9:
                futil.log(f'  _add_face_holes: face too narrow ({widthIn:.2f}"), skipping')
                continue

            # A short edge that shares an end with longEdge; that end is the corner.
            # The sign flips each edge's unit vector to point away from the corner.
            cornerPoint = None
            for cand in edge_list:
                if abs(cand.length - shortEdge.length) > 1e-4:
                    continue
                for lp, leSign in ((longEdge.startSketchPoint, 1), (longEdge.endSketchPoint, -1)):
                    for sp, seSign in ((cand.startSketchPoint, 1), (cand.endSketchPoint, -1)):
                        if cornerPoint is None and lp.geometry.isEqualTo(sp.geometry):
                            cornerPoint, shortEdge = lp, cand
                            leSignF, seSignF = leSign, seSign

            if cornerPoint is None:
                futil.log('  _add_face_holes: no shared corner, skipping face')
                continue

            leUnitVec = futil.multVector2D(futil.sketchLineUnitVec(longEdge),  leSignF)
            seUnitVec = futil.multVector2D(futil.sketchLineUnitVec(shortEdge), seSignF)

            # Seed hole circle, HOLE_OFFSET_CM in from both edges
            cp = cornerPoint.geometry
            seedPt = adsk.core.Point3D.create(
                cp.x + (leUnitVec.x + seUnitVec.x) * HOLE_OFFSET_CM,
                cp.y + (leUnitVec.y + seUnitVec.y) * HOLE_OFFSET_CM,
                0.0,
            )
            sketch.isComputeDeferred = True
            try:
                cornerHole = sketch.sketchCurves.sketchCircles.addByCenterRadius(
                    seedPt, hole_diam_cm / 2.0
                )
                # Dimensions only on the committed build -- the geometry is already
                # exact, so the preview looks identical without them.
                if constrain:
                    sd = sketch.sketchDimensions
                    sd.addDiameterDimension(
                        cornerHole, futil.offsetPoint3D(seedPt, 0.1, 0.1, 0))
                    sd.addOffsetDimension(longEdge,  cornerHole.centerSketchPoint, cp)
                    sd.addOffsetDimension(shortEdge, cornerHole.centerSketchPoint, cp)

                # Construction lines from the corner in the two pattern directions.
                # The projected edges can't stand in for these: which way Fusion
                # runs a pattern along a sketch line doesn't reliably follow the
                # line's start->end, and a negative spacing only sometimes flips it.
                lines = sketch.sketchCurves.sketchLines
                len_dir_line = lines.addByTwoPoints(cp, adsk.core.Point3D.create(
                    cp.x + leUnitVec.x * 20.0, cp.y + leUnitVec.y * 20.0, 0.0))
                len_dir_line.isConstruction = True
                wid_dir_line = lines.addByTwoPoints(cp, adsk.core.Point3D.create(
                    cp.x + seUnitVec.x * 20.0, cp.y + seUnitVec.y * 20.0, 0.0))
                wid_dir_line.isConstruction = True
                if constrain:
                    gc = sketch.geometricConstraints
                    for dir_line, edge in ((len_dir_line, longEdge), (wid_dir_line, shortEdge)):
                        gc.addCoincident(dir_line.startSketchPoint, cornerPoint)
                        gc.addCollinear(dir_line, edge)
                        sd.addDistanceDimension(
                            dir_line.startSketchPoint, dir_line.endSketchPoint,
                            adsk.fusion.DimensionOrientations.AlignedDimensionOrientation,
                            dir_line.endSketchPoint.geometry)
            finally:
                sketch.isComputeDeferred = False

            # --- Extrude-cut the single seed hole --------------------------
            seed_profile = None
            for profile in sketch.profiles:
                if abs(holeArea - profile.areaProperties().area) < holeArea * 0.05:
                    seed_profile = profile
                    break

            if seed_profile is None:
                futil.log('  _add_face_holes: seed profile not found')
                continue

            extrudes = comp.features.extrudeFeatures
            cutInput = extrudes.createInput(
                seed_profile, adsk.fusion.FeatureOperations.CutFeatureOperation
            )
            # Cut the tube's full depth across this face (plus a margin) so it
            # drills this wall and the opposite one. Not ThroughAllExtentDefinition:
            # in an assembly document through-all fails with "No target body!" and
            # the cut silently does nothing -- which then breaks the pattern below.
            # participantBodies keeps it from cutting anything else.
            _, face_normal = face.evaluator.getNormalAtPoint(face.pointOnFace)
            depth_cm = (abs(face_normal.x) * (bb.maxPoint.x - bb.minPoint.x) +
                        abs(face_normal.y) * (bb.maxPoint.y - bb.minPoint.y) +
                        abs(face_normal.z) * (bb.maxPoint.z - bb.minPoint.z))
            cutExtent = adsk.fusion.DistanceExtentDefinition.create(
                adsk.core.ValueInput.createByReal(depth_cm + 0.25)
            )
            cutInput.setOneSideExtent(
                cutExtent, adsk.fusion.ExtentDirections.NegativeExtentDirection
            )
            cutInput.participantBodies = [body]
            seed_cut = extrudes.add(cutInput)

            # --- Feature rectangular pattern — replicates the seed cut -----
            # Add a small epsilon before truncation to counteract floating-point
            # imprecision in edge-length measurements from ToEntity extrusions.
            # Without this, a 2" face may measure as 1.9999…" and int() gives 1
            # instead of 2, dropping the second row of holes.
            n_width  = max(1, int(widthIn  + 1e-9))
            n_length = max(1, int(lengthIn + 1e-9))

            if custom_len_expr is not None:
                qty_length = adsk.core.ValueInput.createByString(
                    # Parenthesised so an expression like "base_len + 2 in" divides as
                    # a whole, and never below one hole (a length under 1 in).
                    f'max(1; floor(({custom_len_expr}) / 1 in))'
                )
            else:
                qty_length = futil.Value(n_length)

            futil.log(f'  _add_face_holes: {n_width}×{n_length} pattern '
                      f'({widthIn:.2f}"×{lengthIn:.2f}")')

            feat_col = adsk.core.ObjectCollection.create()
            feat_col.add(seed_cut)

            pat_feats = comp.features.rectangularPatternFeatures
            pat_input = pat_feats.createInput(
                feat_col,
                len_dir_line,
                qty_length,
                adsk.core.ValueInput.createByString('1 in'),
                adsk.fusion.PatternDistanceType.SpacingPatternDistanceType,
            )
            if n_width > 1:
                pat_input.directionTwoEntity = wid_dir_line
                pat_input.quantityTwo        = futil.Value(n_width)
                pat_input.distanceTwo        = adsk.core.ValueInput.createByString('1 in')
            pat_feats.add(pat_input)

        except Exception:
            futil.handle_error('_add_face_holes face', show_message_box=True)


# ===========================================================================
# Tube creation
# ===========================================================================

def _create_tube(inputs: adsk.core.CommandInputs, constrain: bool = True):
    tubeWidthInp:   adsk.core.ValueCommandInput     = inputs.itemById('tube_width')
    tubeHeightInp:  adsk.core.ValueCommandInput     = inputs.itemById('tube_height')
    tubeThickInp:   adsk.core.DropDownCommandInput  = inputs.itemById('tube_thickness')
    customThickInp: adsk.core.ValueCommandInput     = inputs.itemById('custom_thickness')
    lenTypeInp:     adsk.core.DropDownCommandInput  = inputs.itemById('length_type')
    face1Sel:       adsk.core.SelectionCommandInput = inputs.itemById('face1_selection')
    face2Sel:       adsk.core.SelectionCommandInput = inputs.itemById('face2_selection')
    customLenInp:   adsk.core.ValueCommandInput     = inputs.itemById('custom_length')

    w_cm = tubeWidthInp.value
    h_cm = tubeHeightInp.value
    if tubeThickInp.selectedItem.name == THICK_CUSTOM:
        t_cm = customThickInp.value
    else:
        t_cm = THICKNESS_MAP[tubeThickInp.selectedItem.name]

    # Defensive guard — command_validate_input already blocks these values from the
    # dialog's OK button, but executePreview can call this function with a transient
    # or momentarily-invalid value while the user is still typing.
    if w_cm <= 0 or h_cm <= 0 or t_cm <= 0 or t_cm >= min(w_cm, h_cm) / 2.0:
        futil.log('PartsGen _create_tube: invalid dimensions, skipping')
        return

    len_type = lenTypeInp.selectedItem.name

    # Read the face picks before anything touches the timeline: adding the tube's
    # occurrence below empties the live selection inputs, and selection(0) then raises
    # "invalid argument index" on OK.
    face1_pick = face2_pick = None
    if len_type == LEN_FACES:
        face1_pick = _selected_entity(face1Sel)
        face2_pick = _selected_entity(face2Sel)
        if face1_pick is None or face2_pick is None:
            futil.log('PartsGen _create_tube: face1/face2 not yet selected, skipping')
            return

    design       = adsk.fusion.Design.cast(app.activeProduct)
    rootComp     = design.rootComponent
    start_marker = design.timeline.markerPosition
    trans        = placement.origin_transform()    # the dialog's Move triad
    try:
        workingOcc   = futil.add_occurrence_in_active(design, trans)   # root-context proxy
    except RuntimeError:
        futil.popup_error(
            'Cannot create tube: this document is in Part Design mode, '
            'which only supports a single component.\n\n'
            'Please open or create an Assembly document and try again.'
        )
        return
    workingComp  = workingOcc.component

    try:
        w_in = w_cm / IN_TO_CM
        h_in = h_cm / IN_TO_CM
        t_in = t_cm / IN_TO_CM
        workingComp.name = f'Tube_{w_in:.4g}x{h_in:.4g}_T{t_in:.4g}in'

        customNameInp = inputs.itemById('custom_name')
        custom_name = customNameInp.value.strip() if customNameInp is not None else ''
        if custom_name:
            workingComp.name = custom_name

        if len_type == LEN_FACES:
            face1: adsk.fusion.BRepFace = face1_pick
            face2: adsk.fusion.BRepFace = face2_pick
            centroid1       = _bbox_center(face1)
            centroid2       = _bbox_center(face2)
            ext_dir         = _extrude_direction(face1, centroid1, centroid2)
            sketch_plane    = face1
            face2_target    = face2
            custom_len_expr = None
            _, face1_normal = face1.evaluator.getNormalAtPoint(face1.pointOnFace)
            extrusion_axis  = face1_normal
        else:
            face1           = None
            face2_target    = None
            centroid1       = adsk.core.Point3D.create(0, 0, 0)
            ext_dir         = adsk.fusion.ExtentDirections.PositiveExtentDirection
            custom_len_expr = customLenInp.expression
            sketch_plane    = rootComp.xYConstructionPlane
            extrusion_axis  = adsk.core.Vector3D.create(0, 0, 1)

        # --- Wall profile sketch: outer + inner rectangle -----------------------
        # One sketch and one extrude of the ring between the rectangles, rather
        # than an outer solid plus an inner cut -- a whole sketch and feature
        # fewer on every preview tick.
        wall_sketch: adsk.fusion.Sketch = workingComp.sketches.addWithoutEdges(sketch_plane)
        wall_sketch.name = 'TubeProfile'

        c_sk   = wall_sketch.modelToSketchSpace(centroid1)
        cx, cy = c_sk.x, c_sk.y

        wall_sketch.isComputeDeferred = True
        try:
            _draw_rectangle(wall_sketch, adsk.core.Point3D.create(cx, cy, 0), w_cm, h_cm,
                            constrain=constrain)
            _draw_rectangle(wall_sketch, adsk.core.Point3D.create(cx, cy, 0),
                            w_cm - 2 * t_cm, h_cm - 2 * t_cm, constrain=constrain)
        finally:
            wall_sketch.isComputeDeferred = False

        # The ring is the profile with two loops (outer boundary + inner hole).
        wall_profile = next((p for p in wall_sketch.profiles if p.profileLoops.count == 2), None)
        if wall_profile is None:
            futil.popup_error('Parts Gen: could not create tube wall profile.')
            workingOcc.deleteMe()
            return

        # --- Extrude the tube wall ----------------------------------------------
        outer_feat = _extrude_one_side(
            workingComp, wall_profile,
            adsk.fusion.FeatureOperations.NewBodyFeatureOperation,
            face2_target, custom_len_expr, ext_dir
        )
        body = outer_feat.bodies.item(0)

        # --- Tube color ------------------------------------------------------------
        try:
            body.appearance = futil.get_or_create_appearance(
                design, TUBE_APPEARANCE_NAME, TUBE_COLOR)
        except Exception:
            futil.log('PartsGen: failed to color tube body')

        # --- Holes on each outer face --------------------------------------------
        try:
            tubeHolesInp: adsk.core.BoolValueCommandInput = inputs.itemById('tube_add_holes')
            if tubeHolesInp is not None and tubeHolesInp.value:
                holeSizeInp: adsk.core.DropDownCommandInput = inputs.itemById('hole_size')
                if holeSizeInp.selectedItem.name == HOLE_CUSTOM:
                    hole_diam_cm = inputs.itemById('hole_diameter').value
                else:
                    hole_diam_cm = HOLE_SIZE_MAP[holeSizeInp.selectedItem.name]
                _add_face_holes(workingComp, body, hole_diam_cm, extrusion_axis, custom_len_expr,
                                constrain=constrain)
        except Exception:
            futil.handle_error('PartsGen _add_face_holes', show_message_box=True)

        # --- Save PartsGen attributes for right-click edit ----------------------
        try:
            if len_type == LEN_FACES:
                d = math.sqrt(
                    (centroid2.x - centroid1.x) ** 2 +
                    (centroid2.y - centroid1.y) ** 2 +
                    (centroid2.z - centroid1.z) ** 2
                )
                _save_tube_attrs(workingComp, inputs, f'{d / IN_TO_CM:.6g} in', custom_name)
            else:
                _save_tube_attrs(workingComp, inputs, custom_len_expr, custom_name)
        except Exception:
            futil.log('PartsGen: failed to save tube attributes')

        futil.group_timeline_features(design, start_marker, workingComp.name)

        # The face the tube was extruded from -- stays live through the hole
        # cuts above, since Fusion keeps an extrude feature's startFaces in
        # sync as later participant-body operations modify the same body.
        ref_face = outer_feat.startFaces.item(0) if outer_feat.startFaces.count > 0 else None

        # Persistently color it so the reference face is still obvious after OK,
        # not just during the dialog's live preview (entry.py handles that part
        # with a transient CustomGraphics overlay). Only on the real, fully
        # constrained build -- not every preview tick -- and only if the user
        # hasn't unchecked "Highlight Reference Face".
        highlightInp = inputs.itemById('highlight_ref_face')
        highlight_enabled = highlightInp is None or highlightInp.value
        if constrain and highlight_enabled and ref_face is not None:
            try:
                appearance = futil.get_or_create_appearance(
                    design, REF_FACE_APPEARANCE_NAME, REF_FACE_COLOR)
                ref_face.appearance = appearance
            except Exception:
                futil.log('PartsGen: failed to color tube reference face')

        return ref_face
    except Exception:
        try:
            workingOcc.deleteMe()
        except Exception:
            pass
        futil.handle_error('PartsGen _create_tube', show_message_box=True)


# ===========================================================================
# Attributes + in-place edit
# ===========================================================================

_TUBE_ATTR_KEYS = (ATTR_PART_TYPE, ATTR_TUBE_WIDTH, ATTR_TUBE_HEIGHT, ATTR_TUBE_THICK,
                   ATTR_CUSTOM_THICK, ATTR_ADD_HOLES, ATTR_HOLE_SIZE, ATTR_HOLE_DIAM,
                   ATTR_LEN_EXPR, ATTR_CUSTOM_NAME)


def _save_tube_attrs(comp: adsk.fusion.Component, inputs: adsk.core.CommandInputs,
                     len_expr: str, custom_name: str):
    """Store the dialog's tube settings on `comp` for the right-click Edit. Old values are
    removed first, so an in-place edit doesn't leave e.g. a stale custom hole size behind."""
    comp_attrs = comp.attributes
    for key in _TUBE_ATTR_KEYS:
        old = comp_attrs.itemByName(ATTR_GROUP, key)
        if old:
            old.deleteMe()
    tubeThickInp = inputs.itemById('tube_thickness')
    comp_attrs.add(ATTR_GROUP, ATTR_PART_TYPE,   PART_TUBE)
    comp_attrs.add(ATTR_GROUP, ATTR_TUBE_WIDTH,  inputs.itemById('tube_width').expression)
    comp_attrs.add(ATTR_GROUP, ATTR_TUBE_HEIGHT, inputs.itemById('tube_height').expression)
    comp_attrs.add(ATTR_GROUP, ATTR_TUBE_THICK,  tubeThickInp.selectedItem.name)
    if tubeThickInp.selectedItem.name == THICK_CUSTOM:
        comp_attrs.add(ATTR_GROUP, ATTR_CUSTOM_THICK, inputs.itemById('custom_thickness').expression)
    _ahi = inputs.itemById('tube_add_holes')
    _add = _ahi.value if _ahi else False
    comp_attrs.add(ATTR_GROUP, ATTR_ADD_HOLES, str(_add))
    if _add:
        _hsi = inputs.itemById('hole_size')
        if _hsi:
            comp_attrs.add(ATTR_GROUP, ATTR_HOLE_SIZE, _hsi.selectedItem.name)
            if _hsi.selectedItem.name == HOLE_CUSTOM:
                _hdi = inputs.itemById('hole_diameter')
                if _hdi:
                    comp_attrs.add(ATTR_GROUP, ATTR_HOLE_DIAM, _hdi.expression)
    comp_attrs.add(ATTR_GROUP, ATTR_LEN_EXPR, len_expr)
    if custom_name:
        comp_attrs.add(ATTR_GROUP, ATTR_CUSTOM_NAME, custom_name)


def _hole_layout(w_cm: float, h_cm: float) -> tuple:
    """What decides a tube's hole pattern across its walls (see _add_face_holes): the hole
    count across each wall, and whether the wall is too narrow to get holes at all."""
    return tuple((int(x / IN_TO_CM + 1e-9), x / IN_TO_CM < 0.9) for x in (w_cm, h_cm))


def update_tube_in_place(occ: adsk.fusion.Occurrence, inputs: adsk.core.CommandInputs) -> bool:
    """Apply the Edit dialog's settings to an existing tube by changing its own features --
    wall extrude length, profile dimensions, hole diameter, hole-pattern counts -- instead of
    deleting and rebuilding it. The occurrence, its body and its faces stay the same objects,
    so the joints made to the tube (and its position) survive; deleting the occurrence
    would cascade-delete every one of them.

    Returns False, having changed nothing, when the edit can't be done in place (a tube
    from before this layout, a Between-Two-Faces tube whose length changed, or a width /
    height change that changes the hole layout); the caller then rebuilds it. Raises if it
    fails part-way, so the caller can fail the command and Fusion rolls the edit back.
    """
    comp = occ.component
    design = adsk.fusion.Design.cast(app.activeProduct)
    um = design.unitsManager

    # --- New settings from the dialog ----------------------------------------
    w_cm = inputs.itemById('tube_width').value
    h_cm = inputs.itemById('tube_height').value
    thick_name = inputs.itemById('tube_thickness').selectedItem.name
    t_cm = (inputs.itemById('custom_thickness').value if thick_name == THICK_CUSTOM
            else THICKNESS_MAP[thick_name])
    if w_cm <= 0 or h_cm <= 0 or t_cm <= 0 or t_cm >= min(w_cm, h_cm) / 2.0:
        return False
    if inputs.itemById('length_type').selectedItem.name == LEN_FACES:
        return False
    len_expr = inputs.itemById('custom_length').expression
    holes_inp = inputs.itemById('tube_add_holes')
    want_holes = holes_inp is not None and holes_inp.value
    hole_diam_cm = None
    if want_holes:
        size_name = inputs.itemById('hole_size').selectedItem.name
        hole_diam_cm = (inputs.itemById('hole_diameter').value if size_name == HOLE_CUSTOM
                        else HOLE_SIZE_MAP[size_name])
    name_inp = inputs.itemById('custom_name')
    custom_name = name_inp.value.strip() if name_inp is not None else ''

    # --- The tube's existing features (as _create_tube builds them) ----------
    profile_sk = comp.sketches.itemByName('TubeProfile')
    if profile_sk is None or profile_sk.sketchDimensions.count != 4:
        futil.log('PartsGen tube edit: no TubeProfile sketch with 4 dimensions -- rebuilding')
        return False
    extrudes = comp.features.extrudeFeatures
    ops = adsk.fusion.FeatureOperations
    wall = next((e for e in extrudes if e.operation == ops.NewBodyFeatureOperation), None)
    if wall is None or wall.bodies.count != 1:
        futil.log('PartsGen tube edit: no wall extrude -- rebuilding')
        return False
    body = wall.bodies.item(0)
    seed_cuts = [e for e in extrudes if e.operation == ops.CutFeatureOperation]
    patterns = list(comp.features.rectangularPatternFeatures)
    seed_sketches = [s for s in comp.sketches if s.name.startswith('SeedHole')]
    has_holes = bool(seed_cuts or patterns)

    dims = profile_sk.sketchDimensions
    old_w, old_h = dims.item(0).parameter.value, dims.item(1).parameter.value
    old_t = (old_w - dims.item(2).parameter.value) / 2.0
    if has_holes and want_holes and _hole_layout(old_w, old_h) != _hole_layout(w_cm, h_cm):
        futil.log('PartsGen tube edit: width/height change alters the hole layout -- rebuilding')
        return False

    wall_extent = adsk.fusion.DistanceExtentDefinition.cast(wall.extentOne)
    if wall_extent is None:
        # Built Between Two Faces: its length comes from those faces. Fine as long as the
        # length wasn't changed in the dialog (it shows the measured length).
        stored = comp.attributes.itemByName(ATTR_GROUP, ATTR_LEN_EXPR)
        try:
            same_len = stored is not None and abs(
                um.evaluateExpression(stored.value, 'cm') -
                um.evaluateExpression(len_expr, 'cm')) < 1e-4
        except Exception:
            same_len = False
        if not same_len:
            futil.log('PartsGen tube edit: Between-Two-Faces tube length changed -- rebuilding')
            return False

    # The rectangles are each pinned by a fixed point at their first corner, not their
    # centre, so a dimension change alone would grow them from that corner (off-centre,
    # with uneven walls). Re-place both anchors about the profile's centre first.
    anchors = [p for p in profile_sk.sketchPoints
               if p.isFixed and p != profile_sk.originPoint]
    ends = [pt.geometry for ln in profile_sk.sketchCurves.sketchLines
            for pt in (ln.startSketchPoint, ln.endSketchPoint)]
    if len(anchors) != 2 or not ends:
        futil.log('PartsGen tube edit: profile anchors not found -- rebuilding')
        return False
    cx = sum(p.x for p in ends) / len(ends)
    cy = sum(p.y for p in ends) / len(ends)
    anchors.sort(key=lambda p: -math.hypot(p.geometry.x - cx, p.geometry.y - cy))
    outer_anchor, inner_anchor = anchors

    # --- Nothing changed yet; from here on, failures raise ---------------------
    profile_changed = (abs(w_cm - old_w) > 1e-6 or abs(h_cm - old_h) > 1e-6
                       or abs(t_cm - old_t) > 1e-6)
    if profile_changed:
        targets = ((outer_anchor, w_cm, h_cm),
                   (inner_anchor, w_cm - 2 * t_cm, h_cm - 2 * t_cm))
        for anchor, _, _ in targets:
            anchor.isFixed = False
        for anchor, aw, ah in targets:
            g = anchor.geometry
            anchor.move(adsk.core.Vector3D.create(cx - aw / 2.0 - g.x,
                                                  cy - ah / 2.0 - g.y, 0.0))
        dims.item(0).parameter.value = w_cm
        dims.item(1).parameter.value = h_cm
        dims.item(2).parameter.value = w_cm - 2 * t_cm
        dims.item(3).parameter.value = h_cm - 2 * t_cm
        for anchor, _, _ in targets:
            anchor.isFixed = True

    if wall_extent is not None:
        wall_extent.distance.expression = len_expr

    if has_holes and not want_holes:
        # Features before their sketches, newest first.
        for item in reversed(patterns):
            item.deleteMe()
        for item in reversed(seed_cuts):
            item.deleteMe()
        for item in reversed(seed_sketches):
            item.deleteMe()
    elif has_holes:
        for sk in seed_sketches:
            for dim in sk.sketchDimensions:
                if adsk.fusion.SketchDiameterDimension.cast(dim):
                    dim.parameter.value = hole_diam_cm
        # Each seed cut runs the tube's full depth across its wall (see _add_face_holes).
        for cut in seed_cuts:
            depth = adsk.fusion.DistanceExtentDefinition.cast(cut.extentOne)
            if depth is None:
                continue
            old_depth = abs(depth.distance.value) - 0.25
            across = h_cm if abs(old_depth - old_h) < abs(old_depth - old_w) else w_cm
            depth.distance.value = math.copysign(across + 0.25, depth.distance.value)
        if wall_extent is not None:
            for pat in patterns:
                pat.quantityOne.expression = f'max(1; floor(({len_expr}) / 1 in))'
    elif want_holes:
        start_face = wall.startFaces.item(0)
        _, axis = start_face.evaluator.getNormalAtPoint(start_face.pointOnFace)
        _add_face_holes(comp, body, hole_diam_cm, axis,
                        len_expr if wall_extent is not None else None)

    if custom_name:
        comp.name = custom_name
    elif profile_changed or comp.attributes.itemByName(ATTR_GROUP, ATTR_CUSTOM_NAME):
        comp.name = (f'Tube_{w_cm / IN_TO_CM:.4g}x{h_cm / IN_TO_CM:.4g}'
                     f'_T{t_cm / IN_TO_CM:.4g}in')

    stored_len = len_expr
    if wall_extent is None:
        stored = comp.attributes.itemByName(ATTR_GROUP, ATTR_LEN_EXPR)
        stored_len = stored.value if stored else len_expr
    _save_tube_attrs(comp, inputs, stored_len, custom_name)

    if not profile_sk.isFullyConstrained:
        futil.log('PartsGen tube edit: TubeProfile is not fully constrained after the edit')
    futil.log(f'PartsGen tube edit: updated {comp.name} in place')
    return True

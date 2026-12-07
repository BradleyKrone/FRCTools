import json
import math
import uuid
import adsk.core
import adsk.fusion
from ...lib import fusionAddInUtils as futil
from .shaft_gen import (ATTR_GROUP, _hide_joint, _native, _world_xform, _world_circle,
                        _true_face_normal)
from .hardware_gen import (HARDWARE_CATEGORIES, HARDWARE_PARTS, _hole_frame, _selected_edges,
                           add_hardware_to_edges)

app = adsk.core.Application.get()

# ---------------------------------------------------------------------------
# Gusset: a flat sheet-metal plate laid over holes the user picks (e.g. the 10-32 holes on
# the faces of two box tubes that meet). The plate lies on the face the picked hole rims sit
# on, its outline is the convex hull of the hole centres grown by the Edge Margin (an arc
# round every outside hole, joined by tangent lines), and it has a 10-32 clearance hole at
# every pick. It is built as a sheet-metal Base Flange with a "FRC Gusset <t> in" rule, so
# it has a flat pattern; if that (preview) API fails, a plain extrude is used instead.
# Optionally a 10-32 bolt goes through every gusset hole (hardware_gen's insert + joint).
#
# Lighten (on by default) cuts pockets for weight while keeping it strong and plasma-cuttable:
#   - every hole keeps a ring of metal (Web Width) between its edge and any pocket, and the
#     outer frame is the Edge Margin + that ring -- the bolted load path stays solid;
#   - the pocket is the hull pulled in from every edge, so a triangle gusset keeps its
#     triangle (a truss), and pockets longer than Max Pocket Length are split by ribs as
#     wide as the web (short spans don't buckle or flex);
#   - a hole inside the plate (not on the outline) gets a rib through it;
#   - every pocket corner is rounded (Pocket Corner Radius): no sharp inside corner to crack
#     from, and a radius a plasma torch can follow. Pockets too small to cut cleanly are skipped.
# Pockets are drawn like the outline (fixed centre points, one radius + equal, tangent lines),
# so the sketch stays fully constrained.
#
# Pick modes: Auto (the default) -- click the face the gusset lies on, on each of two tubes,
# and auto_hole_edges() picks Holes per Part holes on each: one straight row along the tube
# (on a two-row face, the row nearer the other tube's middle), the ones nearest the other
# tube. Manual -- click every hole rim yourself.
#
# build_gusset() takes edges, not dialog inputs, so MCP scripts can drive it directly
# (auto_hole_edges() turns two faces into those edges).
# ---------------------------------------------------------------------------
PART_GUSSET = 'Gusset'

IN_TO_CM = 2.54
HOLE_DIAM_IN = 13 / 64           # 10-32 clearance, the same size Tube's 10-32 holes use
HOLE_R_CM = HOLE_DIAM_IN * IN_TO_CM / 2
MARGIN_DEFAULT_IN = 0.5          # flush with a 1" / 2" tube face for holes on its centre line
MIN_EDGE_WALL_CM = 0.05 * IN_TO_CM    # margin must leave this much metal outside a hole

MODE_AUTO   = 'Auto (pick 2 tube faces)'
MODE_MANUAL = 'Manual (pick holes)'
PER_PART_DEFAULT = 3
PER_PART_MAX = 8
ROW_TOL_CM = 0.05 * IN_TO_CM     # holes this close across the tube are in one row

THICK_CUSTOM = 'Custom'
THICKNESS_IN = {
    '1/16"': 0.0625,
    '1/8"':  0.125,
    '3/16"': 0.1875,
    '1/4"':  0.25,
}
THICKNESS_DEFAULT = '1/8"'

# Library rule copied for every gusset thickness (first match wins).
BASE_RULE_NAMES = ('Aluminum (in)', 'Aluminum (mm)')
RULE_NAME = 'FRC Gusset {:.4g} in'

BOLTS = [name for name in HARDWARE_CATEGORIES['Bolts'] if name.startswith('10-32')]
# Flat (chamfer) head bolts get a countersink on the bolt side of every hole, so the head
# sits flush: (head diameter in, included angle deg), measured from the bolt model. The bolt
# is placed with its head top on the plate's top face, which is where flush puts it.
COUNTERSINKS = {'10-32 x 5/8 Chamfer Head': (0.411, 82.0)}
# Metal left at the bottom of a countersink. A plate too thin for the full depth gets as
# deep a countersink as fits, and the bolt is raised so its head sits proud by the rest.
CSK_LAND_CM = 0.005 * IN_TO_CM
# "Over Rivnuts": the gusset sits on the flanges of rivnuts in the picked holes, so it is
# lifted off the face by the flange height -- measured from the 10-32 Rivnut model.
RIVNUT_FLANGE_IN = 0.030
RIVNUT = '10-32 Rivnut'            # inserted in every picked hole on OK (hardware_gen part)

# Joint. JOINT_POINT (parametric): a real rigid joint from a fixed point in the gusset sketch
# to the picked Joint Point (default: the first picked hole), so the gusset follows that hole
# when its part's geometry changes, not just when the part moves. Its angle / offset / flip
# are solved so the gusset stays where it was built (a plain point-to-point joint would
# re-clock it). The as-built options lock it to whole occurrences instead. Bolts are
# already jointed to the gusset.
JOINT_POINT = 'Rigid at a point (parametric)'
JOINT_FIRST = 'Rigid as built to first hole\'s part'
JOINT_ALL   = 'Rigid as built to every picked part'
JOINT_NONE  = 'None'
JOINT_CHOICES = (JOINT_POINT, JOINT_FIRST, JOINT_ALL, JOINT_NONE)
JOINT_POINT_FILTERS = ('CircularEdges', 'Vertices', 'SketchPoints', 'ConstructionPoints',
                       'JointOrigins')
JOINT_MATCH_TOL_CM = 1e-4

# Sanity range for a picked hole (10-32 tap 0.159" .. rivnut 0.297"); outside it is logged.
PICK_DIAM_RANGE_IN = (0.15, 0.31)

COPLANAR_TOL_CM = 0.001 * IN_TO_CM
SAME_POINT_TOL_CM = 0.001
COLLINEAR_TOL_CM = 0.001         # a vertex this close to the line of its neighbours is "on" it

# Lightening defaults (inches). Web 0.25" leaves ~1.8 bolt diameters from a hole centre to a
# pocket; a 0.125" corner radius is easy for a plasma torch and kills the stress riser.
WEB_DEFAULT_IN = 0.25
POCKET_RADIUS_DEFAULT_IN = 0.125
POCKET_SPAN_DEFAULT_IN = 3.0
MIN_POCKET_AREA_IN2 = 0.25       # smaller pockets save little and cut poorly on a plasma
MIN_POCKET_WIDTH_IN = 0.375      # narrower slivers are hard to plasma-cut cleanly
# An outline edge with no holes on it (e.g. an L gusset's diagonal) is a brace, not a bolt
# line: it keeps this many web widths of metal from the outer edge to the pocket.
BRACE_WEB_FACTOR = 2.0
MIN_POCKET_CELL_IN = 0.1         # a rib-split cell must be at least 2r + this long
PLASMA_MIN_HOLE_RATIO = 1.5      # plasma holes cut poorly under ~1.5x the plate thickness
AL_DENSITY_LB_IN3 = 0.0975       # 6061 / 5052 aluminium

# Saved on the component (not `part_type`: that would offer right-click Edit, which
# doesn't handle gussets).
ATTR_GUSSET_THICK  = 'gusset_thickness_in'
ATTR_GUSSET_MARGIN = 'gusset_margin_in'
ATTR_GUSSET_HOLES  = 'gusset_hole_count'
ATTR_GUSSET_LIGHTEN = 'gusset_lighten'   # '' = off, else 'web,radius,span' in inches
# "Update with Model": JSON of the picks (entity tokens), settings and hole layout, on the
# gusset component; its bolts carry ATTR_GUSSET_BOLT_OF = the gusset's id.
ATTR_GUSSET_LIVE    = 'gusset_live'
ATTR_GUSSET_BOLT_OF = 'gusset_bolt_of'
UPDATE_TOL_CM = 1e-4     # a hole that moved less than this (relative to the gusset) hasn't


class GussetError(Exception):
    """A problem with the picks or settings, worth telling the user about as is."""


# ===========================================================================
# Dialog
# ===========================================================================

def add_gusset_group(inputs: adsk.core.CommandInputs, visible: bool):
    """Add the Gusset part type's groups (GUSSET_GROUPS): "Gusset" (holes, thickness, edge
    margin, Flip, Over Rivnuts, Lighten, weight), "Joint" (joint type and point) and
    "Add-ons" (bolts, washers, rivnuts). entry.py shows them only for the Gusset part type."""
    children = _new_group(inputs, 'gusset_group', 'Gusset', visible)

    modeInp = children.addDropDownCommandInput(
        'gusset_mode', 'Pick', adsk.core.DropDownStyles.TextListDropDownStyle)
    modeInp.listItems.add(MODE_AUTO, True, '')
    modeInp.listItems.add(MODE_MANUAL, False, '')
    modeInp.tooltip = ('Auto: click the face the gusset lies on, on each of the two tubes, and '
                       'the holes are picked for you. Manual: click every hole rim yourself.')

    facesInp = children.addSelectionInput(
        'gusset_faces', 'Tube Faces', 'Click the face the gusset lies on, on each of the two tubes')
    facesInp.addSelectionFilter('PlanarFaces')
    facesInp.tooltip = ('Click the flat face the gusset should lie on, on each of the two tubes '
                        '(both faces on one plane, e.g. both top faces). The gusset bolts to '
                        'Holes per Part holes on each: one straight row along the tube, the '
                        'ones nearest the other tube.')

    perPartInp = children.addIntegerSpinnerCommandInput(
        'gusset_per_part', 'Holes per Part', 1, PER_PART_MAX, 1, PER_PART_DEFAULT)
    perPartInp.tooltip = 'How many bolt holes the gusset uses on each tube.'

    holesInp = children.addSelectionInput(
        'gusset_holes', 'Holes', 'Click the rim of each hole, on the face the gusset lies on')
    holesInp.addSelectionFilter('CircularEdges')
    holesInp.tooltip = ('Click the circular edge of each hole the gusset should bolt to, on the '
                        'face it should lie on. All holes must be on one flat plane. The gusset '
                        'gets a 10-32 clearance hole (13/64") at each one.')
    _apply_mode(inputs, visible)

    thickInp = children.addDropDownCommandInput(
        'gusset_thickness', 'Thickness', adsk.core.DropDownStyles.TextListDropDownStyle)
    for name in THICKNESS_IN:
        thickInp.listItems.add(name, name == THICKNESS_DEFAULT, '')
    thickInp.listItems.add(THICK_CUSTOM, False, '')

    customThickInp = children.addValueInput('gusset_custom_thickness', 'Custom Thickness', 'in',
                                            futil.inchValue(0.09))
    customThickInp.isVisible = False

    marginInp = children.addValueInput('gusset_margin', 'Edge Margin', 'in',
                                       futil.inchValue(MARGIN_DEFAULT_IN))
    marginInp.tooltip = ('Distance from each outside hole\'s centre to the gusset edge. 0.5" '
                         'makes it flush with a 1" or 2" tube for holes 0.5" from the tube edge.')

    flipInp = children.addBoolValueInput('gusset_flip', 'Flip', True, '', False)
    flipInp.tooltip = 'Put the gusset on the other side of the picked face.'

    rivnutInp = children.addBoolValueInput('gusset_rivnuts', 'Over Rivnuts', True, '', False)
    rivnutInp.tooltip = (f'The holes have rivnuts in them: lift the gusset off the face by the '
                         f'rivnut flange ({RIVNUT_FLANGE_IN:.3f}") so it sits on the flanges.')

    liveInp = children.addBoolValueInput('gusset_live', 'Update with Model', True, '', True)
    liveInp.tooltip = ('On: when the holes it was built on move (a tube edited, resized or '
                       're-spaced), the gusset is rebuilt to follow them after the edit. '
                       'Off: it stays exactly as built.')

    lightenInp = children.addBoolValueInput('gusset_lighten', 'Lighten', True, '', True)
    lightenInp.tooltip = ('Cut rounded pockets for weight, keeping a solid ring round every '
                          'hole and ribs across long pockets so the gusset stays stiff.')

    webInp = children.addValueInput('gusset_web', 'Web Width', 'in',
                                    futil.inchValue(WEB_DEFAULT_IN))
    webInp.tooltip = ('Metal left between a hole\'s edge and a pocket, and the width of the '
                      'ribs between pockets. Wider = stronger and heavier.')

    radiusInp = children.addValueInput('gusset_pocket_radius', 'Pocket Corner Radius', 'in',
                                       futil.inchValue(POCKET_RADIUS_DEFAULT_IN))
    radiusInp.tooltip = ('Rounds every pocket corner: no sharp inside corner to crack from, '
                         'and a curve a plasma torch can follow cleanly.')

    spanInp = children.addValueInput('gusset_pocket_span', 'Max Pocket Length', 'in',
                                     futil.inchValue(POCKET_SPAN_DEFAULT_IN))
    spanInp.tooltip = 'Pockets longer than this are split by ribs.'

    infoInp = children.addTextBoxCommandInput('gusset_info', 'Weight', 'Pick the tube faces',
                                              2, True)
    infoInp.tooltip = 'Estimated aluminium weight of the plate (bolts not included).'

    # Joint group: everything about how the gusset is jointed.
    children = _new_group(inputs, 'gusset_joint_group', 'Joint', visible)
    jointInp = children.addDropDownCommandInput(
        'gusset_joint', 'Joint', adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, name in enumerate(JOINT_CHOICES):
        jointInp.listItems.add(name, i == 0, '')
    jointInp.tooltip = ('Rigidly joint the gusset where it is built. "At a point" joints it to '
                        'the Joint Point (or the first hole), so it follows that hole even when '
                        'the part is edited. "As built" locks it to whole parts; "every picked '
                        'part" also ties those parts to each other through the gusset -- use it '
                        'only if they aren\'t jointed already.')

    jointPointInp = children.addSelectionInput(
        'gusset_joint_point', 'Joint Point',
        'Optional: the hole rim, point or joint origin to joint the gusset to')
    for f in JOINT_POINT_FILTERS:
        jointPointInp.addSelectionFilter(f)
    jointPointInp.setSelectionLimits(0, 1)
    jointPointInp.tooltip = ('Click this box, then a hole rim, vertex, sketch / construction point '
                             'or joint origin. The gusset is jointed there and follows it when '
                             'the design changes. Leave empty to use the first picked hole.')

    # Add-ons group: hardware added on OK.
    children = _new_group(inputs, 'gusset_addons_group', 'Add-ons', visible)
    boltsInp = children.addBoolValueInput('gusset_bolts', 'Add Bolts', True, '', False)
    boltsInp.tooltip = ('Put a 10-32 bolt through every gusset hole (added on OK, rigidly '
                        'jointed, filed in the Hardware folder).')

    boltInp = children.addDropDownCommandInput(
        'gusset_bolt', 'Bolt', adsk.core.DropDownStyles.TextListDropDownStyle)
    for i, name in enumerate(BOLTS):
        boltInp.listItems.add(name, i == 0, '')
    boltInp.isVisible = False
    boltInp.tooltip = ('A Chamfer (flat) Head bolt countersinks every gusset hole on the bolt '
                       'side, so the heads sit flush.')

    washerInp = children.addBoolValueInput('gusset_washer', 'Add Washer', True, '', False)
    washerInp.tooltip = 'Put a 10-32 washer under each bolt head.'
    washerInp.isVisible = False

    addRivnutsInp = children.addBoolValueInput('gusset_add_rivnuts', 'Add Rivnuts', True, '',
                                               False)
    addRivnutsInp.tooltip = ('Put a 10-32 rivnut in every picked hole (added on OK, jointed to '
                             'the part). Turn on Over Rivnuts too so the gusset sits on them.')


# The Gusset part type's dialog groups, top to bottom (Fusion can't nest groups).
GUSSET_GROUPS = ('gusset_group', 'gusset_joint_group', 'gusset_addons_group')


def _new_group(inputs: adsk.core.CommandInputs, group_id: str, name: str, visible: bool):
    group = inputs.addGroupCommandInput(group_id, name)
    group.isExpanded = True
    group.isVisible  = visible
    return group.children


def _auto_mode(inputs: adsk.core.CommandInputs) -> bool:
    modeInp = inputs.itemById('gusset_mode')
    return modeInp is None or modeInp.selectedItem is None or modeInp.selectedItem.name == MODE_AUTO


def _apply_mode(inputs: adsk.core.CommandInputs, visible: bool):
    """Show the Auto (faces) or Manual (holes) pick, and require picks only in the shown one
    while the gusset groups are shown, so a hidden, empty pick never blocks OK."""
    auto = _auto_mode(inputs)
    facesInp   = inputs.itemById('gusset_faces')
    perPartInp = inputs.itemById('gusset_per_part')
    holesInp   = inputs.itemById('gusset_holes')
    if facesInp is not None:
        facesInp.isVisible = auto
        facesInp.setSelectionLimits(2 if visible and auto else 0, 2)
    if perPartInp is not None:
        perPartInp.isVisible = auto
    if holesInp is not None:
        holesInp.isVisible = not auto
        # No upper limit on holes.
        holesInp.setSelectionLimits(2 if visible and not auto else 0, 0)


def focus_gusset_pick(inputs: adsk.core.CommandInputs):
    """Put the focus on the shown pick (faces in Auto, holes in Manual), so the next click
    lands in it, not in a hidden input."""
    inp = inputs.itemById('gusset_faces' if _auto_mode(inputs) else 'gusset_holes')
    if inp is not None:
        inp.hasFocus = True


def handle_gusset_input_changed(inputs: adsk.core.CommandInputs):
    """Show the custom thickness box and the bolt options only when they apply. `inputs`
    must be the command's top-level inputs."""
    group = inputs.itemById('gusset_group')
    if group is not None:
        _apply_mode(inputs, group.isVisible)
    thickInp = inputs.itemById('gusset_thickness')
    customThickInp = inputs.itemById('gusset_custom_thickness')
    if thickInp is not None and customThickInp is not None:
        customThickInp.isVisible = thickInp.selectedItem.name == THICK_CUSTOM
    jointPointInp = inputs.itemById('gusset_joint_point')
    if jointPointInp is not None:
        jointPointInp.isVisible = _joint_choice(inputs) == JOINT_POINT
    lightenInp = inputs.itemById('gusset_lighten')
    for inp_id in ('gusset_web', 'gusset_pocket_radius', 'gusset_pocket_span'):
        inp = inputs.itemById(inp_id)
        if inp is not None:
            inp.isVisible = lightenInp is not None and lightenInp.value
    boltsInp  = inputs.itemById('gusset_bolts')
    boltInp   = inputs.itemById('gusset_bolt')
    washerInp = inputs.itemById('gusset_washer')
    bolts = boltsInp is not None and boltsInp.value
    if boltInp is not None:
        boltInp.isVisible = bolts
    if washerInp is not None:
        part = HARDWARE_PARTS.get(boltInp.selectedItem.name) if boltInp is not None else None
        washerInp.isVisible = bolts and part is not None and 'washer' in part


def set_gusset_visible(inputs: adsk.core.CommandInputs, visible: bool):
    """Show/hide the groups, and require the picks only while they're shown."""
    for group_id in GUSSET_GROUPS:
        group = inputs.itemById(group_id)
        if group is not None:
            group.isVisible = visible
    _apply_mode(inputs, visible)
    if visible:
        handle_gusset_input_changed(inputs)


def _thickness_cm(inputs: adsk.core.CommandInputs) -> float:
    thickInp = inputs.itemById('gusset_thickness')
    if thickInp.selectedItem.name == THICK_CUSTOM:
        return inputs.itemById('gusset_custom_thickness').value
    return THICKNESS_IN[thickInp.selectedItem.name] * IN_TO_CM


def gusset_inputs_valid(inputs: adsk.core.CommandInputs) -> bool:
    """For validateInputs: 2 tube faces (Auto) or 2+ holes (Manual), a positive thickness,
    a margin that clears the holes."""
    marginInp = inputs.itemById('gusset_margin')
    if _auto_mode(inputs):
        facesInp = inputs.itemById('gusset_faces')
        if facesInp is None or facesInp.selectionCount != 2:
            return False
    else:
        holesInp = inputs.itemById('gusset_holes')
        if holesInp is None or holesInp.selectionCount < 2:
            return False
    if marginInp is None or marginInp.value < HOLE_R_CM + MIN_EDGE_WALL_CM:
        return False
    lighten = _lighten(inputs)
    if lighten is not None:
        web, radius, span = lighten
        if web <= 0 or radius <= 0 or span <= 2 * radius:
            return False
    try:
        return _thickness_cm(inputs) > 0
    except Exception:
        return False


def _lighten(inputs: adsk.core.CommandInputs):
    """(web, pocket corner radius, max pocket length) in cm, or None when Lighten is off."""
    lightenInp = inputs.itemById('gusset_lighten')
    if lightenInp is None or not lightenInp.value:
        return None
    return (inputs.itemById('gusset_web').value,
            inputs.itemById('gusset_pocket_radius').value,
            inputs.itemById('gusset_pocket_span').value)


def _checked(inputs: adsk.core.CommandInputs, inp_id: str) -> bool:
    inp = inputs.itemById(inp_id)
    return inp is not None and inp.value


def _standoff_cm(inputs: adsk.core.CommandInputs) -> float:
    """How far the gusset sits off the picked face: the rivnut flange with Over Rivnuts."""
    return RIVNUT_FLANGE_IN * IN_TO_CM if _checked(inputs, 'gusset_rivnuts') else 0.0


def _joint_choice(inputs: adsk.core.CommandInputs) -> str:
    jointInp = inputs.itemById('gusset_joint')
    if jointInp is None or jointInp.selectedItem is None:
        return JOINT_NONE
    return jointInp.selectedItem.name


def _set_info(inputs: adsk.core.CommandInputs, text: str):
    """Show `text` in the Weight row -- from the preview only, and only when it changed.
    Changing a dialog input while the command executes makes Fusion try to re-run it,
    which it refuses with an "Execute failed due to reentrancy" toast."""
    infoInp = inputs.itemById('gusset_info')
    if infoInp is not None and infoInp.text != text:
        try:
            infoInp.text = text
        except Exception:
            pass


def create_gusset(inputs: adsk.core.CommandInputs, is_preview: bool = False) -> bool:
    """Build the gusset from the dialog. The preview skips constraining and bolts; OK does
    the full build. Pick/setting problems are reported (popup on OK, log in preview) and
    return False."""
    auto = _auto_mode(inputs)
    # Read every pick first (see LESSONS_LEARNED.md); the faces are turned into hole edges
    # below, still before any timeline change.
    faces = _selected_edges(inputs.itemById('gusset_faces')) if auto else []
    edges = [] if auto else _selected_edges(inputs.itemById('gusset_holes'))
    perPartInp = inputs.itemById('gusset_per_part')
    per_part = perPartInp.value if perPartInp is not None else PER_PART_DEFAULT
    jointPointInp = inputs.itemById('gusset_joint_point')
    joint_point = None
    if jointPointInp is not None and jointPointInp.selectionCount > 0:
        joint_point = jointPointInp.selection(0).entity
    boltsInp  = inputs.itemById('gusset_bolts')
    boltInp   = inputs.itemById('gusset_bolt')
    washerInp = inputs.itemById('gusset_washer')
    nameInp   = inputs.itemById('custom_name')
    bolt, countersink = None, None
    if boltsInp is not None and boltsInp.value and boltInp is not None:
        # The preview has no bolts but does show the countersinks a flat-head bolt needs.
        countersink = COUNTERSINKS.get(boltInp.selectedItem.name)
        if not is_preview:
            bolt = boltInp.selectedItem.name
    info = {}
    try:
        if auto:
            if len(faces) != 2:
                raise GussetError('pick a face on each of the two tubes.')
            edges = auto_hole_edges(faces[0], faces[1], per_part)
        occ = build_gusset(
            edges,
            thickness_cm=_thickness_cm(inputs),
            margin_cm=inputs.itemById('gusset_margin').value,
            flip=inputs.itemById('gusset_flip').value,
            constrain=not is_preview,
            name=nameInp.value.strip() if nameInp is not None else '',
            bolt=bolt,
            washer=washerInp is not None and washerInp.isVisible and washerInp.value,
            lighten=_lighten(inputs),
            info=info,
            joint=None if is_preview else _joint_choice(inputs),
            joint_point=joint_point,
            countersink=countersink,
            standoff_cm=_standoff_cm(inputs),
            rivnuts=not is_preview and _checked(inputs, 'gusset_add_rivnuts'),
            live=not is_preview and _checked(inputs, 'gusset_live'))
        if is_preview:          # the dialog is closing on OK: see _set_info
            _set_info(inputs, info.get('text', ''))
        return occ is not None
    except GussetError as e:
        if is_preview:
            _set_info(inputs, f'Can\'t build: {e}')
            futil.log(f'PartsGen Gusset: {e}')
        else:
            futil.popup_error(f'Parts Gen Gusset: {e}')
        return False


# ===========================================================================
# Geometry
# ===========================================================================

def _hull(points):
    """Indices of the convex hull of 2D `points`, counter-clockwise (Andrew's monotone chain).
    Points on a hull edge are left out. All collinear -> just the two ends.

    "On an edge" is judged by distance (COLLINEAR_TOL_CM), not an exact cross product: real
    picks carry ~1e-6 cm of noise, which made a hole in a straight row along the edge a
    corner turning ~0 deg -- its outline arc then came out as a full 360 deg circle that cut
    the real corner hole off the plate."""
    order = sorted(range(len(points)), key=lambda i: points[i])
    if len(order) < 3:
        return order

    def cross(o, a, b):
        ox, oy = points[o]
        return ((points[a][0] - ox) * (points[b][1] - oy)
                - (points[a][1] - oy) * (points[b][0] - ox))

    def flat(o, a, b):
        """True if a lies on segment o-b (within the tolerance of the line, and between
        the two ends) -- a hole in a straight row along the edge, not a corner."""
        (ox, oy), (ax, ay), (bx, by) = points[o], points[a], points[b]
        base = math.hypot(bx - ox, by - oy)
        if abs(cross(o, a, b)) > COLLINEAR_TOL_CM * max(base, 1e-9):
            return False
        return ((ax - ox) * (bx - ox) + (ay - oy) * (by - oy) > 0
                and (ax - bx) * (ox - bx) + (ay - by) * (oy - by) > 0)

    # Exact hull first (strict test): a tolerance here, with noise scrambling the sort
    # order of a near-vertical row, threw away a real corner.
    lower, upper = [], []
    for i in order:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], i) <= 0:
            lower.pop()
        lower.append(i)
    for i in reversed(order):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], i) <= 0:
            upper.pop()
        upper.append(i)
    hull = lower[:-1] + upper[:-1]
    # Then drop every vertex that lies (within the tolerance) on the line of its two
    # neighbours -- the near-zero turns that drew 0 / 360 deg arcs.
    changed = True
    while changed and len(hull) > 2:
        changed = False
        for k in range(len(hull)):
            if flat(hull[k - 1], hull[k], hull[(k + 1) % len(hull)]):
                hull.pop(k)
                changed = True
                break
    return hull if len(hull) >= 2 else order[:1] + order[-1:]


def _normals(poly):
    """Outward (right-hand, for a CCW polygon) unit normal of each edge k -> k+1."""
    n = len(poly)
    normals = []
    for k in range(n):
        a, b = poly[k], poly[(k + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        normals.append((dy / length, -dx / length))
    return normals


def _rounded(poly, radius):
    """`poly` (CCW, convex; 2 points = a slot) grown by `radius`: for each vertex k,
    (start xy, end xy) of its CCW arc about that vertex; the straight edges join arc k's end
    to arc k+1's start. Equal radii, so each tangent edge is the polygon edge pushed out along
    its outward normal. Used for the outline (about the hole centres) and every pocket."""
    normals = _normals(poly)
    arcs = []
    for k, c in enumerate(poly):
        n_in, n_out = normals[k - 1], normals[k]
        arcs.append(((c[0] + radius * n_in[0], c[1] + radius * n_in[1]),
                     (c[0] + radius * n_out[0], c[1] + radius * n_out[1])))
    return arcs


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def _clip(poly, n, c):
    """The part of convex `poly` where n . p <= c (Sutherland-Hodgman, one half-plane)."""
    out = []
    count = len(poly)
    for k in range(count):
        p, q = poly[k], poly[(k + 1) % count]
        dp, dq = _dot(n, p) - c, _dot(n, q) - c
        if dp <= 0:
            out.append(p)
        if (dp < 0 < dq) or (dq < 0 < dp):
            t = dp / (dp - dq)
            out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return out


def _clean(poly, tol=1e-4):
    """Drop repeated and collinear vertices (they'd make zero-length lines / zero arcs)."""
    pts = []
    for p in poly:
        if not pts or math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > tol:
            pts.append(p)
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= tol:
        pts.pop()
    changed = True
    while changed and len(pts) >= 3:
        changed = False
        for k in range(len(pts)):
            a, b, c = pts[k - 1], pts[k], pts[(k + 1) % len(pts)]
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            # b's distance from line a-c: a near-zero turn would draw a 0 / 360 deg arc
            if abs(cross) <= COLLINEAR_TOL_CM * max(math.hypot(c[0] - a[0], c[1] - a[1]), 1e-9):
                pts.pop(k)
                changed = True
                break
    return pts if len(pts) >= 3 else []


def _area(poly):
    return 0.5 * sum(poly[k - 1][0] * p[1] - p[0] * poly[k - 1][1] for k, p in enumerate(poly))


def _perimeter(poly):
    if len(poly) < 2:
        return 0.0
    return sum(math.hypot(p[0] - poly[k - 1][0], p[1] - poly[k - 1][1])
               for k, p in enumerate(poly))


def _rounded_area(poly, radius):
    """Area of `poly` grown by `radius` (a convex polygon plus its rounded rim)."""
    return abs(_area(poly)) + _perimeter(poly) * radius + math.pi * radius ** 2


def _dist_to_poly(p, poly):
    """Distance from `p` to convex CCW `poly` (0 inside)."""
    normals = _normals(poly)
    if all(_dot(n, (p[0] - a[0], p[1] - a[1])) <= 0 for n, a in zip(normals, poly)):
        return 0.0
    best = math.inf
    for k in range(len(poly)):
        a, b = poly[k], poly[(k + 1) % len(poly)]
        ab = (b[0] - a[0], b[1] - a[1])
        t = max(0.0, min(1.0, _dot((p[0] - a[0], p[1] - a[1]), ab) / max(_dot(ab, ab), 1e-12)))
        best = min(best, math.hypot(p[0] - a[0] - t * ab[0], p[1] - a[1] - t * ab[1]))
    return best


def _holes_along(points, a, b, tol=1e-3):
    """True if a hole other than the ends lies on segment a-b."""
    ab = (b[0] - a[0], b[1] - a[1])
    length2 = _dot(ab, ab)
    for p in points:
        ap = (p[0] - a[0], p[1] - a[1])
        t = _dot(ap, ab) / length2
        if 1e-6 < t < 1 - 1e-6 and abs(ap[0] * ab[1] - ap[1] * ab[0]) / math.sqrt(length2) < tol:
            return True
    return False


def _pockets(points, hull_poly, margin, web, radius, span):
    """Lightening pockets as convex CCW 'core' polygons; each pocket is its core grown by
    `radius` (see `_rounded`). Every pocket edge stays `web` clear of every hole's edge. An
    outline edge carrying holes keeps hole radius + web of metal inside its hole line (plus
    the Edge Margin outside it); an edge with no holes is a brace, BRACE_WEB_FACTOR webs
    wide from the outer edge. Each corner hole is then cleared by a cut across its corner."""
    if len(hull_poly) < 3:
        return []          # a slot over a line of holes: no room for a pocket
    boss = HOLE_R_CM + web               # hole centre to pocket edge
    brace = BRACE_WEB_FACTOR * web
    normals = _normals(hull_poly)
    # Start from a box round everything: a brace edge's inset can be negative (big margin),
    # putting the pocket past the hull line.
    pad = margin + 1.0
    xs = [p[0] for p in hull_poly]
    ys = [p[1] for p in hull_poly]
    core = [(min(xs) - pad, min(ys) - pad), (max(xs) + pad, min(ys) - pad),
            (max(xs) + pad, max(ys) + pad), (min(xs) - pad, max(ys) + pad)]
    count = len(hull_poly)
    for k, (n, a) in enumerate(zip(normals, hull_poly)):
        b = hull_poly[(k + 1) % count]
        inset = boss + radius if _holes_along(points, a, b) else brace + radius - margin
        core = _clip(core, n, _dot(n, a) - inset)
        if not core:
            return []
    for k, h in enumerate(hull_poly):
        bis = (normals[k - 1][0] + normals[k][0], normals[k - 1][1] + normals[k][1])
        length = math.hypot(*bis)
        if length < 1e-9:
            continue
        bis = (bis[0] / length, bis[1] / length)
        core = _clip(core, bis, _dot(bis, h) - boss - radius)
        if not core:
            return []
    core = _clean(core)
    if not core:
        return []

    # Ribs across the pocket's length, as wide as the web, so no span is over `span` long.
    longest = max(range(len(core)),
                  key=lambda k: math.hypot(core[(k + 1) % len(core)][0] - core[k][0],
                                           core[(k + 1) % len(core)][1] - core[k][1]))
    a, b = core[longest], core[(longest + 1) % len(core)]
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
    v = (-u[1], u[0])
    proj = [_dot(u, p) for p in core]
    lo, hi = min(proj), max(proj)
    pocket_len = hi - lo + 2 * radius
    cells = max(1, math.ceil((pocket_len + web) / (span + web)))
    min_cell = 2 * radius + MIN_POCKET_CELL_IN * IN_TO_CM
    while cells > 1 and (pocket_len - (cells - 1) * web) / cells < min_cell:
        cells -= 1
    cell_len = (pocket_len - (cells - 1) * web) / cells
    neg_u = (-u[0], -u[1])
    polys = []
    for i in range(cells):
        p0 = lo - radius + i * (cell_len + web)
        cell = _clip(core, u, p0 + cell_len - radius)
        cell = _clip(cell, neg_u, -(p0 + radius)) if cell else []
        polys.append(cell)

    # A hole inside the plate: trim the pocket back from it (one cut facing the hole) or put
    # a rib through it (along u, v or a diagonal) -- whichever keeps the most pocket.
    clear = boss + radius
    diag1 = (math.sqrt(0.5) * (u[0] + v[0]), math.sqrt(0.5) * (u[1] + v[1]))
    diag2 = (math.sqrt(0.5) * (u[0] - v[0]), math.sqrt(0.5) * (u[1] - v[1]))
    for h in points:
        split = []
        for cell in polys:
            cell = _clean(cell)
            if not cell:
                continue
            if _dist_to_poly(h, cell) >= clear - 1e-6:
                split.append(cell)
                continue
            options = []
            cx = sum(p[0] for p in cell) / len(cell)
            cy = sum(p[1] for p in cell) / len(cell)
            away = (h[0] - cx, h[1] - cy)
            length = math.hypot(*away)
            if length > 1e-6:
                away = (away[0] / length, away[1] / length)
                options.append([_clean(_clip(cell, away, _dot(away, h) - clear))])
            for d in (u, v, diag1, diag2):
                hd = _dot(d, h)
                options.append([_clean(_clip(cell, d, hd - clear)),
                                _clean(_clip(cell, (-d[0], -d[1]), -(hd + clear)))])
            best = max(options, key=lambda parts: sum(abs(_area(q)) for q in parts if q))
            split.extend(q for q in best if q)
        polys = split

    min_area  = MIN_POCKET_AREA_IN2 * IN_TO_CM ** 2
    min_width = MIN_POCKET_WIDTH_IN * IN_TO_CM
    return [p for p in (_clean(q) for q in polys)
            if p and _rounded_area(p, radius) >= min_area
            and _width(p) + 2 * radius >= min_width]


def _width(poly):
    """Narrowest width of convex CCW `poly` (smallest edge-to-far-vertex distance)."""
    best = math.inf
    for n, a in zip(_normals(poly), poly):
        best = min(best, max(-_dot(n, (p[0] - a[0], p[1] - a[1])) for p in poly))
    return best


def _frames(edges, flip):
    """[(world centre, unit 'out of the face' normal, picked radius)] for the picked rims,
    duplicates (two arcs of one hole) dropped. Raises GussetError if they aren't on one
    plane."""
    frames = []
    for i, edge in enumerate(edges):
        center, into, radius = _hole_frame(edge, flip)
        if center is None:
            raise GussetError(f'pick {i + 1} is not a hole edge.')
        out = into.copy()
        out.scaleBy(-1)
        if any(center.distanceTo(c) < SAME_POINT_TOL_CM for c, _, _ in frames):
            continue
        diam_in = 2 * radius / IN_TO_CM
        if not PICK_DIAM_RANGE_IN[0] <= diam_in <= PICK_DIAM_RANGE_IN[1]:
            futil.log(f'PartsGen Gusset: hole {i + 1} is O{diam_in:.3f} in -- not a 10-32 hole?')
        frames.append((center, out, radius))
    if len(frames) < 2:
        raise GussetError('pick at least two different holes.')

    c0, n0, _ = frames[0]
    for i, (c, n, _) in enumerate(frames[1:], start=2):
        if n.dotProduct(n0) < 1 - 1e-6:
            raise GussetError(f'hole {i} is not on the same face direction as hole 1. Pick the '
                              'rims on one flat face (all the holes must be on one plane).')
        if abs(c0.vectorTo(c).dotProduct(n0)) > COPLANAR_TOL_CM:
            raise GussetError(f'hole {i} is not on the same plane as hole 1. Pick every rim on '
                              'the same side (e.g. all on the outside faces of the tubes).')
    return frames


# ---------------------------------------------------------------------------
# Auto mode: two tube faces -> the hole rims to build on
# ---------------------------------------------------------------------------

def _in_context(native_edge, face):
    """`native_edge` as a proxy in `face`'s assembly context (or as is for a root body)."""
    occ = getattr(face, 'assemblyContext', None)
    return native_edge.createForAssemblyContext(occ) if occ is not None else native_edge


def _world_pt(native_pt, xf):
    p = native_pt.copy()
    p.transformBy(xf)
    return p


def _face_outline(face):
    """(world corner points of the face's outer loop, world unit direction of its longest
    straight edge = the tube's axis)."""
    native, xf = _native(face), _world_xform(face)
    corners, axis, longest = [], None, 0.0
    for loop in native.loops:
        if not loop.isOuter:
            continue
        for edge in loop.edges:
            a = _world_pt(edge.startVertex.geometry, xf)
            b = _world_pt(edge.endVertex.geometry, xf)
            corners += [a, b]
            if adsk.core.Line3D.cast(edge.geometry) is not None and a.distanceTo(b) > longest:
                longest, axis = a.distanceTo(b), a.vectorTo(b)
    if axis is not None:
        axis.normalize()
    return corners, axis


def _face_holes(face):
    """[(world centre, hole rim edge in the face's context)] for the 10-32-ish holes in the
    face (its inner loops), one per hole."""
    native = _native(face)
    holes = []
    for loop in native.loops:
        if loop.isOuter:
            continue
        for edge in loop.edges:
            proxy = _in_context(edge, face)
            centre, _ = _world_circle(proxy)
            if centre is None:
                continue
            circle = (adsk.core.Circle3D.cast(edge.geometry)
                      or adsk.core.Arc3D.cast(edge.geometry))
            diam_in = 2 * circle.radius / IN_TO_CM
            if not PICK_DIAM_RANGE_IN[0] <= diam_in <= PICK_DIAM_RANGE_IN[1]:
                continue
            if not any(centre.distanceTo(c) < SAME_POINT_TOL_CM for c, _ in holes):
                holes.append((centre, proxy))
    return holes


def _row_holes(holes, axis, normal, toward, other_poly, to2d, per_part):
    """The `per_part` holes of one straight row along `axis`, the ones nearest `other_poly`.
    The row: one with at least `per_part` holes (stray holes from other features make
    one-hole "rows"), then the one whose chosen holes are nearest the other face in total;
    a tie (a face whose rows are equally near) goes to the row nearest `toward`."""
    across = normal.crossProduct(axis)
    across.normalize()

    def offset(p):
        return (p.x * across.x + p.y * across.y + p.z * across.z)

    rows = []                       # [offset, [(centre, edge)]]
    for hole in sorted(holes, key=lambda h: offset(h[0])):
        if rows and abs(offset(hole[0]) - rows[-1][0]) < ROW_TOL_CM:
            rows[-1][1].append(hole)
        else:
            rows.append([offset(hole[0]), [hole]])
    target = offset(toward)
    longest = max(len(r[1]) for r in rows)
    need = min(per_part, longest)

    def nearest(row):
        return sorted(row, key=lambda h: _dist_to_poly(to2d(h[0]), other_poly))[:per_part]

    def score(r):
        total = sum(_dist_to_poly(to2d(h[0]), other_poly) for h in nearest(r[1]))
        return (round(total / ROW_TOL_CM), abs(r[0] - target))

    _, row = min((r for r in rows if len(r[1]) >= need), key=score)
    near = nearest(row)
    # Back in order along the tube, so the list reads as a row.
    along = lambda h: h[0].x * axis.x + h[0].y * axis.y + h[0].z * axis.z
    return sorted(near, key=along)


def auto_hole_edges(face_a, face_b, per_part: int = PER_PART_DEFAULT):
    """Hole rims for a standard gusset joining two tubes: `face_a` / `face_b` are the faces it
    lies on (one per tube, on one plane). On each face: `per_part` holes of one straight row
    along the tube -- on a face with two or more rows, the row nearer the other face's middle
    -- the ones nearest the other face. Returns face A's then face B's edges, ready for
    build_gusset(). Raises GussetError for faces it can't use."""
    if face_a is None or face_b is None:
        raise GussetError('pick a face on each of the two tubes.')
    if per_part < 1:
        raise GussetError('Holes per Part must be at least 1.')
    na = _true_face_normal(_native(face_a))
    na.transformBy(_world_xform(face_a))
    na.normalize()
    nb = _true_face_normal(_native(face_b))
    nb.transformBy(_world_xform(face_b))
    nb.normalize()
    if na.dotProduct(nb) < 1 - 1e-6:
        raise GussetError('the two faces must face the same way (e.g. both top faces).')
    corners_a, axis_a = _face_outline(face_a)
    corners_b, axis_b = _face_outline(face_b)
    if not corners_a or not corners_b or axis_a is None or axis_b is None:
        raise GussetError('pick a flat face with straight edges on each tube.')
    if abs(corners_a[0].vectorTo(corners_b[0]).dotProduct(na)) > COPLANAR_TOL_CM:
        raise GussetError('the two faces must be on one plane (e.g. the top faces of two '
                          'tubes that butt together).')

    # A 2D frame on the shared plane, to measure "nearest the other tube".
    origin, u = corners_a[0], axis_a
    v = na.crossProduct(u)
    v.normalize()

    def to2d(p):
        d = origin.vectorTo(p)
        return (d.dotProduct(u), d.dotProduct(v))

    def poly(corners):
        pts = [to2d(p) for p in corners]
        return [pts[i] for i in _hull(pts)]

    def middle(corners):
        n = len(corners)
        return adsk.core.Point3D.create(sum(p.x for p in corners) / n,
                                        sum(p.y for p in corners) / n,
                                        sum(p.z for p in corners) / n)

    poly_a, poly_b = poly(corners_a), poly(corners_b)
    picked = []
    for label, face, axis, other_poly, other_mid in (
            ('first', face_a, axis_a, poly_b, middle(corners_b)),
            ('second', face_b, axis_b, poly_a, middle(corners_a))):
        holes = _face_holes(face)
        if not holes:
            raise GussetError(f'the {label} face has no 10-32 / rivnut holes in it.')
        row = _row_holes(holes, axis, na, other_mid, other_poly, to2d, per_part)
        if len(row) < per_part:
            futil.log(f'PartsGen Gusset: the {label} face\'s hole row has only {len(row)} '
                      f'holes -- using those')
        picked += [edge for _, edge in row]
    return picked


def _plane_transform(frames):
    """World Matrix3D of the gusset's frame: origin hole 1, Z out of the face, X to hole 2."""
    c0, z, _ = frames[0]
    x = c0.vectorTo(frames[1][0])
    along = x.dotProduct(z)
    x = adsk.core.Vector3D.create(x.x - z.x * along, x.y - z.y * along, x.z - z.z * along)
    x.normalize()
    y = z.crossProduct(x)
    y.normalize()
    m = adsk.core.Matrix3D.create()
    m.setWithCoordinateSystem(c0, x, y, z)
    return m


def _to_plane(frames, xform):
    """The hole centres in the gusset's own 2D frame."""
    inv = xform.copy()
    inv.invert()
    points = []
    for c, _, _ in frames:
        p = c.copy()
        p.transformBy(inv)
        points.append((p.x, p.y))
    return points


def _p3(xy):
    return adsk.core.Point3D.create(xy[0], xy[1], 0)


def _join(sketch, a: adsk.fusion.SketchPoint, b: adsk.fusion.SketchPoint):
    """Make `a` and `b` one point: Fusion doesn't merge points drawn at the same spot."""
    if a != b:
        sketch.geometricConstraints.addCoincident(a, b)


def _fixed_points(sketch: adsk.fusion.Sketch, xys, constrain: bool):
    out = []
    for xy in xys:
        pt = sketch.sketchPoints.add(_p3(xy))
        if constrain:
            pt.isFixed = True
        out.append(pt)
    return out


def _draw_loop(sketch: adsk.fusion.Sketch, centers, poly, radius, constrain: bool):
    """A closed rounded loop: an arc of `radius` about each point of `poly` (sketch points
    `centers`), joined by tangent lines. Fully constrained when `constrain` and the centres
    are fixed: one radius dimension + equal, lines tangent to the arcs at both ends."""
    curves = sketch.sketchCurves
    gc     = sketch.geometricConstraints
    dims   = sketch.sketchDimensions
    drawn = []
    for k, (start, end) in enumerate(_rounded(poly, radius)):
        c = poly[k]
        a0 = math.atan2(start[1] - c[1], start[0] - c[0])
        a1 = math.atan2(end[1] - c[1], end[0] - c[0])
        sweep = (a1 - a0) % (2 * math.pi)
        if sweep < 1e-9:
            sweep = 2 * math.pi
        arc = curves.sketchArcs.addByCenterStartSweep(centers[k], _p3(start), sweep)
        if constrain:
            _join(sketch, arc.centerSketchPoint, centers[k])
            if drawn:
                gc.addEqual(drawn[0], arc)
            else:
                mid = a0 + sweep / 2
                dims.addRadialDimension(arc, _p3((c[0] + 1.5 * radius * math.cos(mid),
                                                  c[1] + 1.5 * radius * math.sin(mid))))
        drawn.append(arc)

    n = len(drawn)
    for k in range(n):
        a, b = drawn[k], drawn[(k + 1) % n]
        line = curves.sketchLines.addByTwoPoints(a.endSketchPoint, b.startSketchPoint)
        if constrain:
            _join(sketch, line.startSketchPoint, a.endSketchPoint)
            _join(sketch, line.endSketchPoint, b.startSketchPoint)
            gc.addTangent(line, a)
            gc.addTangent(line, b)


def _draw(sketch: adsk.fusion.Sketch, points, hull, margin, pockets, pocket_radius,
          constrain: bool):
    """Hole circles at `points`, the outline round the `hull` holes, and the pockets.
    Fully constrained when `constrain`: hole centres and pocket core corners are fixed
    points (nothing projected from the tubes)."""
    curves = sketch.sketchCurves
    gc     = sketch.geometricConstraints
    dims   = sketch.sketchDimensions

    centers = _fixed_points(sketch, points, constrain)

    holes = []
    for pt in centers:
        circle = curves.sketchCircles.addByCenterRadius(pt, HOLE_R_CM)
        if constrain:
            _join(sketch, circle.centerSketchPoint, pt)
            if holes:
                gc.addEqual(holes[0], circle)
            else:
                dims.addDiameterDimension(
                    circle, _p3((points[0][0] + HOLE_R_CM, points[0][1] + 2 * HOLE_R_CM)))
        holes.append(circle)

    _draw_loop(sketch, [centers[i] for i in hull], [points[i] for i in hull], margin,
               constrain)
    for pocket in pockets:
        _draw_loop(sketch, _fixed_points(sketch, pocket, constrain), pocket, pocket_radius,
                   constrain)


def _plate_profile(sketch: adsk.fusion.Sketch, hole_count: int):
    """The outline-with-holes(-and-pockets) profile: the one with the most loops (largest if
    tied). `hole_count` counts the pockets too."""
    best = None
    for prof in sketch.profiles:
        key = (prof.profileLoops.count, prof.areaProperties().area)
        if best is None or key > best[0]:
            best = (key, prof)
    if best is None:
        raise RuntimeError('gusset sketch has no profile')
    if best[1].profileLoops.count != hole_count + 1:
        futil.log(f'PartsGen Gusset: plate profile has {best[1].profileLoops.count} loops, '
                  f'expected {hole_count + 1} (overlapping holes?)')
    return best[1]


def _rule_named(rules, name: str):
    for i in range(rules.count):
        if rules.item(i).name == name:
            return rules.item(i)
    return None


def _sheet_metal_rule(design: adsk.fusion.Design, comp: adsk.fusion.Component,
                      thickness_cm: float):
    """A design sheet-metal rule of this thickness, made by copying a library aluminium rule
    the first time. A design with no sheet metal yet raises "smDataRoot" on any look-up in
    designSheetMetalRules; giving `comp` the library rule first sets that up (checked live)."""
    t_in = thickness_cm / IN_TO_CM
    name = RULE_NAME.format(t_in)
    lib = design.librarySheetMetalRules
    base = None
    for base_name in BASE_RULE_NAMES:
        base = _rule_named(lib, base_name)
        if base is not None:
            break
    if base is None:
        base = next((lib.item(i) for i in range(lib.count) if lib.item(i).isDefault),
                    lib.item(0))
    try:
        rule = _rule_named(design.designSheetMetalRules, name)
    except RuntimeError:
        comp.activeSheetMetalRule = base
        rule = _rule_named(design.designSheetMetalRules, name)
    if rule is None:
        rule = design.designSheetMetalRules.addByCopy(base, name)
        if rule is None:
            raise RuntimeError(f'could not create sheet metal rule "{name}"')
    rule.thickness.expression = f'{t_in:.6g} in'
    return rule


def _base_flange(design, occ, comp, profile, thickness_cm):
    """Sheet-metal Base Flange of `profile` on the +Z side. Fusion puts a base flange in the
    ACTIVE component whatever `features` collection it's added through (checked live), so the
    gusset is activated around it. Returns the feature, or None if it didn't work."""
    prev_active = design.activeOccurrence
    try:
        comp.activeSheetMetalRule = _sheet_metal_rule(design, comp, thickness_cm)
        occ.activate()
        flanges = comp.features.flangeFeatures
        flange_in = flanges.createBaseFlangeInput([profile])
        flange_in.orientation = adsk.fusion.FlangeOrientations.SideOneFlangeOrientation
        feature = flanges.add(flange_in)
        if feature is None or comp.bRepBodies.count == 0:
            if feature is not None:
                feature.deleteMe()
            return None
        return feature
    except Exception:
        futil.handle_error('PartsGen Gusset sheet metal (using a plain extrude)',
                           show_message_box=False)
        return None
    finally:
        try:
            if prev_active is not None and prev_active.isValid:
                prev_active.activate()
            else:
                design.activateRootComponent()
        except Exception:
            pass


def _extrude(comp, profile, thickness_cm):
    """Plain-solid fallback: NewBody extrude of `profile` by the thickness, +Z."""
    ext_in = comp.features.extrudeFeatures.createInput(
        profile, adsk.fusion.FeatureOperations.NewBodyFeatureOperation)
    ext_in.setDistanceExtent(False, adsk.core.ValueInput.createByReal(thickness_cm))
    return comp.features.extrudeFeatures.add(ext_in)


def _countersink_size(spec, thickness_cm):
    """(setback on the top face, depth, how far the head sits proud) in cm for a
    COUNTERSINKS (head diameter in, included angle) spec in this plate."""
    head_r = spec[0] * IN_TO_CM / 2
    tan_half = math.tan(math.radians(spec[1] / 2))
    full_depth = (head_r - HOLE_R_CM) / tan_half
    depth = min(full_depth, thickness_cm - CSK_LAND_CM)
    return depth * tan_half, depth, full_depth - depth


def _countersink(comp, thickness_cm, spec):
    """Chamfer every hole's top (+Z) rim into a countersink for a flat-head bolt (`spec` from
    COUNTERSINKS). A chamfer works on the sheet-metal body; its first distance lands on the
    top face (both checked live). Returns the top rim radius in cm."""
    setback, depth, _ = _countersink_size(spec, thickness_cm)
    rims = adsk.core.ObjectCollection.create()
    for body in comp.bRepBodies:
        for edge in body.edges:
            circle = adsk.core.Circle3D.cast(edge.geometry)
            if (circle is not None and abs(circle.radius - HOLE_R_CM) < 1e-4
                    and abs(circle.center.z - thickness_cm) < 1e-4):
                rims.add(edge)
    if rims.count == 0:
        raise RuntimeError('no gusset hole rims to countersink')
    chamfers = comp.features.chamferFeatures
    chamfer_in = chamfers.createInput2()
    chamfer_in.chamferEdgeSets.addTwoDistancesChamferEdgeSet(
        rims, adsk.core.ValueInput.createByReal(setback),
        adsk.core.ValueInput.createByReal(depth), False, False)
    chamfers.add(chamfer_in).name = 'Countersinks'
    return HOLE_R_CM + setback


def _top_rims(occ, comp, points, thickness_cm, rim_r=HOLE_R_CM):
    """The gusset's hole rims (radius `rim_r`: bigger when countersunk) on its top (+Z)
    face, in `points` order, as root-context proxies -- where the bolts go."""
    rims = [None] * len(points)
    for body in comp.bRepBodies:
        for edge in body.edges:
            circle = adsk.core.Circle3D.cast(edge.geometry)
            if circle is None or abs(circle.radius - rim_r) > 1e-4:
                continue
            c = circle.center
            if abs(c.z - thickness_cm) > 1e-4:
                continue
            for i, (x, y) in enumerate(points):
                if rims[i] is None and math.hypot(c.x - x, c.y - y) < 1e-4:
                    rims[i] = edge.createForAssemblyContext(occ)
                    break
    return [r for r in rims if r is not None]


def _picked_occurrences(edges):
    """The distinct occurrences owning the picked hole rims, in pick order (a body in the
    root component has none and is left out). Read before any timeline change."""
    occs, seen = [], set()
    for edge in edges:
        try:
            occ = edge.assemblyContext
        except Exception:
            occ = None
        if occ is None:
            continue
        key = occ.fullPathName
        if key not in seen:
            seen.add(key)
            occs.append(occ)
    return occs


def _add_joints(design, gusset_occ, targets):
    """A rigid as-built joint from the gusset to each target occurrence, at their current
    positions. Returns how many were made; failures are logged."""
    made = 0
    joints = design.rootComponent.asBuiltJoints
    for target in targets:
        try:
            if not target.isValid:
                continue
            joint_in = joints.createInput(gusset_occ, target, None)
            joint_in.setAsRigidJointMotion()
            joint = joints.add(joint_in)
            joint.name = f'{gusset_occ.component.name}_to_{target.component.name}'
            _hide_joint(joint)
            made += 1
        except Exception:
            futil.handle_error(f'PartsGen Gusset: joint to {target.name}',
                               show_message_box=False)
    return made


def _target_geometry(entity):
    """Joint geometry for a Joint Point pick: a hole rim's centre, a point / vertex, or a
    joint origin as it is. Returns (geometry for createInput, its JointGeometry frame)."""
    if isinstance(entity, adsk.fusion.JointOrigin):
        return entity, entity.geometry
    if isinstance(entity, adsk.fusion.BRepEdge):
        geo = adsk.fusion.JointGeometry.createByCurve(
            entity, adsk.fusion.JointKeyPointTypes.CenterKeyPoint)
    else:
        geo = adsk.fusion.JointGeometry.createByPoint(entity)
    return geo, geo


def _same_place(a: adsk.core.Matrix3D, b: adsk.core.Matrix3D) -> bool:
    return all(abs(x - y) < JOINT_MATCH_TOL_CM for x, y in zip(a.asArray(), b.asArray()))


def _gusset_point(sketch, xform, world_pt, constrain):
    """A fixed sketch point of the gusset AT `world_pt` (`xform` = the plate's world frame):
    the hole centre already in `sketch`, or a new fixed point. Not dropped onto the plate: a
    joint can only offset along its own axis, which may lie in the plate. A pick off the
    plate plane (e.g. a tube's origin) gets its own hidden sketch on an offset plane -- a
    fixed point off `sketch`'s plane un-fixed the whole outline (both checked live)."""
    inv = xform.copy()
    inv.invert()
    local = world_pt.copy()
    local.transformBy(inv)
    if abs(local.z) > JOINT_MATCH_TOL_CM:
        comp = sketch.parentComponent
        plane_in = comp.constructionPlanes.createInput()
        plane_in.setByOffset(comp.xYConstructionPlane,
                             adsk.core.ValueInput.createByReal(local.z))
        plane = comp.constructionPlanes.add(plane_in)
        plane.name = 'Gusset Joint'
        plane.isLightBulbOn = False
        sketch = comp.sketches.add(plane)
        sketch.name = 'Gusset Joint'
        sketch.isLightBulbOn = False
        local = adsk.core.Point3D.create(local.x, local.y, 0)
    else:
        local = adsk.core.Point3D.create(local.x, local.y, 0)
        for pt in sketch.sketchPoints:
            if pt.geometry.distanceTo(local) < JOINT_MATCH_TOL_CM:
                return pt
    pt = sketch.sketchPoints.add(local)
    if constrain:
        pt.isFixed = True
    return pt


def _solve_joint(joint, occ, placed) -> bool:
    """Set `joint`'s angle / offset so `occ` is back at `placed`. Fusion builds a point
    joint's axes from fixed directions, so they can't be predicted. Instead each value is
    MEASURED: the angle from where the X axis lands at 0 and 90 deg, the offset from where
    the origin lands at 0 and 1 cm (occ.transform2 reads the new spot as soon as a joint
    value is set; only the read straight after joints.add is stale -- checked live).
    isFlipped can't be edited on an existing joint, so the caller tries each flip."""
    p_t, x_t, y_t, z_t = placed.getAsCoordinateSystem()

    def frame():
        return occ.transform2.getAsCoordinateSystem()

    # Through full-precision expressions: setting .value rounds to the display precision
    # (0.01 deg -- enough to miss by 0.0002" across a gusset; checked live).
    def set_angle(rad):
        joint.angle.expression = f'{math.degrees(rad):.10f} deg'

    def set_offset(cm):
        joint.offset.expression = f'{cm * 10:.10f} mm'

    set_offset(0.0)
    set_angle(0.0)
    at0 = frame()[1:]
    set_angle(math.pi / 2)
    at90 = frame()[1:]
    # Measure with the gusset axis that swings a full 90 deg (square to the joint axis): an
    # axis lying ALONG the joint axis doesn't move at all (checked live, gusset facing -Y).
    k = min(range(3), key=lambda i: abs(at0[i].dotProduct(at90[i])))
    want = (x_t, y_t, z_t)[k]
    set_angle(math.atan2(want.dotProduct(at90[k]), want.dotProduct(at0[k])))
    o_a, x_a, _, z_a = frame()
    if x_a.dotProduct(x_t) < 1 - 1e-6 or z_a.dotProduct(z_t) < 1 - 1e-6:
        return False
    set_offset(1.0)
    step = o_a.vectorTo(frame()[0])
    set_offset(o_a.vectorTo(p_t).dotProduct(step) / step.dotProduct(step)
               if step.length > 1e-9 else 0.0)
    return _same_place(occ.transform2, placed)


def _in_plane_dirs(xform, target_frame):
    """The target joint frame's axes that lie in the plate, as unit 2D directions in the
    plate sketch, plus the plate's own X and Y. A vertex's frame is world-aligned (world Z
    first) and a rim's follows its face, so on a plate whose X runs diagonally (toward
    the second hole) neither matches X / Y -- the joint then can't be solved (checked live
    on a triangle gusset: every tube corner failed)."""
    inv = xform.copy()
    inv.invert()
    dirs = []
    for vec in (target_frame.primaryAxisVector, target_frame.secondaryAxisVector,
                target_frame.thirdAxisVector):
        v = vec.copy()
        v.transformBy(inv)
        if abs(v.z) < 1e-6 and math.hypot(v.x, v.y) > 1e-6:
            dirs.append((v.x / math.hypot(v.x, v.y), v.y / math.hypot(v.x, v.y)))
    dirs += [(1.0, 0.0), (0.0, 1.0)]
    out = []
    for d in dirs:                       # drop repeats (either sense: a line's flip covers it)
        if all(abs(d[0] * e[1] - d[1] * e[0]) > 1e-6 for e in out):
            out.append(d)
    return out


def _gusset_geometries(sketch, gusset_occ, point, constrain, dirs=((1.0, 0.0), (0.0, 1.0))):
    """Gusset-side joint geometries at `point`, each with a different joint axis, yielded
    as (JointGeometry, helper sketch curve or None). The joint can only spin the gusset
    about its axis, and that axis comes from the target (a point target's is a fixed world
    direction -- e.g. world Z for a gusset facing -Y, checked live), so one of these has
    to line up with it: the point itself, a small construction circle (axis = the plate
    normal), and short construction lines along `dirs` (the target's in-plate axes and the
    plate's X and Y, see _in_plane_dirs). Helpers are fully constrained (centre / start on
    the fixed point; radius dimension or fixed end)."""
    def proxy(entity):
        return entity.createForAssemblyContext(gusset_occ)

    sketch = point.parentSketch    # the plate sketch, or its own offset 'Gusset Joint' one
    yield adsk.fusion.JointGeometry.createByPoint(proxy(point)), None

    # Helpers are drawn from coordinates and joined to `point`, never drawn ON it: a curve
    # built on an existing SketchPoint shares it, and deleting an unused helper then deleted
    # the fixed point too (checked live).
    p = point.geometry
    r = HOLE_R_CM / 2

    def at(dx, dy):
        return adsk.core.Point3D.create(p.x + dx, p.y + dy, p.z)

    circle = sketch.sketchCurves.sketchCircles.addByCenterRadius(at(0, 0), r)
    circle.isConstruction = True
    if constrain:
        _join(sketch, circle.centerSketchPoint, point)
        sketch.sketchDimensions.addRadialDimension(circle, at(2 * r, 2 * r))
    yield adsk.fusion.JointGeometry.createByCurve(
        proxy(circle), adsk.fusion.JointKeyPointTypes.CenterKeyPoint), circle

    for dx, dy in dirs:
        line = sketch.sketchCurves.sketchLines.addByTwoPoints(
            at(0, 0), at(dx * HOLE_R_CM, dy * HOLE_R_CM))
        line.isConstruction = True
        if constrain:
            _join(sketch, line.startSketchPoint, point)
            line.endSketchPoint.isFixed = True
        yield adsk.fusion.JointGeometry.createByCurve(
            proxy(line), adsk.fusion.JointKeyPointTypes.StartKeyPoint), line


def _add_point_joint(design, gusset_occ, sketch, xform, target, constrain) -> bool:
    """A rigid joint from a fixed gusset sketch point to `target` (see JOINT_POINT), solved
    so the gusset stays where it was built: each gusset-side geometry from
    _gusset_geometries is tried, unflipped and flipped (isFlipped can't be edited later),
    until _solve_joint puts the gusset back. False (nothing left behind) if none does."""
    placed = gusset_occ.transform2.copy()
    target_geo, target_frame = _target_geometry(target)
    point = _gusset_point(sketch, xform, target_frame.origin, constrain)

    joints = design.rootComponent.joints
    dirs = _in_plane_dirs(xform, target_frame)
    for gusset_geo, helper in _gusset_geometries(sketch, gusset_occ, point, constrain, dirs):
        for flip in (False, True):
            joint_in = joints.createInput(gusset_geo, target_geo)
            joint_in.setAsRigidJointMotion()
            joint_in.isFlipped = flip
            joint = joints.add(joint_in)
            try:
                solved = _solve_joint(joint, gusset_occ, placed)
            except Exception:
                futil.handle_error('PartsGen Gusset: solving the point joint',
                                   show_message_box=False)
                solved = False
            if solved:
                joint.name = f'{gusset_occ.component.name}_joint'
                _hide_joint(joint)
                return True
            joint.deleteMe()
            gusset_occ.transform2 = placed
        if helper is not None:
            helper.deleteMe()
    joint_sketch = point.parentSketch
    if joint_sketch != sketch:                 # its own offset sketch: nothing to keep
        plane = joint_sketch.referencePlane
        joint_sketch.deleteMe()
        plane.deleteMe()
    return False


def _report(info, hull_poly, margin_cm, hole_count, pockets, pocket_radius, thickness_cm):
    """Fill `info` with the plate's estimated weight (from the 2D areas), what the pockets
    save, and a plasma note when the holes are small for the plate."""
    if info is None:
        return
    to_in2 = 1 / IN_TO_CM ** 2
    outline = _rounded_area(hull_poly, margin_cm) if len(hull_poly) >= 3 else (
        _perimeter(hull_poly) * margin_cm + math.pi * margin_cm ** 2)
    solid = (outline - hole_count * math.pi * HOLE_R_CM ** 2) * to_in2
    removed = sum(_rounded_area(p, pocket_radius) for p in pockets) * to_in2
    t_in = thickness_cm / IN_TO_CM
    solid_lb = solid * t_in * AL_DENSITY_LB_IN3
    weight_lb = (solid - removed) * t_in * AL_DENSITY_LB_IN3
    text = f'{weight_lb:.3f} lb'
    if pockets:
        text += (f' ({len(pockets)} pocket{"s" if len(pockets) > 1 else ""}, '
                 f'{100 * (1 - weight_lb / solid_lb):.0f}% lighter)')
    if HOLE_DIAM_IN < PLASMA_MIN_HOLE_RATIO * t_in:
        text += ' -- holes are small for this plate on a plasma: cut undersize and drill 13/64"'
    info.update(text=text, weight_lb=weight_lb, solid_lb=solid_lb, pockets=len(pockets))


def _add_bolts(occ, comp, points, thickness_cm, rim_r, bolt, washer, bolt_offset, gusset_id):
    """A `bolt` (+ washer) down through every gusset hole, each tagged with the gusset's id
    so a rebuild can find (and replace) them."""
    rims = _top_rims(occ, comp, points, thickness_cm, rim_r)
    washer_name = HARDWARE_PARTS[bolt].get('washer') if washer else None
    bolt_occs = []
    add_hardware_to_edges(bolt, rims, washer_name=washer_name, offset_cm=bolt_offset,
                          group=False, added_occs=bolt_occs)
    for bolt_occ in bolt_occs:
        bolt_occ.attributes.add(ATTR_GROUP, ATTR_GUSSET_BOLT_OF, gusset_id)
    return bolt_occs


def _warn(message: str):
    """A popup for a dialog build; only a log line during an automatic update (a modal
    popup from a commandTerminated handler would stop the user mid-edit)."""
    if _sync_running:
        futil.log(message)
    else:
        futil.popup_error(message)


def build_gusset(edges, thickness_cm: float, margin_cm: float, flip: bool = False,
                 constrain: bool = True, name: str = '', bolt: str = None,
                 washer: bool = False, lighten=None, info: dict = None,
                 joint: str = JOINT_POINT, joint_point=None, countersink=None,
                 standoff_cm: float = 0.0, rivnuts: bool = False, live: bool = False,
                 existing_occ=None, gusset_id: str = None):
    """Build a gusset over the hole rims `edges` and return its root-context occurrence.
    `bolt` (a hardware_gen bolt name) adds one through each gusset hole. `lighten` =
    (web, pocket corner radius, max pocket length) in cm cuts pockets (None = solid plate).
    `info`, if given, gets 'text' (weight summary for the dialog), 'weight_lb',
    'solid_lb' and 'pockets'. `joint` is one of JOINT_CHOICES (None = no joint);
    JOINT_POINT joints to `joint_point` (a hole rim, point, vertex or joint origin; None =
    the first picked hole). `countersink` = a COUNTERSINKS spec to countersink the holes'
    top side (None = take it from `bolt`, so a flat-head bolt always gets one).
    `standoff_cm` lifts the gusset off the picked face (e.g. RIVNUT_FLANGE_IN for rivnuts);
    `rivnuts` inserts a RIVNUT in every picked hole, jointed to its part.
    `live` tags it to be rebuilt when its holes move (see sync_live_gussets);
    `existing_occ` / `gusset_id` are that rebuild's: build into this (emptied) occurrence,
    keep the id, and leave the timeline grouping to the caller.
    Raises GussetError for bad picks/settings."""
    # Tokens first, like every pick: a live selection can go stale after a timeline change.
    hole_tokens = [_token(e) for e in edges]
    joint_token = _token(joint_point) if joint_point is not None else ''
    picked_occs = _picked_occurrences(edges)
    joint_target = joint_point if joint_point is not None else (edges[0] if edges else None)
    target_occs = _picked_occurrences([joint_target]) if joint_target is not None else []
    if thickness_cm <= 0:
        raise GussetError('the thickness must be more than 0.')
    if margin_cm < HOLE_R_CM + MIN_EDGE_WALL_CM:
        raise GussetError(f'the Edge Margin must be at least '
                          f'{(HOLE_R_CM + MIN_EDGE_WALL_CM) / IN_TO_CM:.3f} in.')
    if lighten is not None:
        web, pocket_radius, span = lighten
        if web <= 0 or pocket_radius <= 0 or span <= 2 * pocket_radius:
            raise GussetError('Web Width and Pocket Corner Radius must be more than 0, and Max '
                              'Pocket Length more than twice the corner radius.')
    if countersink is None:
        countersink = COUNTERSINKS.get(bolt)
    if countersink is not None:
        setback, _, proud = _countersink_size(countersink, thickness_cm)
        csk_r = HOLE_R_CM + setback
        if margin_cm < csk_r + MIN_EDGE_WALL_CM:
            raise GussetError(f'countersunk holes need an Edge Margin of at least '
                              f'{(csk_r + MIN_EDGE_WALL_CM) / IN_TO_CM:.3f} in.')
        if lighten is not None and HOLE_R_CM + lighten[0] < csk_r + MIN_EDGE_WALL_CM:
            raise GussetError(f'countersunk holes need a Web Width of at least '
                              f'{(csk_r + MIN_EDGE_WALL_CM - HOLE_R_CM) / IN_TO_CM:.3f} in.')
    frames = _frames(edges, flip)
    xform  = _plane_transform(frames)
    if standoff_cm:
        # Straight out of the face (the frame's Z), so the 2D hole layout is unchanged.
        origin, x_ax, y_ax, z_ax = xform.getAsCoordinateSystem()
        lift = z_ax.copy()
        lift.scaleBy(standoff_cm)
        origin.translateBy(lift)
        xform.setWithCoordinateSystem(origin, x_ax, y_ax, z_ax)
    points = _to_plane(frames, xform)
    hull   = _hull(points)
    hull_poly = [points[i] for i in hull]
    pockets, pocket_radius = [], 0.0
    if lighten is not None:
        web, pocket_radius, span = lighten
        pockets = _pockets(points, hull_poly, margin_cm, web, pocket_radius, span)
    _report(info, hull_poly, margin_cm, len(points), pockets, pocket_radius, thickness_cm)
    if info is not None and countersink is not None:
        info['text'] += ' -- countersunk for flat heads'
        if proud > 1e-6:
            info['text'] += (f' (plate too thin for flush heads: they sit '
                             f'{proud / IN_TO_CM:.3f} in proud)')

    design = adsk.fusion.Design.cast(app.activeProduct)
    start_marker = design.timeline.markerPosition
    t_in = thickness_cm / IN_TO_CM
    if existing_occ is not None:
        occ = existing_occ
        occ.transform2 = xform          # a root-context proxy's transform2 is world space
    else:
        occ = futil.add_occurrence_in_active(design, xform)
    comp = occ.component
    gusset_id = gusset_id or uuid.uuid4().hex
    try:
        if existing_occ is None:
            comp.name = name or f'Gusset_{len(points)}H_T{t_in:.4g}in'

        sketch = comp.sketches.add(comp.xYConstructionPlane)
        sketch.name = 'Gusset'
        sketch.isComputeDeferred = True
        _draw(sketch, points, hull, margin_cm, pockets, pocket_radius, constrain)
        sketch.isComputeDeferred = False
        if constrain and not sketch.isFullyConstrained:
            futil.log('PartsGen Gusset: sketch is not fully constrained')
        profile = _plate_profile(sketch, len(points) + len(pockets))

        sheet_metal = _base_flange(design, occ, comp, profile, thickness_cm) is not None
        if not sheet_metal:
            _extrude(comp, profile, thickness_cm)
        sketch.isLightBulbOn = False
        rim_r, bolt_offset = HOLE_R_CM, 0.0
        if countersink is not None:
            try:
                rim_r = _countersink(comp, thickness_cm, countersink)
                bolt_offset = proud
            except Exception:
                futil.handle_error('PartsGen Gusset: countersinks (holes left plain)',
                                   show_message_box=False)

        attrs = comp.attributes
        attrs.add(ATTR_GROUP, ATTR_GUSSET_THICK,  f'{t_in:.6g}')
        attrs.add(ATTR_GROUP, ATTR_GUSSET_MARGIN, f'{margin_cm / IN_TO_CM:.6g}')
        attrs.add(ATTR_GROUP, ATTR_GUSSET_HOLES,  str(len(points)))
        attrs.add(ATTR_GROUP, ATTR_GUSSET_LIGHTEN,
                  ','.join(f'{x / IN_TO_CM:.6g}' for x in lighten) if lighten else '')
        old_live = attrs.itemByName(ATTR_GROUP, ATTR_GUSSET_LIVE)
        if live and all(hole_tokens):
            attrs.add(ATTR_GROUP, ATTR_GUSSET_LIVE, json.dumps({
                'id': gusset_id,
                'holes': hole_tokens,
                'joint_point': joint_token,
                # Hole centres in the gusset's own frame: they only change when the holes
                # move relative to the gusset, not when the whole part (and the jointed
                # gusset with it) moves.
                'local': [[x, y, -standoff_cm] for x, y in points],
                'settings': dict(thickness_cm=thickness_cm, margin_cm=margin_cm, flip=flip,
                                 lighten=list(lighten) if lighten else None, bolt=bolt,
                                 washer=washer, joint=joint, standoff_cm=standoff_cm,
                                 countersink=list(countersink) if countersink else None),
            }))
        elif old_live is not None:
            old_live.deleteMe()
        if live and not all(hole_tokens):
            futil.log('PartsGen Gusset: a picked hole has no entity token, so this gusset '
                      'will not update with the model')
    except Exception:
        if existing_occ is None:
            try:
                occ.deleteMe()
            except Exception:
                pass
        raise

    group_name = comp.name
    if joint == JOINT_POINT and joint_target is not None:
        try:
            ok = _add_point_joint(design, occ, sketch, xform, joint_target, constrain)
        except Exception:
            futil.handle_error('PartsGen Gusset: point joint', show_message_box=False)
            ok = False
        if not ok:
            # Still lock it down: as built, to the part the joint point is on.
            fallback = target_occs or picked_occs[:1]
            made = _add_joints(design, occ, fallback) if fallback else 0
            _warn('Parts Gen Gusset: the gusset was built, but the parametric joint '
                              'to the Joint Point could not be solved'
                              + (', so it is jointed as built instead.' if made else '.'))
    elif joint in (JOINT_FIRST, JOINT_ALL):
        targets = picked_occs[:1] if joint == JOINT_FIRST else picked_occs
        if not targets:
            futil.log('PartsGen Gusset: the picked holes are on root bodies (not in a '
                      'component), so there is nothing to joint the gusset to')
        elif _add_joints(design, occ, targets) < len(targets):
            _warn('Parts Gen Gusset: the gusset was built but not every joint could '
                              'be added. See the Text Command window for details.')
    if rivnuts:
        # One per hole (a hole picked by both of its arcs counts once), on the picked side.
        holes = []
        for edge in edges:
            centre = _hole_frame(edge, flip)[0]
            if centre is not None and not any(centre.distanceTo(c) < SAME_POINT_TOL_CM
                                              for c, _ in holes):
                holes.append((centre, edge))
        added = add_hardware_to_edges(RIVNUT, [e for _, e in holes], flip=flip, group=False)
        if added < len(holes):
            futil.log(f'PartsGen Gusset: only {added} of {len(holes)} rivnuts were added')
        group_name += '+rivnuts'
    if bolt and existing_occ is None:     # a rebuild adds them itself, at the timeline's end
        _add_bolts(occ, comp, points, thickness_cm, rim_r, bolt, washer, bolt_offset,
                   gusset_id)
        group_name += '+bolts'
    if existing_occ is None:
        futil.group_timeline_features(design, start_marker, group_name)
    futil.log(f'PartsGen: gusset over {len(points)} holes, {len(pockets)} pockets, '
              f'{t_in:.4g} in, {"sheet metal" if sheet_metal else "plain extrude"}')
    return occ


# ===========================================================================
# Update with Model: rebuild a live gusset in place when its holes move
# ===========================================================================

_sync_handlers: list = []      # keeps the commandTerminated handler alive
_sync_running = False


def _token(entity) -> str:
    try:
        return entity.entityToken
    except Exception:
        return ''


def _resolve(design, token):
    """The entity a stored token names (as the same proxy it was taken from), or None."""
    if not token:
        return None
    try:
        found = design.findEntityByToken(token)
        return found[0] if found else None
    except Exception:
        return None


def register_gusset_sync():
    """Hook commandTerminated so live gussets follow their holes after any edit."""
    if _sync_handlers:
        return
    try:
        futil.add_handler(app.userInterface.commandTerminated, _on_command_terminated,
                          local_handlers=_sync_handlers)
    except Exception:
        futil.handle_error('PartsGen register_gusset_sync', show_message_box=False)


def unregister_gusset_sync():
    _sync_handlers.clear()


def _on_command_terminated(args: adsk.core.ApplicationCommandEventArgs):
    global _sync_running
    if _sync_running:
        return                         # a command fired by the sync's own edits
    from .belt_gen import should_run_part_sync   # same guards: not mid-sketch, not cancelled
    try:
        design = adsk.fusion.Design.cast(app.activeProduct)
        if not should_run_part_sync(args, design):
            return
        _sync_running = True
        sync_live_gussets(design)
    except Exception:
        futil.handle_error('PartsGen Gusset sync', show_message_box=False)
    finally:
        _sync_running = False


def _live_gussets(design):
    """[(root-context occurrence, live data dict)] for every gusset made with Update with
    Model on."""
    out = []
    for attr in design.findAttributes(ATTR_GROUP, ATTR_GUSSET_LIVE):
        comp = adsk.fusion.Component.cast(attr.parent)
        if comp is None:
            continue
        try:
            data = json.loads(attr.value)
            occs = design.rootComponent.allOccurrencesByComponent(comp)
        except Exception:
            continue
        if occs.count:
            out.append((occs.item(0), data))
    return out


def _moved(occ, edges, data) -> bool:
    """Whether the picked holes moved relative to the gusset since it was built."""
    frames = _frames(edges, data['settings']['flip'])
    if len(frames) != len(data['local']):
        return True
    inv = occ.transform2.copy()
    inv.invert()
    for (c, _, _), (x, y, z) in zip(frames, data['local']):
        p = c.copy()
        p.transformBy(inv)
        if p.distanceTo(adsk.core.Point3D.create(x, y, z)) > UPDATE_TOL_CM:
            return True
    return False


def sync_live_gussets(design) -> int:
    """Rebuild every live gusset whose holes moved. Returns how many were rebuilt."""
    rebuilt = 0
    timeline = design.timeline
    if timeline.markerPosition < timeline.count:
        return 0                       # rolled back: not now, a rebuild would land mid-history
    for occ, data in _live_gussets(design):
        name = occ.component.name
        edges = [_resolve(design, t) for t in data.get('holes', [])]
        if not edges or any(e is None for e in edges):
            futil.log(f'PartsGen Gusset: {name} -- a picked hole is gone, so it was not updated')
            continue
        try:
            if not _moved(occ, edges, data):
                continue
            rebuild_gusset(design, occ, data)
            rebuilt += 1
            futil.log(f'PartsGen Gusset: {name} updated to follow its holes')
        except Exception:
            futil.handle_error(f'PartsGen Gusset: updating {name}', show_message_box=False)
    return rebuilt


def _timeline_object(entity):
    """Its timeline item. A proxy's (e.g. a bolt in the Hardware folder) has no index, so
    the native object's is used."""
    try:
        native = getattr(entity, 'nativeObject', None)
        return (native or entity).timelineObject
    except Exception:
        return None


def rebuild_gusset(design, occ, data):
    """Rebuild a live gusset in place: its sketches, planes, features, joints and its own
    bolts are deleted, the timeline is rolled back to where they were, and build_gusset
    redraws into the SAME occurrence (anything jointed to the component keeps it), then the
    timeline group is redone and rolled forward. Its rivnuts are left alone: they are
    jointed to the picked holes and follow them by themselves."""
    timeline = design.timeline
    comp = occ.component
    root = design.rootComponent
    gid = data['id']

    bolts = []
    for attr in design.findAttributes(ATTR_GROUP, ATTR_GUSSET_BOLT_OF):
        if attr.value == gid:
            bolt = adsk.fusion.Occurrence.cast(attr.parent)
            if bolt is not None:
                bolts.append(bolt)

    def involves(joint):
        for side in ('occurrenceOne', 'occurrenceTwo'):
            try:
                o = getattr(joint, side)
                if o is not None and (o.fullPathName == occ.fullPathName
                                      or any(o.fullPathName == b.fullPathName for b in bolts)):
                    return True
            except Exception:
                pass
        return False

    items = []
    for coll in (comp.sketches, comp.constructionPlanes):
        items.extend(coll)
    items.extend(comp.features.item(i) for i in range(comp.features.count))
    items.extend(j for j in root.joints if involves(j))
    items.extend(j for j in root.asBuiltJoints if involves(j))
    items.extend(bolts)
    groups = []
    for obj in (_timeline_object(e) for e in items):
        group = obj.parentGroup if obj is not None else None
        if group is not None and all(group != g for g in groups):
            groups.append(group)
    for group in groups:                     # a collapsed group hides its items
        group.isCollapsed = False
    group = groups[0] if groups else None    # the plate's (its sketch comes first)
    group_name = group.name if group is not None else comp.name
    group_name = group_name.replace('+bolts', '')  # bolts get their own group now

    # Positions by scanning the timeline: TimelineObject.index fails for an occurrence made
    # inside another component (a bolt in the Hardware folder, the gusset's own occurrence),
    # and a bolt's insert row doesn't carry the bolt's token, so those match by name.
    tokens = {_token(getattr(e, 'nativeObject', None) or e) for e in items} - {''}
    bolt_keys = {(b.name, b.component.name) for b in bolts}
    deleting, kept = [], []                  # kept: the rest of its group (occurrence, rivnuts)
    for i in range(timeline.count):
        item = timeline.item(i)
        if item.isGroup:
            continue
        entity = item.entity
        bolt_occ = adsk.fusion.Occurrence.cast(entity)
        if _token(entity) in tokens or (bolt_occ is not None and
                                        (bolt_occ.name, bolt_occ.component.name) in bolt_keys):
            deleting.append(i)
        elif group is not None and item.parentGroup is not None and item.parentGroup == group:
            kept.append(i)
    if not deleting:
        raise RuntimeError('could not find the gusset\'s timeline items')
    start = min(deleting)
    # The group itself is kept (its occurrence row stays in it): TimelineGroup.deleteMe(False)
    # leaves an empty ghost group in timelineGroups, and the rebuilt items land inside it.
    for i in sorted(deleting, reverse=True):
        timeline.item(i).entity.deleteMe()
    kept = [i - sum(1 for d in deleting if d < i) for i in kept]

    timeline.markerPosition = start
    # Re-resolve after the roll back: the picks are earlier in the timeline.
    edges = [_resolve(design, t) for t in data['holes']]
    joint_point = _resolve(design, data.get('joint_point', ''))
    s = data['settings']
    build_gusset(edges, s['thickness_cm'], s['margin_cm'], flip=s['flip'], constrain=True,
                 name=comp.name, bolt=s['bolt'], washer=s['washer'],
                 lighten=tuple(s['lighten']) if s['lighten'] else None, joint=s['joint'],
                 joint_point=joint_point,
                 countersink=tuple(s['countersink']) if s['countersink'] else None,
                 standoff_cm=s['standoff_cm'], rivnuts=False, live=True,
                 existing_occ=occ, gusset_id=gid)
    end = timeline.markerPosition - 1
    timeline.moveToEnd()
    added = end - start + 1                  # the rebuilt items went in at `start`
    kept = [i + added if i >= start else i for i in kept]
    first, last = min([start] + kept), max([end] + kept)
    outside = [i for i in range(start, end + 1) if timeline.item(i).parentGroup is None]
    if outside:
        futil.log(f'PartsGen Gusset: rebuilt timeline items {outside} landed outside its group')
    if group is not None and group.isValid and group.count:
        group.name = group_name
        group.isCollapsed = True
    elif last > first:
        new_group = timeline.timelineGroups.add(first, last)
        new_group.name = group_name
        new_group.isCollapsed = True

    if s['bolt']:
        # At the end: rolled back, the Hardware folder may not exist yet (a second one would
        # be made), and the bolts only need the rebuilt plate.
        live = json.loads(comp.attributes.itemByName(ATTR_GROUP, ATTR_GUSSET_LIVE).value)
        points = [(x, y) for x, y, _ in live['local']]
        rim_r, offset = HOLE_R_CM, 0.0
        if s['countersink']:
            setback, _, offset = _countersink_size(s['countersink'], s['thickness_cm'])
            rim_r = HOLE_R_CM + setback
        bolt_start = timeline.markerPosition
        _add_bolts(occ, comp, points, s['thickness_cm'], rim_r, s['bolt'], s['washer'],
                   offset, gid)
        futil.group_timeline_features(design, bolt_start, f'{comp.name} bolts')

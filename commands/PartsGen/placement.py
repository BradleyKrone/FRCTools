"""Where Parts Gen builds a part that has no reference pick (the dialog's Move triad).

entry.py sets the triad's transform around a build; each generator creates its *top-level*
occurrence with `origin_transform()` instead of an identity matrix (children inside a group
stay at identity relative to it). Creating the occurrence at the transform is what makes the
position stick: moving it afterwards (occurrence.transform2) is an uncaptured position that
the next timeline compute throws away, and Design.snapshots.add() can't capture it from
inside a command (verified live -- see LESSONS_LEARNED.md).
"""
import adsk.core

_origin_xform = None


def origin_transform() -> adsk.core.Matrix3D:
    """A fresh copy of the current placement transform (identity when none is set)."""
    return _origin_xform.copy() if _origin_xform is not None else adsk.core.Matrix3D.create()


def set_origin_transform(xform):
    """Set (or clear, with None) the transform the next build places its part at."""
    global _origin_xform
    _origin_xform = xform.copy() if xform is not None else None

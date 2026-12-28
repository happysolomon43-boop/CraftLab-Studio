"""The one kind of non-rendering object a published actor may carry.

Hair grows from a scalp patch and hair cards borrow normals from a proxy shell.
Neither renders, but removing either breaks the groom. A helper is accepted only
when it is tagged by the builder *and* a rendered sibling actually reads it.
"""

HELPER_TAG = 'studio_hidden_helper'


def _reads(user, helper):
    if user.type == 'CURVES' and getattr(user.data, 'surface', None) == helper:
        return True
    return any((m.type == 'SURFACE_DEFORM' and m.target == helper) or
               (m.type == 'DATA_TRANSFER' and m.object == helper) for m in user.modifiers)


def is_bound_helper(helper, members, kind):
    """True when ``helper`` may stay hidden in a publication of ``kind``."""
    if kind != 'articulated_rig' or not helper.get(HELPER_TAG):
        return False
    return any(other is not helper and not other.hide_render and _reads(other, helper) for other in members)

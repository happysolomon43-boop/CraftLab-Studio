"""P08: the narrow hidden-helper rule for published actors."""
import unittest
from types import SimpleNamespace as N

from visual_asset_engine.construction.hidden_helpers import HELPER_TAG, is_bound_helper


class Ob(dict):
    def __init__(self, type='MESH', hidden=False, modifiers=(), surface=None, **tags):
        super().__init__(tags)
        self.type, self.hide_render, self.modifiers = type, hidden, list(modifiers)
        self.data = N(surface=surface)


def helper():
    return Ob(hidden=True, **{HELPER_TAG: True})


class HiddenHelpers(unittest.TestCase):
    def test_scalp_read_by_groom_curves(self):
        scalp = helper()
        self.assertTrue(is_bound_helper(scalp, [scalp, Ob('CURVES', surface=scalp)], 'articulated_rig'))

    def test_scalp_and_proxy_read_by_modifiers(self):
        scalp, proxy = helper(), helper()
        card = Ob(modifiers=[N(type='DATA_TRANSFER', object=proxy), N(type='SURFACE_DEFORM', target=scalp)])
        for h in (scalp, proxy):
            self.assertTrue(is_bound_helper(h, [scalp, proxy, card], 'articulated_rig'))

    def test_unused_untagged_or_wrong_kind_stay_refused(self):
        scalp, plain = helper(), Ob(hidden=True)
        groom = Ob('CURVES', surface=scalp)
        self.assertFalse(is_bound_helper(scalp, [scalp], 'articulated_rig'))
        self.assertFalse(is_bound_helper(scalp, [scalp, groom], 'prop'))
        self.assertFalse(is_bound_helper(plain, [plain, Ob('CURVES', surface=plain)], 'articulated_rig'))

    def test_a_hidden_reader_does_not_justify_a_helper(self):
        scalp = helper()
        self.assertFalse(is_bound_helper(scalp, [scalp, Ob('CURVES', hidden=True, surface=scalp)], 'articulated_rig'))


if __name__ == '__main__':
    unittest.main()

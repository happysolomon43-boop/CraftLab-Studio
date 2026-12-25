"""Scope matching, source-time evidence and equal character review coverage."""
import math
import unittest

from production_engine import tool_selection as selection


def stage():
    frames = []
    for i in range(16):
        frames.append({'cut': int(i >= 8),
                       'actors': {'lead': {'vis': True, 'loc': [0, 0, 0], 'yaw': 0},
                                  'visitor': {'vis': i < 12, 'loc': [i/4, 0, 0], 'yaw': i*.14},
                                  'extra': {'vis': i in (7, 8), 'loc': [0, 0, 0], 'yaw': 0}}})
    return {'fps': 24, 'frames': frames,
            'actors': {'lead': 'asset_a', 'visitor': 'asset_b', 'extra': 'asset_c'},
            'props': [{'kind': 'turkey', 'style': 'dog', 'name': 'pet', 'vis': [[0, False], [.25, True], [.5, False]],
                       'path': [[0, 0, 0], [.35, 2, 0]]}]}


class SelectionTests(unittest.TestCase):
    def test_source_fidelity_is_a_requirement_not_a_cost_preference(self):
        facts = ['known_step_or_gesture', 'reviewed_landmarks', 'placed_character']
        self.assertEqual(selection.match('motion', facts)['selected'], 'native action')
        result = selection.match('motion', facts, capability='source_matched_motion')
        self.assertEqual(result['selected'], 'apply-motion')
        self.assertEqual(result['candidates'][0]['status'], 'outside_required_capability')

    def test_missing_prerequisites_remain_visible(self):
        result = selection.match('contact', ['reviewed_targets'], capability='evaluated_contact')
        self.assertIsNone(result['selected'])
        self.assertEqual(result['status'], 'needs_evidence')
        self.assertIn('reviewed_anchors', result['candidates'][1]['missing'])
        with self.assertRaises(ValueError):
            selection.match('contact', ['invented'])

    def test_rotation_wrap_is_not_a_motion_discontinuity(self):
        a = {'yaw': math.radians(179), 'loc': [0, 0, 0]}
        b = {'yaw': math.radians(-179), 'loc': [0, 0, 0]}
        self.assertFalse(selection._motion(a, b, 24))
        b['yaw'] = math.radians(-155)
        self.assertTrue(selection._motion(a, b, 24))

    def test_character_and_creature_obligations_include_short_roles(self):
        rows, windows = selection.inspect_segment(stage(), {'place': {'lead': [], 'visitor': []}}, 0, 100)
        by_name = {r['subject']: r for r in rows}
        self.assertEqual(set(by_name), {'actor:lead', 'actor:visitor', 'actor:extra', 'creature:0:pet'})
        self.assertTrue(all(r['checks'] == rows[0]['checks'] for r in rows))
        self.assertEqual([(x['start_frame'], x['end_frame']) for x in by_name['creature:0:pet']['intervals']], [(106,108),(108,112)])
        self.assertEqual(len(by_name['actor:extra']['intervals']), 2)
        self.assertTrue(all(w['end_frame'] <= 108 or w['start_frame'] >= 108 for w in windows))
        self.assertTrue(any('body_motion' in w['reasons'] for w in windows))

    def test_motion_budget_reports_every_unrendered_candidate(self):
        b = stage()
        b['contact_craft'] = {'actors': {'visitor': {'contacts': [{'samples': [{'frame': 5, 'weight': 1}]}]}}}
        _, windows = selection.inspect_segment(b, {}, 2, 80)
        selected = selection.allocate(windows, 7)
        self.assertLessEqual(sum(x['end'] - x['start'] for x in selected), 7)
        self.assertTrue(selected)
        self.assertIn('evaluated_contact', selected[0]['reasons'])
        self.assertTrue(any(w['disposition'] == 'budget_deferred' for w in windows))

    def test_static_subject_needs_appearance_without_motion(self):
        b = stage()
        b['props'] = []
        for fr in b['frames']:
            fr['actors'] = {'lead': fr['actors']['lead']}
        b['actors'] = {'lead': 'asset_a'}
        rows, windows = selection.inspect_segment(b, {}, 0, 0)
        self.assertEqual(windows, [])
        self.assertTrue(all('static_appearance' in x['reasons'] for x in rows[0]['intervals']))

    def test_shared_still_budget_reuses_existing_motion_evidence(self):
        rows, _ = selection.inspect_segment(stage(), {}, 0, 0)
        ledger = [{'beat': 0, 'subjects': rows}]
        chosen = list(selection.appearance_choices(ledger, [{'beat':0,'start_frame':0,'end_frame':8}], 1))
        self.assertEqual(len(chosen), 1)
        self.assertGreaterEqual(chosen[0][1], 8)
        self.assertGreater(len(chosen[0][2]), 1)

    def test_missing_review_for_brief_character_rejected(self):
        rows, _ = selection.inspect_segment(stage(), {}, 0, 0)
        report = {'beats':[{'beat':0,'subjects':rows}]}
        review = selection.review_rows(report)
        for row in review:
            row['disposition'] = 'staging_reviewed'
            row['observations'] = {k: 'Actual fixture observation' for k in row['observations']}
        selection.validate_reviews(report, review, rendered=False)
        with self.assertRaisesRegex(ValueError, 'every staged'):
            selection.validate_reviews(report, review[1:], rendered=False)
        with self.assertRaisesRegex(ValueError, 'Resolve'):
            selection.validate_reviews(report, review, rendered=True)


if __name__ == '__main__':
    unittest.main()

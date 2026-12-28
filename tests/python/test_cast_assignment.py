import copy
import unittest
from h3_continuity import story_bible


def cast_timeline():
    return {'version': 1, 'prompt': '<Subject 7> is a shared character.', 'bible': {'entities': [
        {'id': 'e1', 'name': 'Mara', 'kind': 'character', 'description': 'Mara in a blue coat', 'pictures': ['image17'],
         'looks': [{'from': 'b', 'description': 'Mara in a red coat'}]}]}, 'boxes': [
        {'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': ''},
        {'id': 'b', 'frames': 96, 'exact': True, 'seed': 2, 'cut': True,
         'prompt': 'integrated_multimodal_description:\n[Shot 1] <Subject 2> waits.\n\noverall_soundscape: Rain.',
         'schedule': {'entities': ['e1'], 'place': None}}]}


class CastAssignmentTest(unittest.TestCase):
    def test_active_look_next_number_and_atomic_input(self):
        doc = cast_timeline()
        before = copy.deepcopy(doc)
        result = story_bible.handle({'action': 'assign', 'timeline': doc, 'box': 'b', 'entity': 'e1'})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['subject'], '<Subject 8>')
        self.assertIn('red coat', result['prompts']['b'])
        self.assertIn('@image17', result['prompts']['b'])
        self.assertIn('[Shot 1] <Subject 2> waits.', result['prompts']['b'])
        self.assertTrue(result['prompts']['b'].endswith('overall_soundscape: Rain.'))
        self.assertEqual(result['casts']['b'], {'<Subject 8>': 'e1'})
        self.assertEqual(result['schedules']['b'], {'entities': ['e1'], 'place': None})
        self.assertEqual(doc, before)

    def test_duplicate_is_noop_and_preserves_manual_definition(self):
        doc = cast_timeline()
        doc['boxes'][1].update(cast={'<Subject 3>': 'e1'}, prompt='subject_definitions:\n<Subject 3> is my custom coat.')
        result = story_bible.handle({'action': 'assign', 'timeline': doc, 'box': 'b', 'entity': 'e1'})
        self.assertTrue(result['ok'], result)
        self.assertFalse(result['changed'])
        self.assertEqual(result['prompts'], {})
        self.assertEqual(result['subject'], '<Subject 3>')

    def test_picture_only_identity_and_empty_identity_error(self):
        for pictures, ok in [(['image17'], True), ([], False)]:
            doc = cast_timeline()
            doc['bible']['entities'][0].update(description='', looks=[], pictures=pictures)
            result = story_bible.handle({'action': 'assign', 'timeline': doc, 'box': 'a', 'entity': 'e1'})
            self.assertEqual(result['ok'], ok, result)
            if ok:
                self.assertIn('@image17', result['prompts']['a'])

    def test_plain_prose_with_a_colon_line_stays_the_visual_description(self):
        doc = cast_timeline()
        doc['boxes'][0]['prompt'] = 'A quiet room.\nnote: keep the lamp on'
        result = story_bible.handle({'action': 'assign', 'timeline': doc, 'box': 'a', 'entity': 'e1'})
        self.assertTrue(result['ok'], result)
        self.assertTrue(result['prompts']['a'].endswith('\n\ndetailed_description:\nA quiet room.\nnote: keep the lamp on'))

    def test_missing_entity_disabled_picture_and_ambiguous_headers_change_nothing(self):
        for patch in ({'entity': 'e99'}, {'disabled_refs': ['image17']}, {'prompt': 'subject_definitions: A\nsubject_definitions: B'}):
            doc = cast_timeline()
            if 'disabled_refs' in patch:
                doc.update(patch)
            if 'prompt' in patch:
                doc['boxes'][1]['prompt'] = patch['prompt']
            before = copy.deepcopy(doc)
            result = story_bible.handle({'action': 'assign', 'timeline': doc, 'box': 'b', 'entity': patch.get('entity', 'e1')})
            self.assertFalse(result['ok'], result)
            self.assertEqual(doc, before)


if __name__ == '__main__':
    unittest.main()


class EntityIdTest(unittest.TestCase):
    def test_a_bible_with_named_ids_is_refused_when_the_timeline_is_read(self):
        # Accepted here, it used to fail later in the reference catalog and hide every render's status.
        from h3_continuity import timeline as rules
        import json
        doc = cast_timeline()
        doc['bible']['entities'][0]['id'] = 'mara'
        doc['boxes'][1]['schedule'] = {'entities': ['mara'], 'place': None}
        with self.assertRaisesRegex(ValueError, r'Entity 1 \("mara"\) needs an id like e1'):
            rules.parse(json.dumps(doc))
        rules.parse(json.dumps(cast_timeline()))


class CastPureRegistryTest(unittest.TestCase):
    def test_cast_apply_never_overwrites_manual_clip_prompt(self):
        doc = cast_timeline()
        original_prompt = (
            'subject_definitions:\n'
            '<Subject 1> is Mara in a blue coat in @image17.\n\n'
            'detailed_description:\n'
            '<Subject 1> walks down the pier.'
        )
        doc['boxes'][0]['prompt'] = original_prompt
        doc['boxes'][0]['cast'] = {'<Subject 1>': 'e1'}
        # Ensure no box.source is required; also verify arbitrary source metadata on another box is not validated/mutated.
        doc['boxes'][1]['source'] = {'custom': 'metadata'}

        updated_bible = copy.deepcopy(doc['bible'])
        updated_bible['entities'][0]['description'] = 'Mara in a green trench coat'
        updated_bible['style'] = {'look': '35mm film noir'}
        before = copy.deepcopy(doc)

        result = story_bible.apply(doc, updated_bible)
        self.assertEqual(doc, before)
        self.assertEqual(doc['boxes'][0]['prompt'], original_prompt)
        self.assertEqual(result['bible']['entities'][0]['description'], 'Mara in a green trench coat')
        self.assertEqual(result['bible']['style'], {'look': '35mm film noir'})
        self.assertFalse(result.get('prompts'))
        self.assertNotIn('sources', result)
        self.assertNotIn('differs', result)
        self.assertNotIn('reworded', result)

        handled = story_bible.handle({'action': 'apply', 'timeline': doc, 'bible': updated_bible})
        self.assertTrue(handled['ok'], handled)
        self.assertFalse(handled.get('prompts'))
        self.assertNotIn('sources', handled)
        self.assertNotIn('differs', handled)
        self.assertNotIn('reworded', handled)

    def test_cast_memory_works_without_box_source(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        doc = {
            'version': 1,
            'prompt': '',
            'bible': {
                'entities': [
                    {
                        'id': 'e1', 'kind': 'character', 'name': 'Mara',
                        'pictures': [], 'description': 'Mara in a blue coat',
                        'looks': [{'from': 'c', 'description': 'Mara in a red coat'}],
                        'pins': [{'box': 'a', 'frame': 12}],
                    },
                    {
                        'id': 'e2', 'kind': 'character', 'name': 'Jon',
                        'pictures': [], 'description': 'Jon in a wool sweater',
                        'looks': [],
                    },
                    {
                        'id': 'e3', 'kind': 'place', 'name': 'Pier',
                        'pictures': [], 'description': 'Foggy wooden pier',
                        'looks': [],
                    },
                ],
            },
            'boxes': [
                {
                    'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Pier opening.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': 'e3'},
                },
                {
                    'id': 'b', 'frames': 60, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                    'prompt': 'Cut on the pier.',
                    'cast': {'<Subject 1>': 'e1', '<Subject 2>': 'e2'},
                    'schedule': {'entities': ['e1', 'e2'], 'place': 'e3'},
                },
                {
                    'id': 'c', 'frames': 60, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                    'prompt': 'Later after look change.',
                    'schedule': {'entities': ['e1'], 'place': 'e3'},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        # Box b: e1 uses its pin (box a, frame 12); e2 uses _near_end of box a (48 - 5 = 43); place e3 uses _near_end (48 - 5 = 43, deduped with e2 if same (box, frame)!)
        wins_b = cast_memory.windows(parsed, 1)
        self.assertIn((0, 12, 'showing <Subject 1>'), wins_b)
        self.assertIn((0, 43, 'showing <Subject 2>'), wins_b)
        # Box c: e1's look changed at box c so its earlier pin from box a does not apply; place e3 uses latest box b _near_end (60 - 5 = 55).
        wins_c = cast_memory.windows(parsed, 2)
        self.assertEqual(wins_c, [(1, 55, 'showing Pier')])
        self.assertFalse(hasattr(cast_memory, '_shot_middle'))

    def test_removed_bible_compiler_actions_rejected(self):
        doc = cast_timeline()
        for action in ('recompile', 'build', 'link'):
            result = story_bible.handle({'action': action, 'timeline': doc, 'boxes': ['a']})
            self.assertFalse(result['ok'], f'{action} should be rejected: {result}')
            self.assertIn(action, result['error'])
            self.assertTrue(result['error'].strip())
        self.assertFalse(hasattr(story_bible, 'build'))
        self.assertFalse(hasattr(story_bible, 'link'))
        self.assertFalse(hasattr(story_bible, 'recompile'))

    def test_status_returns_pure_registry_without_sources_or_differs(self):
        doc = cast_timeline()
        doc['bible']['entities'][0]['pins'] = [{'box': 'a', 'frame': 10}]
        doc['bible']['entities'][0]['voice_clip'] = 'audio4'
        doc['boxes'][0]['prompt'] = 'subject_definitions:\n<Subject 1> is my completely hand-edited description.'
        doc['boxes'][0]['cast'] = {'<Subject 1>': 'e1'}

        result = story_bible.handle({'action': 'status', 'timeline': doc})
        self.assertTrue(result['ok'], result)
        self.assertNotIn('sources', result)
        self.assertNotIn('unlinked_boxes', result)
        self.assertEqual(result['entities'][0]['id'], 'e1')
        self.assertEqual(result['in_force'], {'e1': [0, 1]})
        self.assertEqual(result['pins'], {'e1': [{'box': 'a', 'frame': 10}]})
        self.assertEqual(result['voice_clips'], {'e1': 'audio4'})
        self.assertEqual(len(result['subjects']), 1)
        self.assertNotEqual(result['subjects'][0]['state'], 'differs')

    def test_status_surfaces_unlinked_subjects_when_box_cast_is_none(self):
        doc = cast_timeline()
        doc['boxes'][0]['prompt'] = (
            'subject_definitions:\n'
            '<Subject 1> is Elena in a rain-soaked coat.\n'
            '<Subject 2> is an unknown creature in the mist.\n\n'
            'detailed_description:\n'
            '[Shot 1] <Subject 1> confronts <Subject 2>.'
        )
        doc['boxes'][0].pop('cast', None)

        result = story_bible.handle({'action': 'status', 'timeline': doc})
        self.assertTrue(result['ok'], result)
        labels = {(s['box'], s['label']): s['state'] for s in result['subjects']}
        self.assertEqual(labels[('a', '<Subject 1>')], 'unlinked')
        self.assertEqual(labels[('a', '<Subject 2>')], 'unlinked')

    def test_cast_memory_new_scene_suppresses_place_and_cut_tail_even_at_same_place(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        doc = {
            'version': 1,
            'prompt': '',
            'bible': {
                'entities': [
                    {
                        'id': 'e1', 'kind': 'character', 'name': 'Mara',
                        'pictures': [], 'description': 'Mara in a blue coat',
                        'looks': [],
                        'pins': [{'box': 'a', 'frame': 12}],
                    },
                    {
                        'id': 'e2', 'kind': 'place', 'name': 'Pier',
                        'pictures': [], 'description': 'Wooden pier',
                        'looks': [],
                    },
                ],
            },
            'boxes': [
                {
                    'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Mara on the pier at dusk.',
                    'schedule': {'entities': ['e1'], 'place': 'e2'},
                    'cast': {'<Subject 1>': 'e1'},
                },
                {
                    'id': 'b', 'frames': 60, 'exact': True, 'seed': 2, 'cut': True, 'new_scene': False, 'memory': 'cast',
                    'prompt': 'Same-scene cut on the pier.',
                    'schedule': {'entities': ['e1'], 'place': 'e2'},
                    'cast': {'<Subject 1>': 'e1'},
                },
                {
                    'id': 'c', 'frames': 60, 'exact': True, 'seed': 3, 'cut': True, 'new_scene': True, 'memory': 'cast',
                    'prompt': 'Next morning on the same pier.',
                    'schedule': {'entities': ['e1'], 'place': 'e2'},
                    'cast': {'<Subject 1>': 'e1'},
                },
                {
                    'id': 'd', 'frames': 60, 'exact': True, 'seed': 4, 'cut': True, 'new_scene': True, 'memory': 'cast',
                    'prompt': 'Empty pier at dawn.',
                    'schedule': {'entities': [], 'place': 'e2'},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))

        # Same-scene cut at the same place keeps character pin + place window (deduped with cut-tail at same frame)
        wins_same = cast_memory.windows(parsed, 1)
        self.assertEqual(wins_same, [(0, 12, 'showing <Subject 1>'), (0, 43, 'showing Pier')])

        # New-scene cut at the SAME place returns ONLY the carried character window (never place or cut tail)
        wins_new_same_place = cast_memory.windows(parsed, 2)
        self.assertEqual(wins_new_same_place, [(0, 12, 'showing <Subject 1>')])

        # New-scene cut at the SAME place with no characters returns empty
        wins_new_empty = cast_memory.windows(parsed, 3)
        self.assertEqual(wins_new_empty, [])


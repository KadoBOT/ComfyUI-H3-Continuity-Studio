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


class CastTrackScopingAndPropsTest(unittest.TestCase):
    def test_props_receive_cast_memory_windows_unless_picture_mentioned(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        doc = {
            'version': 1,
            'prompt': '',
            'bible': {
                'entities': [
                    {
                        'id': 'e1', 'kind': 'prop', 'name': 'Brass Compass',
                        'pictures': ['image1'], 'description': 'An antique brass compass',
                        'looks': [],
                        'pins': [{'box': 'a', 'frame': 14}],
                    },
                    {
                        'id': 'e2', 'kind': 'prop', 'name': 'Lantern',
                        'pictures': [], 'description': 'A rusted storm lantern',
                        'looks': [],
                    },
                ],
            },
            'boxes': [
                {
                    'id': 'a', 'frames': 48, 'exact': True, 'seed': 1,
                    'prompt': 'Opening table with compass and lantern.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
                {
                    'id': 'b', 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                    'prompt': 'Close-up on the table.',
                    'cast': {'<Subject 1>': 'e1'},
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
                {
                    'id': 'c', 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                    'prompt': 'Holding @image1 near the lantern.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        # Box b: e1 uses its pin (box a, frame 14); e2 has no pin so uses box a's near-end (48 - 5 = 43).
        self.assertEqual(
            cast_memory.windows(parsed, 1),
            [(0, 14, 'showing <Subject 1>'), (0, 43, 'showing Lantern')],
        )
        # Box c mentions @image1 (e1's active picture), so e1 is suppressed while e2 pulls its most recent clip (box b).
        self.assertEqual(
            cast_memory.windows(parsed, 2),
            [(1, 43, 'showing Lantern')],
        )

    def test_characters_prioritized_over_props_within_max_windows_budget(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        doc = {
            'version': 1,
            'prompt': '',
            'bible': {
                'entities': [
                    {'id': 'e1', 'kind': 'prop', 'name': 'Compass', 'pictures': [], 'description': 'Compass', 'looks': [],
                     'pins': [{'box': 'a', 'frame': 5}]},
                    {'id': 'e2', 'kind': 'prop', 'name': 'Lantern', 'pictures': [], 'description': 'Lantern', 'looks': [],
                     'pins': [{'box': 'a', 'frame': 10}]},
                    {'id': 'e3', 'kind': 'character', 'name': 'Mara', 'pictures': [], 'description': 'Mara', 'looks': [],
                     'pins': [{'box': 'a', 'frame': 15}]},
                    {'id': 'e4', 'kind': 'character', 'name': 'Jon', 'pictures': [], 'description': 'Jon', 'looks': [],
                     'pins': [{'box': 'a', 'frame': 20}]},
                ],
            },
            'boxes': [
                {
                    'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Scene setup.',
                    'schedule': {'entities': ['e1', 'e2', 'e3', 'e4'], 'place': None},
                },
                {
                    'id': 'b', 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                    # Props listed BEFORE characters in schedule.entities to verify character-first priority.
                    'prompt': 'Cut to everyone.',
                    'schedule': {'entities': ['e1', 'e2', 'e3', 'e4'], 'place': None},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))
        wins = cast_memory.windows(parsed, 1)
        self.assertEqual(len(wins), cast_memory.MAX_WINDOWS)
        # Same-scene cut prioritizes characters (Mara, Jon) over props while reserving slot 3 for the pre-cut moment.
        self.assertEqual(
            wins,
            [
                (0, 15, 'showing Mara'),
                (0, 20, 'showing Jon'),
                (0, 43, 'the moment before this cut'),
            ],
        )
        # On a new_scene cut (no pre-cut moment slot), characters fill first and the first prop fills slot 3.
        doc_new = {
            **doc,
            'boxes': [
                doc['boxes'][0],
                {**doc['boxes'][1], 'new_scene': True},
            ],
        }
        wins_new = cast_memory.windows(rules.parse(json.dumps(doc_new)), 1)
        self.assertEqual(len(wins_new), cast_memory.MAX_WINDOWS)
        self.assertEqual(
            wins_new,
            [
                (0, 15, 'showing Mara'),
                (0, 20, 'showing Jon'),
                (0, 5, 'showing Compass'),
            ],
        )

    def test_multi_track_looks_pictures_and_pins_isolated_across_backend_callers(self):
        import json
        from types import SimpleNamespace
        from h3_continuity import cast_memory, stills, still_prompt_preparation, story_check, timeline as rules, tracks

        doc = {
            'version': 1,
            'requires': [tracks.FEATURE],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
            ],
            'prompt': '',
            'bible': {
                'entities': [
                    {
                        'id': 'e1', 'kind': 'character', 'name': 'Mara',
                        'pictures': ['image1'], 'description': 'Mara in a blue coat',
                        'looks': [
                            {'from': 'v2_a', 'description': 'Mara in a green dress', 'pictures': ['image2']},
                            {'from': 'v1_b', 'description': 'Mara in a red coat', 'pictures': ['image3']},
                        ],
                        'pins': [
                            {'box': 'v1_a', 'frame': 11},
                            {'box': 'v2_a', 'frame': 22},
                        ],
                    },
                    {
                        'id': 'e2', 'kind': 'prop', 'name': 'Compass',
                        'pictures': ['image4'], 'description': 'Brass compass',
                        'looks': [
                            {'from': 'v2_a', 'description': 'Broken compass', 'pictures': ['image5']},
                        ],
                        'pins': [
                            {'box': 'v1_a', 'frame': 7},
                            {'box': 'v2_a', 'frame': 19},
                        ],
                    },
                ],
            },
            'boxes': [
                # v2_a is at flat index 0 (earlier array index) and starts at frame 0 on v2
                {
                    'id': 'v2_a', 'track': 'v2', 'start': 0, 'frames': 48, 'exact': True, 'seed': 1, 'cut': True,
                    'prompt': 'Track 2 opening.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
                # v1_a is at flat index 1 on v1 (start=0)
                {
                    'id': 'v1_a', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 2, 'cut': True,
                    'prompt': 'Track 1 opening.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
                # v1_mid is at flat index 2 on v1 (start=48): must ignore v2_a look/pictures/pins!
                {
                    'id': 'v1_mid', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                    'prompt': 'Track 1 middle cut.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
                # v1_b is at flat index 3 on v1 (start=96): activates v1_b look (red coat, image3)
                {
                    'id': 'v1_b', 'track': 'v1', 'start': 96, 'frames': 48, 'exact': True, 'seed': 4, 'cut': True, 'memory': 'cast',
                    'prompt': 'Track 1 finale.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
                # v2_b is at flat index 4 on v2 (start=48): must keep v2_a look (green dress, image2) and v2_a pins, ignoring v1_b!
                {
                    'id': 'v2_b', 'track': 'v2', 'start': 48, 'frames': 48, 'exact': True, 'seed': 5, 'cut': True, 'memory': 'cast',
                    'prompt': 'Track 2 continuation cut.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': None},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))

        # 1. story_bible.status in_force agrees per track:
        #    e1: v2_a -> look 1, v1_a -> 0, v1_mid -> 0, v1_b -> look 2, v2_b -> look 1
        #    e2: v2_a -> look 1, v1_a -> 0, v1_mid -> 0, v1_b -> 0, v2_b -> look 1
        status = story_bible.status(doc)
        self.assertEqual(status['in_force']['e1'], [1, 0, 0, 2, 1])
        self.assertEqual(status['in_force']['e2'], [1, 0, 0, 0, 1])

        # 2. story_bible.assign on v1_mid uses blue coat + @image1 (NOT v2_a's green dress / @image2)
        assigned_v1 = story_bible.assign(doc, 'v1_mid', 'e1')
        self.assertIn('blue coat', assigned_v1['prompts']['v1_mid'])
        self.assertIn('@image1', assigned_v1['prompts']['v1_mid'])
        self.assertNotIn('green dress', assigned_v1['prompts']['v1_mid'])
        # story_bible.assign on v2_b uses green dress + @image2 (NOT v1_b's red coat / @image3)
        assigned_v2 = story_bible.assign(doc, 'v2_b', 'e1')
        self.assertIn('green dress', assigned_v2['prompts']['v2_b'])
        self.assertIn('@image2', assigned_v2['prompts']['v2_b'])
        self.assertNotIn('red coat', assigned_v2['prompts']['v2_b'])

        # 3. cast_memory.windows isolates pins and pre-cut tail per track:
        #    v1_mid (index 2) gets v1_a (index 1) pins for e1 (frame 11) and e2 (frame 7) plus v1_a's pre-cut tail, ignoring v2_a (index 0)
        self.assertEqual(
            cast_memory.windows(parsed, 2),
            [(1, 11, 'showing Mara'), (1, 7, 'showing Compass'), (1, 43, 'the moment before this cut')],
        )
        #    v2_b (index 4) gets v2_a (index 0) pins for e1 (frame 22) and e2 (frame 19) plus v2_a's pre-cut tail, ignoring v1_a/v1_b
        self.assertEqual(
            cast_memory.windows(parsed, 4),
            [(0, 22, 'showing Mara'), (0, 19, 'showing Compass'), (0, 43, 'the moment before this cut')],
        )

        # 4. story_check.request resolves track-scoped wording and pictures
        ctx = SimpleNamespace(timeline=parsed, raw=doc['boxes'], bible=doc['bible'], pictures={})
        messages_v1, _, _, _ = story_check.request(ctx, 2, [], [], None)
        self.assertIn('Mara in a blue coat', messages_v1[1]['content'])
        self.assertNotIn('green dress', messages_v1[1]['content'])
        messages_v2, _, _, _ = story_check.request(ctx, 4, [], [], None)
        self.assertIn('Mara in a green dress', messages_v2[1]['content'])
        self.assertNotIn('red coat', messages_v2[1]['content'])

        # 5. stills._frame_reference_scope resolves track-scoped pictures
        body_v1 = {'timeline': json.dumps(doc), 'prompt': 'Wide shot of @image2.', 'target': {'kind': 'first'}}
        _, entities_v1 = stills._frame_reference_scope(body_v1, parsed, 2, 0, 39)
        self.assertNotIn('e1', entities_v1)
        body_v1_own = {'timeline': json.dumps(doc), 'prompt': 'Wide shot of @image1.', 'target': {'kind': 'first'}}
        _, entities_v1_own = stills._frame_reference_scope(body_v1_own, parsed, 2, 0, 39)
        self.assertIn('e1', entities_v1_own)

        # 6. still_prompt_preparation._context resolves track-scoped wording and pictures
        prep_v1 = still_prompt_preparation._context(
            doc, parsed, 2, {'kind': 'first'}, 39, [{'number': 1, 'text': 'Track 1 middle cut.'}], '', {1: 0}
        )
        e1_v1 = next(item for item in prep_v1['entities'] if item['id'] == 'e1')
        self.assertEqual(e1_v1['description'], 'Mara in a blue coat')
        self.assertEqual(e1_v1['pictures'], ['image1'])

        prep_v2 = still_prompt_preparation._context(
            doc, parsed, 4, {'kind': 'first'}, 39, [{'number': 1, 'text': 'Track 2 continuation cut.'}], '', {1: 0}
        )
        e1_v2 = next(item for item in prep_v2['entities'] if item['id'] == 'e1')
        self.assertEqual(e1_v2['description'], 'Mara in a green dress')
        self.assertEqual(e1_v2['pictures'], ['image2'])

    def test_multi_track_out_of_order_array_uses_box_start_chronology(self):
        import json
        from h3_continuity import cast_memory, timeline as rules, tracks

        # Box 0 is on v2 at start=200 (ensures start=None does not compare against box 0's start=200!).
        # On v1, the chronologically LATER clip (start=96) is at array index 1,
        # the middle clip (start=48) is at array index 2, and the EARLIEST clip (start=0) is at array index 3.
        doc = {
            'version': 1,
            'requires': [tracks.FEATURE],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
            ],
            'prompt': '',
            'bible': {
                'entities': [
                    {
                        'id': 'e1', 'kind': 'character', 'name': 'Mara',
                        'pictures': ['image1'], 'description': 'Mara default',
                        'looks': [
                            {'from': 'v1_early', 'description': 'Mara early look', 'pictures': ['image2']},
                            {'from': 'v1_mid', 'description': 'Mara mid look', 'pictures': ['image3']},
                        ],
                        'pins': [
                            {'box': 'v1_early', 'frame': 9},
                            {'box': 'v1_mid', 'frame': 15},
                            {'box': 'v1_mid', 'frame': 21},
                        ],
                    },
                    {
                        'id': 'e2', 'kind': 'prop', 'name': 'Key',
                        'pictures': [], 'description': 'Silver key',
                        'looks': [],
                    },
                    {
                        'id': 'e3', 'kind': 'place', 'name': 'Harbor',
                        'pictures': [], 'description': 'Foggy harbor',
                        'looks': [],
                    },
                ],
            },
            'boxes': [
                {
                    'id': 'v2_late', 'track': 'v2', 'start': 200, 'frames': 48, 'exact': True, 'seed': 1, 'cut': True,
                    'prompt': 'Track 2 far later.',
                    'schedule': {'entities': ['e1'], 'place': 'e3'},
                },
                {
                    'id': 'v1_late', 'track': 'v1', 'start': 96, 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                    'prompt': 'Track 1 chronologically third.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': 'e3'},
                },
                {
                    'id': 'v1_mid', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                    'prompt': 'Track 1 chronologically second.',
                    'schedule': {'entities': ['e1'], 'place': 'e3'},
                },
                {
                    'id': 'v1_early', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 4, 'cut': True, 'memory': 'cast',
                    'prompt': 'Track 1 chronologically first.',
                    'schedule': {'entities': ['e1', 'e2'], 'place': 'e3'},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))

        # Active looks by box_start chronology:
        # v2_late (index 0) -> 0; v1_late (index 1, start=96) -> 2 (v1_mid);
        # v1_mid (index 2, start=48) -> 2 (v1_mid); v1_early (index 3, start=0) -> 1 (v1_early)
        self.assertEqual(story_bible.status(doc)['in_force']['e1'], [0, 2, 2, 1])

        # v1_late (index 1, start=96):
        # - e1 has active look from v1_mid (index 2, start=48); picks later pin on v1_mid (frame 21) by pin list order
        # - e2 has no active look (start=None, must NOT compare against box 0 start=200!); finds earliest v1_early (index 3, frame 43)
        # - e3 place (start=None) finds latest earlier v1_mid (index 2, frame 43)
        self.assertEqual(
            cast_memory.windows(parsed, 1),
            [
                (2, 21, 'showing Mara'),
                (3, 43, 'showing Key'),
                (2, 43, 'showing Harbor'),
            ],
        )

    def test_reference_assets_and_story_writer_scope_looks_by_track(self):
        import json
        from h3_continuity import reference_assets, story_writer, timeline as rules

        doc = {
            'version': 1,
            'requires': ['timeline-tracks-1'],
            'tracks': [
                {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
                {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
            ],
            'prompt': '',
            'bible': {
                'entities': [
                    {
                        'id': 'e1', 'kind': 'character', 'name': 'Mara',
                        'pictures': ['image1'], 'description': 'Mara base coat',
                        'looks': [
                            {'from': 'v2_look', 'description': 'Mara track 2 disguise', 'pictures': ['image2']},
                            {'from': 'v1_early', 'description': 'Mara track 1 early', 'pictures': ['image3']},
                        ],
                    },
                ],
            },
            'boxes': [
                {
                    'id': 'v2_look', 'track': 'v2', 'start': 0, 'frames': 48, 'exact': True, 'seed': 1, 'cut': True,
                    'prompt': 'Track 2 disguise.',
                    'schedule': {'entities': ['e1'], 'place': None},
                },
                {
                    'id': 'v1_late', 'track': 'v1', 'start': 48, 'frames': 48, 'exact': True, 'seed': 2, 'cut': True,
                    'prompt': 'Track 1 later clip.',
                    'schedule': {'entities': ['e1'], 'place': None},
                },
                {
                    'id': 'v1_early', 'track': 'v1', 'start': 0, 'frames': 48, 'exact': True, 'seed': 3, 'cut': True,
                    'prompt': 'Track 1 earlier clip.',
                    'schedule': {'entities': ['e1'], 'place': None},
                },
            ],
            'reference_preparation': {
                'version': 1,
                'assets': [
                    {
                        'key': 'entity:e1:look:v2_look',
                        'category': 'cast',
                        'role': 'appearance',
                        'approved': {'candidate_id': 'cand_v2', 'revision': 1},
                        'slot': 'image2',
                        'candidates': [{
                            'id': 'cand_v2',
                            'file': {'filename': 'v2.png', 'subfolder': 'h3_previews', 'type': 'output'},
                            'sha256': 'a' * 64,
                            'input_fingerprint': 'b' * 64,
                        }],
                    },
                    {
                        'key': 'entity:e1:look:v1_early',
                        'category': 'cast',
                        'role': 'appearance',
                        'approved': {'candidate_id': 'cand_v1', 'revision': 1},
                        'slot': 'image3',
                        'candidates': [{
                            'id': 'cand_v1',
                            'file': {'filename': 'v1.png', 'subfolder': 'h3_previews', 'type': 'output'},
                            'sha256': 'c' * 64,
                            'input_fingerprint': 'd' * 64,
                        }],
                    },
                ],
            },
        }
        parsed = rules.parse(json.dumps(doc))

        # reference_assets.catalog must assign v1_late and v1_early to look:v1_early, never look:v2_look
        rows = {row['key']: row for row in reference_assets.catalog(doc)}
        self.assertEqual(rows['entity:e1:look:v2_look']['clips'], ['v2_look'])
        self.assertEqual(rows['entity:e1:look:v1_early']['clips'], ['v1_late', 'v1_early'])

        # reference_assets.native_prompt must not leak Track 2 approved look (@image2) into Track 1 (v1_late)
        v1_late_prompt = reference_assets.native_prompt(parsed, 1)
        self.assertIn('@image3', v1_late_prompt)
        self.assertNotIn('@image2', v1_late_prompt)
        v2_prompt = reference_assets.native_prompt(parsed, 0)
        self.assertIn('@image2', v2_prompt)
        self.assertNotIn('@image3', v2_prompt)

        # story_writer._entity_look_for_box & _format_cast_block must respect track + chronological box.start
        scope = story_bible.track_scope(doc)
        entity = doc['bible']['entities'][0]
        self.assertEqual(
            story_writer._entity_look_for_box(entity, doc['boxes'], 1, scope=scope),
            ('Mara track 1 early', ['image3']),
        )
        cast_block = story_writer._format_cast_block(doc, box_index=1)
        self.assertIn('Mara track 1 early', cast_block)
        self.assertIn('@image3', cast_block)
        self.assertNotIn('Mara track 2 disguise', cast_block)
        self.assertNotIn('@image2', cast_block)

        # track_scope must handle boxes with "frames": None without raising TypeError
        null_frames_doc = json.loads(json.dumps(doc))
        null_frames_doc['boxes'][0]['frames'] = None
        self.assertEqual(
            story_bible.track_scope(null_frames_doc),
            {'track': ['v2', 'v1', 'v1'], 'start': [0, 48, 0]},
        )


class CastPlaceGuardAndBudgetTest(unittest.TestCase):
    def _base_bible(self):
        return {
            'entities': [
                {'id': 'e1', 'kind': 'character', 'name': 'Mara', 'pictures': [], 'description': 'Mara in coat',
                 'looks': [], 'pins': [{'box': 'a', 'frame': 12}]},
                {'id': 'e2', 'kind': 'character', 'name': 'Jon', 'pictures': [], 'description': 'Jon in sweater',
                 'looks': [], 'pins': [{'box': 'a', 'frame': 20}]},
                {'id': 'e3', 'kind': 'prop', 'name': 'Compass', 'pictures': [], 'description': 'Brass compass',
                 'looks': [], 'pins': [{'box': 'a', 'frame': 28}]},
                {'id': 'e4', 'kind': 'place', 'name': 'Room A', 'pictures': [], 'description': 'Warm study', 'looks': []},
                {'id': 'e5', 'kind': 'place', 'name': 'Room B', 'pictures': [], 'description': 'Cold hall', 'looks': []},
            ],
        }

    def test_cross_location_cast_cuts_silent_and_speaking_never_inject_previous_shot(self):
        import json
        from unittest import mock
        from h3_continuity import cast_memory, store, timeline as rules, visual_memory

        doc = {
            'version': 1,
            'prompt': '',
            'bible': self._base_bible(),
            'boxes': [
                {
                    'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Establishing Room B.',
                    'schedule': {'entities': ['e1', 'e3'], 'place': 'e5'},
                },
                {
                    'id': 'b', 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                    'prompt': 'Cut to Room A.',
                    'schedule': {'entities': ['e1', 'e3'], 'place': 'e4'},
                    'cast': {'<Subject 1>': 'e1'},
                },
                {
                    'id': 'c', 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                    'prompt': 'Silent cut back to Room B.',
                    'schedule': {'entities': ['e1', 'e3'], 'place': 'e5'},
                    'cast': {'<Subject 1>': 'e1'},
                },
                {
                    'id': 'd', 'frames': 48, 'exact': True, 'seed': 4, 'cut': True, 'memory': 'cast',
                    'prompt': 'Speaking cut to Room A. <d>Watch out.</d>',
                    'schedule': {'entities': ['e1'], 'place': 'e4'},
                    'cast': {'<Subject 1>': 'e1'},
                },
            ],
        }
        parsed = rules.parse(json.dumps(doc))

        # Box b (Room B -> Room A, silent, new_scene=False): no whole replay, no Room B tail
        self.assertFalse(cast_memory.allows_predecessor_continuity(parsed, 1))
        self.assertFalse(rules.replays_previous(parsed, 1))
        self.assertEqual(
            rules.memory_sources(parsed, 1),
            [(0, 12, 'showing <Subject 1>'), (0, 28, 'showing Compass')],
        )

        # Box c (Room A -> Room B, silent, new_scene=False): carries Mara, Compass, and earlier Room B view (box 0), never Room A (box 1)
        self.assertFalse(cast_memory.allows_predecessor_continuity(parsed, 2))
        self.assertFalse(rules.replays_previous(parsed, 2))
        self.assertEqual(
            rules.memory_sources(parsed, 2),
            [(0, 12, 'showing <Subject 1>'), (0, 28, 'showing Compass'), (0, 43, 'showing Room B')],
        )

        # Verify visual_memory.records + with_note never emit whole-shot replay wording on cross-location cut
        entry_a = {
            'index': 1, 'stem': store.stem(1), 'frames': 48, 'context_frames': 0,
            'latent_width': 64, 'latent_height': 64, 'created': '2026-12-13T10:00:01',
            'timeline': {'box': 'a', 'layout': 'layout_1'},
        }
        with mock.patch.object(store, 'has_segment_latents', return_value=True), \
                mock.patch.object(store, 'latent_stamp', return_value=[1, 1]):
            recs = visual_memory.records(parsed, 2, '', {1: entry_a}, lambda idx, e: True)
        self.assertTrue(all(not rec.get('whole', False) for rec in recs))
        note = visual_memory.with_note('[Shot 1] Mara enters Room B.', recs, first_video=1, cast=True)
        self.assertNotIn('Use these videos for reference generation of this new shot.', note)
        self.assertNotIn('Do not retain the reference camera', note)

        # Box d (Room B -> Room A, speaking, new_scene=False): carries Mara + earlier Room A view (box 1), never Room B tail (box 2)
        self.assertFalse(cast_memory.allows_predecessor_continuity(parsed, 3))
        self.assertFalse(rules.replays_previous(parsed, 3))
        self.assertEqual(
            rules.memory_sources(parsed, 3),
            [(0, 12, 'showing <Subject 1>'), (1, 43, 'showing Room A')],
        )

    def test_same_place_silent_and_speaking_cast_cuts_enforce_budget(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        def make_doc(prompt, refmod_count):
            refmods = [
                {'slot': f'image{i}', 'kind': 'video', 'name': f'vid{i}', 'strength': 1.0}
                for i in range(1, refmod_count + 1)
            ]
            tags = ' '.join(f'@image{i}' for i in range(1, refmod_count + 1))
            return {
                'version': 1,
                'prompt': '',
                'refmods': refmods,
                'bible': self._base_bible(),
                'boxes': [
                    {
                        'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Opening in Room A.',
                        'schedule': {'entities': ['e1', 'e2', 'e3'], 'place': 'e4'},
                    },
                    {
                        'id': 'b', 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                        'prompt': 'Mid-shot in Room A.',
                        'schedule': {'entities': ['e1'], 'place': 'e4'},
                    },
                    {
                        'id': 'c', 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                        'prompt': f'{prompt} {tags}'.strip(),
                        'schedule': {'entities': ['e1', 'e2', 'e3'], 'place': 'e4'},
                        'cast': {'<Subject 1>': 'e1'},
                    },
                ],
            }

        # 0 video RefMods (budget = 3), same-place silent cut: prepends whole replay, drops prev-box dupes, caps at 3
        p0 = rules.parse(json.dumps(make_doc('Close-up in Room A.', 0)))
        self.assertTrue(cast_memory.allows_predecessor_continuity(p0, 2))
        self.assertEqual(cast_memory.window_budget(p0, 2), 3)
        self.assertTrue(rules.replays_previous(p0, 2))
        wins0 = rules.memory_sources(p0, 2)
        self.assertEqual(len(wins0), 3)
        self.assertEqual(wins0[0], (1, 0, 'the previous shot before this cut'))
        self.assertEqual(wins0[1:], [(0, 12, 'showing <Subject 1>'), (0, 20, 'showing Jon')])

        # 2 video RefMods (budget = 1), same-place silent cut: keeps whole-shot replay within remaining budget 1
        p2 = rules.parse(json.dumps(make_doc('Close-up in Room A.', 2)))
        self.assertEqual(cast_memory.window_budget(p2, 2), 1)
        self.assertTrue(rules.replays_previous(p2, 2))
        self.assertEqual(rules.memory_sources(p2, 2), [(1, 0, 'the previous shot before this cut')])

        # 3 video RefMods (budget = 0), same-place silent cut: zero windows and replays_previous is False
        p3 = rules.parse(json.dumps(make_doc('Close-up in Room A.', 3)))
        self.assertEqual(cast_memory.window_budget(p3, 2), 0)
        self.assertFalse(rules.replays_previous(p3, 2))
        self.assertEqual(rules.memory_sources(p3, 2), [])

        # Speaking same-place cuts with 0, 2, and 3 video RefMods never overflow budget
        for count, expected_len in [(0, 3), (2, 1), (3, 0)]:
            ps = rules.parse(json.dumps(make_doc('Speaking in Room A. <d>Hi.</d>', count)))
            self.assertFalse(rules.replays_previous(ps, 2))
            wins = rules.memory_sources(ps, 2)
            self.assertEqual(len(wins), expected_len)
            self.assertLessEqual(len(wins), cast_memory.window_budget(ps, 2))

    def test_cast_fallback_without_bible_or_schedule_preserves_cut_replay_and_budget(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        doc_no_bible = {
            'version': 1,
            'prompt': '',
            'refmods': [
                {'slot': 'image1', 'kind': 'video', 'name': 'v1', 'strength': 1.0},
                {'slot': 'image2', 'kind': 'video', 'name': 'v2', 'strength': 1.0},
                {'slot': 'image3', 'kind': 'video', 'name': 'v3', 'strength': 1.0},
            ],
            'boxes': [
                {'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Shot 1.'},
                {'id': 'b', 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast', 'prompt': 'Shot 2.'},
                {'id': 'c', 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                 'prompt': 'Shot 3 @image1 @image2 @image3.'},
            ],
        }
        parsed = rules.parse(json.dumps(doc_no_bible))
        self.assertTrue(cast_memory.allows_predecessor_continuity(parsed, 1))
        self.assertTrue(rules.replays_previous(parsed, 1))
        self.assertEqual(rules.memory_sources(parsed, 1), [(0, 0, 'the previous shot before this cut')])

        # Budget 0 still disables replay even in fallback mode
        self.assertEqual(cast_memory.window_budget(parsed, 2), 0)
        self.assertFalse(rules.replays_previous(parsed, 2))
        self.assertEqual(rules.memory_sources(parsed, 2), [])

    def test_cast_window_budget_subtracts_external_video_and_video_audio_slots(self):
        import json
        from h3_continuity import cast_memory, timeline as rules

        bible = {
            'entities': [
                {'id': 'e1', 'kind': 'character', 'name': 'Mara', 'pictures': [], 'description': 'Mara', 'looks': [],
                 'pins': [{'box': 'a', 'frame': 12}]},
                {'id': 'e2', 'kind': 'character', 'name': 'Jon', 'pictures': [], 'description': 'Jon', 'looks': [],
                 'pins': [{'box': 'a', 'frame': 20}]},
                {'id': 'e3', 'kind': 'place', 'name': 'Room A', 'pictures': [], 'description': 'Warm study', 'looks': []},
            ],
        }

        def make_doc(prompt, refmod_count=0):
            refmods = [
                {'slot': f'image{i + 1}', 'kind': 'video', 'name': f'vid{i + 1}', 'strength': 1.0}
                for i in range(refmod_count)
            ]
            refmod_tags = ' '.join(f'@image{i + 1}' for i in range(refmod_count))
            return {
                'version': 1,
                'prompt': '',
                'refmods': refmods,
                'bible': bible,
                'boxes': [
                    {'id': 'a', 'frames': 48, 'exact': True, 'seed': 1, 'prompt': 'Opening in Room A.',
                     'schedule': {'entities': ['e1', 'e2'], 'place': 'e3'}},
                    {'id': 'b', 'frames': 48, 'exact': True, 'seed': 2, 'cut': True, 'memory': 'cast',
                     'prompt': 'Mid-shot in Room A.', 'schedule': {'entities': ['e1'], 'place': 'e3'}},
                    {'id': 'c', 'frames': 48, 'exact': True, 'seed': 3, 'cut': True, 'memory': 'cast',
                     'prompt': f'{prompt} {refmod_tags}'.strip(),
                     'cast': {'<Subject 1>': 'e1'},
                     'schedule': {'entities': ['e1', 'e2'], 'place': 'e3'}},
                ],
            }

        # 3 external @videoN mentions -> budget 0
        p3v = rules.parse(json.dumps(make_doc('Close-up @video1 @video2 @video3.')))
        self.assertEqual(cast_memory.window_budget(p3v, 2), 0)
        self.assertFalse(rules.replays_previous(p3v, 2))
        self.assertEqual(rules.memory_sources(p3v, 2), [])

        # 2 video RefMods + @video_audio1 -> budget 0
        p2r1va = rules.parse(json.dumps(make_doc('Close-up @video_audio1.', refmod_count=2)))
        self.assertEqual(cast_memory.window_budget(p2r1va, 2), 0)
        self.assertFalse(rules.replays_previous(p2r1va, 2))
        self.assertEqual(rules.memory_sources(p2r1va, 2), [])

        # @video1 + @video_audio1 share one external video slot -> budget 2
        p_dedup = rules.parse(json.dumps(make_doc('Close-up @video1 @video_audio1.')))
        self.assertEqual(cast_memory.window_budget(p_dedup, 2), 2)
        self.assertTrue(rules.replays_previous(p_dedup, 2))
        self.assertEqual(rules.memory_sources(p_dedup, 2), [
            (1, 0, 'the previous shot before this cut'),
            (0, 12, 'showing <Subject 1>'),
        ])

        # 1 video RefMod + @video_audio1 -> budget 1
        p1r1va = rules.parse(json.dumps(make_doc('Close-up @video_audio1.', refmod_count=1)))
        self.assertEqual(cast_memory.window_budget(p1r1va, 2), 1)
        self.assertTrue(rules.replays_previous(p1r1va, 2))
        self.assertEqual(rules.memory_sources(p1r1va, 2), [
            (1, 0, 'the previous shot before this cut'),
        ])






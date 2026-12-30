import copy
import json
from pathlib import Path
import unittest
from h3_continuity import tracks, timeline as rules
FIXTURE=json.loads((Path(__file__).parents[1]/'fixtures/timeline_tracks.json').read_text())
class TracksTest(unittest.TestCase):
 def test_shared_placements_and_catalog_independent_predecessor(self):
  data=copy.deepcopy(FIXTURE); parsed=rules.parse(json.dumps(data))
  self.assertEqual(tracks.placements(data),[dict(id='A',track='v1',start=0,end=48),dict(id='C',track='v2',start=24,end=72),dict(id='B',track='v1',start=48,end=120)])
  self.assertEqual(tracks.duration_frames(data),120)
  self.assertEqual(tracks.predecessor(data,'B'),'A');self.assertIsNone(tracks.predecessor(data,'C'))
  self.assertEqual(parsed.tracks,data['tracks'])
 def test_reject_invalid_placements(self):
  for value in [-1,1.5,True]:
   data=copy.deepcopy(FIXTURE);data['boxes'][0]['start']=value
   with self.assertRaisesRegex(ValueError,'start'):rules.parse(json.dumps(data))
  for track in ['missing','a1']:
   data=copy.deepcopy(FIXTURE);data['boxes'][0]['track']=track
   with self.assertRaises(ValueError):rules.parse(json.dumps(data))
 def test_same_track_collision_and_missing_feature_rejected(self):
  data=copy.deepcopy(FIXTURE);data['boxes'][2]['start']=20
  with self.assertRaisesRegex(ValueError,r'clips overlap on Video 1.*Clip 1 and Clip 3.*28 frames'):rules.parse(json.dumps(data))
  data=copy.deepcopy(FIXTURE);data['requires']=[]
  with self.assertRaisesRegex(ValueError,'timeline-tracks-1'):rules.parse(json.dumps(data))

 def test_api_declares_track_fields(self):
  from h3_continuity.timeline_api import contracts
  data=copy.deepcopy(FIXTURE)
  self.assertEqual(contracts.validate('timeline',data),data)
  data['boxes'][0]['start']=True
  with self.assertRaises(contracts.APIError): contracts.validate('timeline',data)
 def test_overlap_bounds_and_duplicate_ids(self):
  for patch in [dict(at=24,fade=6),dict(at=70,fade=6),dict(to='A'),dict(sound='missing')]:
   data=copy.deepcopy(FIXTURE);data['overlap_switches']=[dict(id='sw',**{'from':'A','to':'C','at':40,'fade':6,'sound':'screen'})];data['overlap_switches'][0].update(patch)
   with self.assertRaises(ValueError):rules.parse(json.dumps(data))
  data=copy.deepcopy(FIXTURE);data['tracks'].append(copy.deepcopy(data['tracks'][0]))
  with self.assertRaises(ValueError):rules.parse(json.dumps(data))

 def test_tracks_share_authoring_time_and_insertion_output_clock(self):
  # In FIXTURE, v2 clip C [24, 72) occludes v1's A->B cut at frame 48.
  occluded=copy.deepcopy(FIXTURE);occluded['bridges']=[dict(before='B',frames=12)]
  self.assertTrue(tracks.bridge_occluded(occluded,'B'))
  self.assertEqual(tracks.output_frame(occluded,48),48)
  self.assertEqual(tracks.timeline_frame(occluded,53),dict(frame=53,bridgeId=None))
  self.assertEqual(tracks.output_spans(occluded)[-1]['outputEnd'],120)

  # Move v2 clip C to [72, 120) so it does not cover the A->B cut at frame 48.
  data=copy.deepcopy(FIXTURE);data['boxes'][1]['start']=72;data['bridges']=[dict(before='B',frames=12)]
  parsed=rules.parse(json.dumps(data))
  self.assertEqual(rules.box_start(parsed,1),3)
  self.assertEqual(rules.audio_box_spans(parsed)[1]['start'],3)
  self.assertFalse(tracks.bridge_occluded(data,'B'))
  self.assertEqual(tracks.output_frame(data,48),60)
  self.assertEqual(tracks.timeline_frame(data,53),dict(frame=48,bridgeId='B'))
  self.assertEqual(tracks.timeline_frame(data,84),dict(frame=72,bridgeId=None))
  self.assertEqual(tracks.output_spans(data)[-1]['outputEnd'],132)
  # active_bridges filtering: empty excludes bridge, matching set includes it, flf2va supported
  self.assertEqual(tracks.output_spans(data, active_bridges=set())[-1]['outputEnd'], 120)
  self.assertEqual(tracks.output_frame(data, 48, active_bridges=set()), 48)
  self.assertEqual(tracks.timeline_frame(data, 53, active_bridges=set()), dict(frame=53, bridgeId=None))
  self.assertEqual(tracks.output_spans(data, active_bridges={'B'})[-1]['outputEnd'], 132)
  self.assertEqual(tracks.output_frame(data, 48, active_bridges={'B'}), 60)
  self.assertEqual(tracks.timeline_frame(data, 53, active_bridges={'B'}), dict(frame=48, bridgeId='B'))
  data_flf = copy.deepcopy(data)
  data_flf['bridges'] = [dict(before='B', mode='flf2va', frames=20)]
  self.assertEqual(tracks.output_spans(data_flf)[-1]['outputEnd'], 140)
  self.assertEqual(tracks.output_spans(data_flf, active_bridges=set())[-1]['outputEnd'], 120)
  self.assertEqual(tracks.output_spans(data_flf, active_bridges={'B'})[-1]['outputEnd'], 140)

  # Asymmetric cutaway end: v2 C ending at cut=48 ([0, 48)) occludes A->B bridge at cut-1=47
  end_at_cut = copy.deepcopy(FIXTURE)
  end_at_cut['boxes'][1]['start'] = 0  # C is [0, 48)
  end_at_cut['bridges'] = [dict(before='B', frames=12)]
  self.assertEqual(tracks.visible_clip_at(end_at_cut, 47), 'C')
  self.assertEqual(tracks.visible_clip_at(end_at_cut, 48), 'B')
  self.assertTrue(tracks.bridge_occluded(end_at_cut, 'B'))
  self.assertEqual(tracks.output_spans(end_at_cut)[-1]['outputEnd'], 120)

  # Disabled v2 cutaway does NOT occlude v1 bridge
  disabled_cut = copy.deepcopy(occluded)
  disabled_cut['boxes'][1]['disabled'] = True
  self.assertFalse(tracks.bridge_occluded(disabled_cut, 'B'))
  self.assertEqual(tracks.output_spans(disabled_cut)[-1]['outputEnd'], 132)

  # overlap_switch holding v1 B visible across cut=48 prevents v2 C starting at 48 from occluding B's bridge
  sw_hold_v1 = copy.deepcopy(FIXTURE)
  sw_hold_v1['boxes'][1]['start'] = 48  # C is [48, 96)
  sw_hold_v1['bridges'] = [dict(before='B', frames=12)]
  self.assertTrue(tracks.bridge_occluded(sw_hold_v1, 'B'))
  sw_hold_v1['overlap_switches'] = [dict(id='sw1', **{'from': 'B', 'to': 'C', 'at': 72, 'fade': 0, 'sound': 'screen'})]
  self.assertEqual(tracks.visible_clip_at(sw_hold_v1, 47), 'A')
  self.assertEqual(tracks.visible_clip_at(sw_hold_v1, 48), 'B')
  self.assertFalse(tracks.bridge_occluded(sw_hold_v1, 'B'))
  self.assertEqual(tracks.output_spans(sw_hold_v1)[-1]['outputEnd'], 132)

 def test_reconcile_overlap_switches_clamps_removes_and_supports_custom_duration(self):
  data = {
   'version': 1,
   'requires': [tracks.FEATURE],
   'tracks': [
    {'id': 'v1', 'type': 'video', 'name': 'Video 1'},
    {'id': 'v2', 'type': 'video', 'name': 'Video 2'},
   ],
   'boxes': [
    {'id': 'a', 'track': 'v1', 'start': 0, 'frames': 100, 'trim_out': 40, 'exact': True, 'cut': True, 'prompt': 'A'},
    {'id': 'b', 'track': 'v1', 'start': 40, 'frames': 60, 'exact': True, 'cut': True, 'prompt': 'B'},
    {'id': 'c', 'track': 'v2', 'start': 30, 'frames': 50, 'exact': True, 'cut': True, 'prompt': 'C'},
    {'id': 'd', 'track': 'v2', 'start': 80, 'frames': 20, 'exact': True, 'cut': True, 'prompt': 'D'},
   ],
   'overlap_switches': [
    # Valid overlap with custom duration is [30, 40) (10f). at=90, fade=12, invalid sound -> clamped.
    {'id': 'sw1', 'from': 'a', 'to': 'c', 'at': 90, 'fade': 12, 'sound': 'bogus'},
    # Conflicts with sw1 (shares 'c' on overlapping window [30, 40) vs [30, 40)) -> removed.
    {'id': 'sw_dup_win', 'from': 'a', 'to': 'c', 'at': 35, 'fade': 2, 'sound': 'screen'},
    # Duplicate ID -> removed.
    {'id': 'sw1', 'from': 'b', 'to': 'c', 'at': 50, 'fade': 2, 'sound': 'screen'},
    # Same track -> removed.
    {'id': 'sw_same', 'from': 'a', 'to': 'b', 'at': 35, 'fade': 0, 'sound': 'screen'},
    # Non-int / bool fade & at normalized on valid overlap [80, 100).
    {'id': 'sw2', 'from': 'b', 'to': 'd', 'at': True, 'fade': False, 'sound': 'b'},
   ],
  }
  visible = lambda box, _i: min(box['frames'], box.get('trim_out', box['frames']))
  summary = tracks.reconcile_overlap_switches(data, duration=visible)
  self.assertEqual(summary, {'clamped': 2, 'removed': 3, 'changed': True})
  self.assertEqual([sw['id'] for sw in data['overlap_switches']], ['sw1', 'sw2'])
  sw1, sw2 = data['overlap_switches']
  # For [30, 40), fade=10 gives min_at=35, max_at=35, so fade clamps 12 -> 10, at clamps 90 -> 35.
  self.assertEqual(sw1, {'id': 'sw1', 'from': 'a', 'to': 'c', 'at': 35, 'fade': 10, 'sound': 'screen'})
  # For [80, 100), non-int fade=False -> 0, non-int at=True -> (80+100)//2 = 90, sound='b' kept.
  self.assertEqual(sw2, {'id': 'sw2', 'from': 'b', 'to': 'd', 'at': 90, 'fade': 0, 'sound': 'b'})
  self.assertIs(type(sw2['fade']), int)
  self.assertIs(type(sw2['at']), int)
  tracks.validate_data(data, duration=visible)

  # Idempotent second call
  self.assertEqual(tracks.reconcile_overlap_switches(data, duration=visible), {'clamped': 0, 'removed': 0, 'changed': False})

  # Early return when no switches exist without adding key
  no_sw = {'version': 1, 'tracks': data['tracks'], 'boxes': data['boxes']}
  self.assertEqual(tracks.reconcile_overlap_switches(no_sw), {'clamped': 0, 'removed': 0, 'changed': False})
  self.assertNotIn('overlap_switches', no_sw)


class LegacyConversionTest(unittest.TestCase):
 def test_converting_to_tracks_keeps_every_layout_key(self):
  legacy=dict(version=1,boxes=[dict(id='A',frames=39,exact=True,cut=True,prompt='One.'),dict(id='B',frames=39,exact=True,cut=False,prompt='Two.'),
                               dict(id='C',frames=39,exact=True,cut=True,prompt='Three.')])
  converted=copy.deepcopy(legacy);converted['requires']=[tracks.FEATURE];converted['tracks']=[dict(id='v1',type='video',name='Video 1')]
  for box,start in zip(converted['boxes'],[0,39,78]):box.update(track='v1',start=start)
  before,after=rules.parse(json.dumps(legacy)),rules.parse(json.dumps(converted))
  self.assertEqual([rules.layout_key(before,i) for i in range(3)],[rules.layout_key(after,i) for i in range(3)])
  converted['boxes'][2]['start']=120
  moved=rules.parse(json.dumps(converted))
  self.assertEqual(rules.layout_key(before,2),rules.layout_key(moved,2))
  # Moving a clip overlapping a locked audio_clip DOES invalidate layout_key (B3)
  with_audio=copy.deepcopy(converted)
  with_audio['boxes'][2]['start']=78
  with_audio['tracks'].append(dict(id='a1',type='audio',name='Audio 1'))
  with_audio['audio_clips']=[dict(slot='audio1',track='a1',start=0,source_start=0,duration=10,
                                  file=dict(type='input',filename='bed.wav',subfolder=''),locked=True)]
  audio_before=rules.parse(json.dumps(with_audio))
  with_audio['boxes'][2]['start']=120
  audio_moved=rules.parse(json.dumps(with_audio))
  self.assertNotEqual(rules.layout_key(audio_before,2),rules.layout_key(audio_moved,2))

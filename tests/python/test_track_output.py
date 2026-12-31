import json
import os
import tempfile
import unittest
from pathlib import Path
import numpy as np
import torch
import av
from tests.continuity_support import enable_comfy_cpu
enable_comfy_cpu()
from h3_continuity import track_output,tracks,timeline as rules,media

def parsed():
 return rules.parse(json.dumps(dict(version=1,requires=[tracks.FEATURE],tracks=[dict(id='v1',type='video',name='Video 1'),dict(id='v2',type='video',name='Video 2')],boxes=[dict(id='A',track='v1',start=0,frames=90,exact=True,cut=True,prompt='A field.'),dict(id='B',track='v2',start=27,frames=33,exact=True,cut=True,prompt='A detail.') ])))
class TrackOutputTest(unittest.TestCase):
 def test_top_track_reveals_lower_through_gaps(self):
  spans=track_output.edit_list(parsed(),dict(segments=[]))
  self.assertEqual([(p['outputEnd']-p['outputStart'],p['sources'][0]['id']) for p in spans],[(27,'A'),(33,'B'),(30,'A')])
  self.assertEqual(spans[-1]['sources'][0]['first'],60)
 def test_fade_uses_existing_centered_weights_and_offsets(self):
  p=parsed();p.overlap_switches=[dict(id='sw',**{'from':'A','to':'B','at':40,'fade':6,'sound':'screen'})]
  spans=track_output.edit_list(p,dict(segments=[]));at40=next(s for s in spans if s['outputStart']==40)
  self.assertEqual([s['weight'] for s in at40['sources']],[.5,.5]);self.assertEqual([s['first'] for s in at40['sources']],[40,13])
 def test_real_output_contains_correct_source_pixels_and_duration(self):
  with tempfile.TemporaryDirectory() as folder:
   entries=[]
   for index,(name,count,channel) in enumerate([('A',90,0),('B',33,2)],1):
    images=torch.zeros(count,32,48,3);images[:,:,:,channel]=.7
    media.write_segment_video(os.path.join(folder,name+'.mp4'),images,24,16)
    entries.append(dict(index=index,stem=name,frames=count,context_frames=0,timeline=dict(box=name),video=dict(file=name+'.mp4',fps=24,frames=count)))
   record,notes=track_output.build(folder,'test',parsed(),dict(segments=entries),16,'full')
   self.assertTrue(record,notes)
   with av.open(os.path.join(folder,record['file'])) as container: frames=[f.to_ndarray(format='rgb24') for f in container.decode(video=0)]
   self.assertEqual(len(frames),90)
   self.assertEqual([int(frames[i].mean(axis=(0,1)).argmax()) for i in [0,26,27,59,60,89]],[0,0,2,2,0,0])
 def test_missing_upper_take_refuses_full_and_limits_so_far(self):
  spans=track_output.edit_list(parsed(),dict(segments=[]))
  self.assertEqual(spans[1]['sources'][0]['id'],'B')
  with tempfile.TemporaryDirectory() as folder:
   result,note=track_output.build(folder,'test',parsed(),dict(segments=[]),16,'full')
   self.assertIsNone(result);self.assertIn('A',note)

 def test_independent_text_lanes_reach_native_prompt_without_overwrite(self):
  p=parsed()
  def attachment(text):
   return dict(version=1,enabled=True,sync_audio=False,audio_slot='audio1',source_name='words.json',source_sha256='a'*64,start=0,source_start=0,duration=5,direction='Bottom left',cues=[dict(id='cue1',start=0,end=1,text=text)])
  p.text_lanes=[dict(track='t1',attachment=attachment('One')),dict(track='t2',attachment=attachment('Two'))]
  plan=rules.plan_box(p,0,39,False,256,256,'match',{}, {})
  self.assertIn('One',plan.prompt);self.assertIn('Two',plan.prompt)
  self.assertEqual(len(plan.text_window['cues']),2)
  self.assertEqual(rules.frame_text(p,0,0,39)['visible_text'],['One','Two'])

 def test_missing_upper_does_not_export_lower_as_complete(self):
  with tempfile.TemporaryDirectory() as folder:
   images=torch.zeros(90,32,48,3);images[:,:,:,0]=.7
   media.write_segment_video(os.path.join(folder,'A.mp4'),images,24,16)
   entry=dict(index=1,stem='A',frames=90,context_frames=0,timeline=dict(box='A'),video=dict(file='A.mp4',fps=24,frames=90))
   manifest=dict(segments=[entry])
   record,note=track_output.build(folder,'test',parsed(),manifest,16,'full')
   self.assertIsNone(record);self.assertIn('B',note)
   record,note=track_output.build(folder,'test',parsed(),manifest,16,'so_far')
   self.assertEqual(record['frames'],27);self.assertIn('B',note)
   record,note=track_output.build(folder,'test',parsed(),manifest,16,'partial')
   self.assertEqual(record['frames'],90);self.assertIn('B',note)
 def test_third_track_keeps_priority_over_switch_pair(self):
  p=parsed();p.tracks.append(dict(id='v3',type='video',name='Video 3'))
  p.boxes.append(rules.Box('C',10,'Close',1,True,'',''));p.exact.append(True)
  p.placements['C']=dict(id='C',track='v3',start=36,end=46)
  p.overlap_switches=[dict(id='sw',**{'from':'A','to':'B','at':40,'fade':6,'sound':'screen'})]
  spans=track_output.edit_list(p,dict(segments=[]))
  at40=next(s for s in spans if s['outputStart']<=40<s['outputEnd'])
  self.assertEqual(at40['sources'][0]['id'],'C')

 def test_materialized_status_uses_track_movie_and_clock(self):
  from h3_continuity import store,timeline_node,nodes
  from unittest import mock
  with tempfile.TemporaryDirectory() as folder:
   entries=[]
   for index,(name,count) in enumerate([('A',90),('B',33)],1):
    media.write_segment_video(os.path.join(folder,name+'.mp4'),torch.zeros(count,32,48,3),24,16)
    entries.append(dict(index=index,stem=name,frames=count,context_frames=0,timeline=dict(box=name),video=dict(file=name+'.mp4',fps=24,frames=count)))
   store.write_manifest(folder,dict(segments=entries))
   with mock.patch('h3_continuity.timeline_api.service.authorize_sequence',lambda *a,**k:None):
    status=timeline_node._status('test',folder,parsed(),store.load_manifest(folder),lambda i,e:True,materialize=True)
    nodes.wait_full_video(folder,30)
    status=timeline_node._status('test',folder,parsed(),store.load_manifest(folder),lambda i,e:True,materialize=True)
   self.assertIsNotNone(status['full_video']);self.assertEqual(status['seconds'],3.75)
   self.assertEqual(status['full_video_clock'],[[0,90,0,1]])

 def test_generated_audio_follows_visible_clip_and_lower_return_offset(self):
  from h3_continuity import store
  with tempfile.TemporaryDirectory() as folder:
   entries=[]
   for index,(name,count,value) in enumerate([('A',90,.1),('B',33,.6)],1):
    media.write_segment_video(os.path.join(folder,name+'.mp4'),torch.zeros(count,32,48,3),24,16)
    entry=dict(index=index,stem=name,frames=count,context_frames=0,audio_sample_rate=8000,timeline=dict(box=name),video=dict(file=name+'.mp4',fps=24,frames=count))
    store.save_segment(folder,entry,torch.zeros(1,24,1,1,1),torch.zeros(1,1),torch.full((2,round(count/24*8000)),value))
    entries.append(entry)
   record,note=track_output.build(folder,'test',parsed(),dict(segments=entries),16,'full')
   converter=av.AudioResampler(format='fltp',layout='stereo',rate=8000)
   with av.open(os.path.join(folder,record['file'])) as container:
    chunks=[p.to_ndarray() for f in container.decode(audio=0) for p in converter.resample(f)]
   chunks.extend(p.to_ndarray() for p in converter.resample(None));wave=np.concatenate(chunks,axis=1)
   for second,want in [(.5,.1),(1.5,.6),(3,.1)]:self.assertAlmostEqual(float(wave[:,int(second*8000):int((second+.1)*8000)].mean()),want,delta=.04)
   self.assertGreaterEqual(wave.shape[1],30000);self.assertLess(wave.shape[1],31024)
 def test_a_bridge_pushes_the_soundtrack_and_plays_its_own_sound(self):
  from unittest import mock
  from h3_continuity import store,audio_tracks
  # Once from the Timeline's start, once with half a second of no picture before the first clip.
  for lead in (0,12):
   p=rules.parse(json.dumps(dict(version=1,requires=[tracks.FEATURE],tracks=[dict(id='v1',type='video',name='Video 1')],
    boxes=[dict(id='A',track='v1',start=lead,frames=24,exact=True,cut=True,prompt='A field.'),dict(id='B',track='v1',start=lead+24,frames=24,exact=True,cut=True,prompt='A detail.')],
    bridges=[dict(before='B',frames=12,seed=1,prompt='A move.')])))
   with tempfile.TemporaryDirectory() as folder:
    entries=[]
    for index,name in enumerate(['A','B'],1):
     media.write_segment_video(os.path.join(folder,name+'.mp4'),torch.zeros(24,32,48,3),24,16)
     entries.append(dict(index=index,stem=name,frames=24,context_frames=0,timeline=dict(box=name),video=dict(file=name+'.mp4',fps=24,frames=24)))
    media.write_segment_video(os.path.join(folder,'bridge@B.mp4'),torch.zeros(12,32,48,3),24,16)
    bridge=dict(box='B',stem='bridge@B',frames=22,context_frames=5,played=12,audio_sample_rate=8000,timeline=dict(bridge='B'),video=dict(file='bridge@B.mp4',fps=24,frames=12))
    # The bridge's saved audio: its 5 carried frames, the 12 it plays, and 5 more.
    store.save_segment(folder,bridge,torch.zeros(1,24,1,1,1),torch.zeros(1,1),torch.cat([torch.zeros(2,1667),torch.full((2,4000),.6),torch.zeros(2,1667)],dim=1))
    # The song is at .1 until clip B starts on the Timeline and at .3 under clip B.
    cut=(lead+24)*8000//24
    song=torch.cat([torch.full((1,2,cut),.1),torch.full((1,2,8000),.3)],dim=2)
    clip=dict(slot='audio1',file=dict(filename='song.wav',type='input'),start=0,source_start=0,duration=(lead+48)/24)
    with mock.patch.object(audio_tracks,'marked',return_value=[clip]),mock.patch.object(audio_tracks,'soundtrack_sources',return_value=[]),mock.patch.object(audio_tracks,'read',return_value=dict(waveform=song,sample_rate=8000)):
     record,note=track_output.build(folder,'test',p,dict(segments=entries,bridges=[bridge]),16,'full')
    self.assertTrue(record,note);self.assertEqual(record['frames'],lead+60)
    converter=av.AudioResampler(format='fltp',layout='stereo',rate=8000)
    with av.open(os.path.join(folder,record['file'])) as container:
     chunks=[p.to_ndarray() for f in container.decode(audio=0) for p in converter.resample(f)]
    chunks.extend(p.to_ndarray() for p in converter.resample(None));wave=np.concatenate(chunks,axis=1)
    # The song from the Timeline's start (also where there is no picture), the bridge's own sound, then clip B's part of the song to the last frame.
    for second,want in [(.2,.1),(lead/24+.4,.1),(lead/24+1.2,.6),(lead/24+1.7,.3),(lead/24+2.3,.3)]:
     self.assertAlmostEqual(float(wave[:,int(second*8000):int((second+.1)*8000)].mean()),want,delta=.04,msg=(lead,second))
 def test_empty_picture_interval_is_black_and_bridges_pause_all_tracks(self):
  p=parsed();p.placements['A'].update(start=12,end=102);p.placements['B'].update(start=39,end=72)
  p.all_bridges=[dict(before='B',frames=12)];p.bridges=[dict(before='B',frames=12)]
  spans=track_output.edit_list(p,dict(segments=[],bridges=[dict(box='B',frames=12,context_frames=0,timeline=dict(mode='insert'))]))
  self.assertEqual(spans[0]['sources'],[]);self.assertEqual(spans[0]['outputEnd'],12)
  bridge=next(s for s in spans if s['bridgeId'])
  self.assertEqual((bridge['outputStart'],bridge['outputEnd']),(39,51))
  resumed=next(s for s in spans if s['outputStart']==51)
  self.assertEqual(resumed['sources'][0]['first'],0)

 def test_superseded_outputs_are_removed_and_recorded_ones_kept(self):
  with tempfile.TemporaryDirectory() as folder:
   for name in ['tracks@old.mp4','tracks@full.mp4','tracks@so.mp4','other.mp4']:Path(folder,name).write_bytes(b'x')
   track_output.discard_superseded(folder,dict(track_full=dict(file='tracks@full.mp4'),track_so_far=dict(file='tracks@so.mp4'),segments=[]))
   self.assertEqual(sorted(os.listdir(folder)),['other.mp4','tracks@full.mp4','tracks@so.mp4'])

 def test_output_writes_bt709_color_properties_and_converts_hdr_sources(self):
  from av.video.reformatter import ColorPrimaries, ColorRange, ColorTrc
  from comfy_api.latest._input_impl.video_types import BT2020_NCL
  from h3_continuity import color
  with tempfile.TemporaryDirectory() as folder:
   # Track v1 (A): sRGB neutral grey 0.6; Track v2 (B): HDR HLG carrying exact SDR-converted 0.6 grey.
   srgb_img = torch.full((90, 32, 48, 3), 0.6, dtype=torch.float32)
   hlg_img = color.convert(torch.full((33, 32, 48, 3), 0.6, dtype=torch.float32), 'sRGB', 'HDR')
   expected_hlg = float(hlg_img.mean())
   media.write_segment_video(os.path.join(folder, 'A.mp4'), srgb_img, 24, 16, color_space='sRGB')
   media.write_segment_video(os.path.join(folder, 'B.mp4'), hlg_img, 24, 16, color_space='HDR')
   entries = [
    dict(index=1, stem='A', frames=90, context_frames=0, timeline=dict(box='A'), video=dict(file='A.mp4', fps=24, frames=90, color_space='sRGB')),
    dict(index=2, stem='B', frames=33, context_frames=0, timeline=dict(box='B'), video=dict(file='B.mp4', fps=24, frames=33, color_space='HDR')),
   ]
   record, note = track_output.build(folder, 'test', parsed(), dict(segments=entries), 16, 'full')
   self.assertTrue(record, note)
   with av.open(os.path.join(folder, record['file'])) as container:
    stream = container.streams.video[0]
    ctx = stream.codec_context
    self.assertEqual(ctx.pix_fmt, 'yuv420p10le')
    self.assertEqual(ctx.colorspace, BT2020_NCL)
    self.assertEqual(ctx.color_primaries, ColorPrimaries.BT2020)
    self.assertEqual(ctx.color_trc, ColorTrc.ARIB_STD_B67)
    self.assertEqual(ctx.color_range, ColorRange.MPEG)
    frames = [f.reformat(format='rgb48le', src_colorspace='bt2020').to_ndarray().astype(np.float32) / 65535.0
              for f in container.decode(video=0)]
   self.assertEqual(len(frames), 90)
   # Both promoted sRGB track (frame 10) and native HDR track (frame 35) must match HLG-converted 0.6 grey with no jump.
   promoted_luma = float(frames[10].mean())
   native_hdr_luma = float(frames[35].mean())
   self.assertAlmostEqual(promoted_luma, expected_hlg, delta=0.025)
   self.assertAlmostEqual(native_hdr_luma, expected_hlg, delta=0.025)
   self.assertLess(abs(native_hdr_luma - promoted_luma), 0.02)

 def test_output_converts_hdr_pq_source_without_brightness_jump(self):
  from av.video.reformatter import ColorPrimaries, ColorRange, ColorTrc
  from comfy_api.latest._input_impl.video_types import BT2020_NCL
  from h3_continuity import color
  with tempfile.TemporaryDirectory() as folder:
   srgb_img = torch.full((90, 32, 48, 3), 0.5, dtype=torch.float32)
   pq_img = color.convert(torch.full((33, 32, 48, 3), 0.5, dtype=torch.float32), 'sRGB', 'HDR PQ')
   expected_pq = float(pq_img.mean())
   media.write_segment_video(os.path.join(folder, 'A.mp4'), srgb_img, 24, 16, color_space='sRGB')
   media.write_segment_video(os.path.join(folder, 'B.mp4'), pq_img, 24, 16, color_space='HDR PQ')
   entries = [
    dict(index=1, stem='A', frames=90, context_frames=0, timeline=dict(box='A'), video=dict(file='A.mp4', fps=24, frames=90, color_space='sRGB')),
    dict(index=2, stem='B', frames=33, context_frames=0, timeline=dict(box='B'), video=dict(file='B.mp4', fps=24, frames=33, color_space='HDR PQ')),
   ]
   record, note = track_output.build(folder, 'test', parsed(), dict(segments=entries), 16, 'full')
   self.assertTrue(record, note)
   with av.open(os.path.join(folder, record['file'])) as container:
    stream = container.streams.video[0]
    ctx = stream.codec_context
    self.assertEqual(ctx.pix_fmt, 'yuv420p10le')
    self.assertEqual(ctx.colorspace, BT2020_NCL)
    self.assertEqual(ctx.color_primaries, ColorPrimaries.BT2020)
    self.assertEqual(ctx.color_trc, ColorTrc.SMPTE2084)
    self.assertEqual(ctx.color_range, ColorRange.MPEG)
    frames = [f.reformat(format='rgb48le', src_colorspace='bt2020').to_ndarray().astype(np.float32) / 65535.0
              for f in container.decode(video=0)]
   promoted_luma = float(frames[10].mean())
   native_pq_luma = float(frames[35].mean())
   self.assertAlmostEqual(promoted_luma, expected_pq, delta=0.025)
   self.assertAlmostEqual(native_pq_luma, expected_pq, delta=0.025)
   self.assertLess(abs(native_pq_luma - promoted_luma), 0.02)

 def test_continuing_48fps_clips_preserve_rate_and_blend_overlap_seam(self):
  p = rules.parse(json.dumps(dict(
   version=1,
   requires=[tracks.FEATURE],
   tracks=[dict(id='v1', type='video', name='Video 1')],
   boxes=[
    dict(id='A', track='v1', start=0, frames=22, exact=True, cut=True, prompt='Opening.'),
    dict(id='B', track='v1', start=22, frames=17, exact=True, cut=False, prompt='Continuing.'),
   ],
  )))
  with tempfile.TemporaryDirectory() as folder:
   def frame_ramp(start, count):
    t = torch.arange(start, start + count, dtype=torch.float32).view(count, 1, 1, 1) / 50.0
    return (0.1 + t).expand(count, 32, 48, 3).clamp(0.0, 1.0)
   a_24 = frame_ramp(0, 22)
   b_ov_24 = frame_ramp(17, 5)
   b_new_24 = frame_ramp(22, 17)
   def interp(nat):
    seq = []
    for i in range(nat.shape[0]):
     seq.append(nat[i])
     seq.append(0.5 * (nat[i] + nat[i + 1]) if i + 1 < nat.shape[0] else nat[i])
    return torch.stack(seq, dim=0)
   a_48 = interp(a_24)
   b_full_48 = interp(torch.cat([b_ov_24, b_new_24], dim=0))
   b_ov_48 = b_full_48[:10]
   b_new_48 = b_full_48[10:]
   media.write_segment_video(os.path.join(folder, 'A.mp4'), a_48, 48, 12)
   media.write_segment_video(os.path.join(folder, 'B.mp4'), b_new_48, 48, 12)
   media.write_segment_video(os.path.join(folder, 'B_overlap.mp4'), b_ov_48, 48, 10)
   entries = [
    dict(index=1, stem='A', frames=22, context_frames=0, timeline=dict(box='A'),
         video=dict(file='A.mp4', fps=48, frames=44)),
    dict(index=2, stem='B', frames=22, context_frames=5, timeline=dict(box='B'),
         video=dict(file='B.mp4', fps=48, frames=34,
                    overlap=dict(file='B_overlap.mp4', frames=10, fps=48, color_space='sRGB'))),
   ]
   record, note = track_output.build(folder, 'test', p, dict(segments=entries), 12, 'full')
   self.assertTrue(record, note)
   self.assertEqual(record['fps'], 48)
   self.assertEqual(record['frames'], 39)
   with av.open(os.path.join(folder, record['file'])) as container:
    stream = container.streams.video[0]
    self.assertEqual(float(stream.average_rate), 48.0)
    frames = [f.to_ndarray(format='rgb24') for f in container.decode(video=0)]
   self.assertEqual(len(frames), 78)
   l42, l43, l44 = float(frames[42].mean()), float(frames[43].mean()), float(frames[44].mean())
   self.assertGreater(l43, l42 + 1.0)
   self.assertLess(l43, l44 - 1.0)

 def test_draft_quality_skips_seam_blending_and_uses_veryfast_preset(self):
  from unittest import mock
  from h3_continuity import store, nodes
  p = rules.parse(json.dumps(dict(
   version=1,
   requires=[tracks.FEATURE],
   tracks=[dict(id='v1', type='video', name='Video 1')],
   boxes=[
    dict(id='A', track='v1', start=0, frames=22, exact=True, cut=True, prompt='Opening.'),
    dict(id='B', track='v1', start=22, frames=17, exact=True, cut=False, prompt='Continuing.'),
   ],
  )))
  with tempfile.TemporaryDirectory() as folder:
   media.write_segment_video(os.path.join(folder, 'A.mp4'), torch.full((22, 32, 48, 3), 0.3), 24, 16)
   media.write_segment_video(os.path.join(folder, 'B.mp4'), torch.full((17, 32, 48, 3), 0.5), 24, 16)
   media.write_segment_video(os.path.join(folder, 'B_overlap.mp4'), torch.full((5, 32, 48, 3), 0.4), 24, 10)
   entries = [
    dict(index=1, stem='A', frames=22, context_frames=0, timeline=dict(box='A'), video=dict(file='A.mp4', fps=24, frames=22)),
    dict(index=2, stem='B', frames=22, context_frames=5, timeline=dict(box='B'),
         video=dict(file='B.mp4', fps=24, frames=17, overlap=dict(file='B_overlap.mp4', frames=5, fps=24, color_space='sRGB'))),
   ]
   store.write_manifest(folder, dict(segments=entries))
   presets = []
   orig_add = media._add_video_stream
   def spy_add(*args, **kwargs):
    presets.append(kwargs.get('preset', 'medium'))
    return orig_add(*args, **kwargs)
   with mock.patch.object(media, '_add_video_stream', side_effect=spy_add), \
        mock.patch.object(media, '_blend_continuation_seam', wraps=media._blend_continuation_seam) as spy_blend:
    record, building, note = track_output.ensure(folder, 'test', p, store.load_manifest(folder), 16, 'full', make=True, quality='draft')
    self.assertTrue(building or record is not None, note)
    nodes.wait_full_video(folder, 30)
   self.assertEqual(presets, ['veryfast'])
   spy_blend.assert_not_called()
   saved = store.load_manifest(folder)
   self.assertIn('track_draft', saved)
   self.assertNotIn('track_full', saved)
   self.assertFalse(track_output.state(folder, 'full', 'draft')['building'])

   # Master quality runs seam blending with medium preset and records under track_full.
   presets.clear()
   with mock.patch.object(media, '_add_video_stream', side_effect=spy_add), \
        mock.patch.object(media, '_blend_continuation_seam', wraps=media._blend_continuation_seam) as spy_blend:
    track_output.ensure(folder, 'test', p, store.load_manifest(folder), 16, 'full', make=True, quality='master')
    nodes.wait_full_video(folder, 30)
   self.assertEqual(presets, ['medium'])
   spy_blend.assert_called()
   self.assertIn('track_full', store.load_manifest(folder))

 def test_track_draft_uses_sequence_lock_and_does_not_overwrite_current_master(self):
  from unittest import mock
  from h3_continuity import store, nodes
  p = rules.parse(json.dumps(dict(
   version=1,
   requires=[tracks.FEATURE],
   tracks=[dict(id='v1', type='video', name='Video 1')],
   boxes=[
    dict(id='A', track='v1', start=0, frames=22, exact=True, cut=True, prompt='Opening.'),
    dict(id='B', track='v1', start=22, frames=17, exact=True, cut=False, prompt='Continuing.'),
   ],
  )))
  with tempfile.TemporaryDirectory() as folder:
   media.write_segment_video(os.path.join(folder, 'A.mp4'), torch.full((22, 32, 48, 3), 0.3), 24, 16)
   media.write_segment_video(os.path.join(folder, 'B.mp4'), torch.full((17, 32, 48, 3), 0.5), 24, 16)
   entries = [
    dict(index=1, stem='A', frames=22, context_frames=0, timeline=dict(box='A'), video=dict(file='A.mp4', fps=24, frames=22)),
    dict(index=2, stem='B', frames=22, context_frames=5, timeline=dict(box='B'), video=dict(file='B.mp4', fps=24, frames=17)),
   ]
   store.write_manifest(folder, dict(segments=entries))
   # Build master first so track_full is current.
   track_output.ensure(folder, 'test', p, store.load_manifest(folder), 16, 'full', make=True, quality='master')
   nodes.wait_full_video(folder, 30)
   self.assertIn('track_full', store.load_manifest(folder))
   # Now trigger draft build and verify it uses sequence_lock(folder) AND refuses to record track_draft over current master.
   locks_used = []
   real_seq_lock = nodes.sequence_lock
   def spy_lock(target):
    locks_used.append(target)
    return real_seq_lock(target)
   with mock.patch.object(nodes, 'sequence_lock', side_effect=spy_lock):
    track_output.ensure(folder, 'test', p, store.load_manifest(folder), 16, 'full', make=True, quality='draft')
    nodes.wait_full_video(folder, 30)
   self.assertIn(folder, locks_used, 'track_output worker must acquire per-sequence sequence_lock(folder)')
   saved = store.load_manifest(folder)
   self.assertIn('track_full', saved)
   self.assertNotIn('track_draft', saved, 'finishing draft must not add track_draft when track_full is already current')

 def test_all_srgb_output_preserves_bt709_8bit_h264(self):
  from av.video.reformatter import ColorPrimaries, ColorRange, ColorTrc
  from comfy_api.latest._input_impl.video_types import BT709_NCL
  with tempfile.TemporaryDirectory() as folder:
   media.write_segment_video(os.path.join(folder, 'A.mp4'), torch.full((90, 32, 48, 3), 0.6), 24, 16, color_space='sRGB')
   media.write_segment_video(os.path.join(folder, 'B.mp4'), torch.full((33, 32, 48, 3), 0.4), 24, 16, color_space='sRGB')
   entries = [
    dict(index=1, stem='A', frames=90, context_frames=0, timeline=dict(box='A'), video=dict(file='A.mp4', fps=24, frames=90, color_space='sRGB')),
    dict(index=2, stem='B', frames=33, context_frames=0, timeline=dict(box='B'), video=dict(file='B.mp4', fps=24, frames=33, color_space='sRGB')),
   ]
   record, note = track_output.build(folder, 'test', parsed(), dict(segments=entries), 16, 'full')
   self.assertTrue(record, note)
   with av.open(os.path.join(folder, record['file'])) as container:
    ctx = container.streams.video[0].codec_context
    self.assertEqual(ctx.name, 'h264')
    self.assertEqual(ctx.pix_fmt, 'yuv420p')
    self.assertEqual(ctx.colorspace, BT709_NCL)
    self.assertEqual(ctx.color_primaries, ColorPrimaries.BT709)
    self.assertEqual(ctx.color_trc, ColorTrc.IEC61966_2_1)
    self.assertEqual(ctx.color_range, ColorRange.MPEG)

 def test_hdr_and_hdr_pq_hevc_output_preserves_hevc_hvc1_10bit_bt2020(self):
  from av.video.reformatter import ColorPrimaries, ColorRange, ColorTrc
  from comfy_api.latest._input_impl.video_types import BT2020_NCL
  for space, expected_trc in [('HDR', ColorTrc.ARIB_STD_B67), ('HDR PQ', ColorTrc.SMPTE2084)]:
   with self.subTest(space=space), tempfile.TemporaryDirectory() as folder:
    media.write_segment_video(os.path.join(folder, 'A.mp4'), torch.full((90, 64, 64, 3), 0.65), 24, 18, color_space=space, codec='HEVC')
    media.write_segment_video(os.path.join(folder, 'B.mp4'), torch.full((33, 64, 64, 3), 0.45), 24, 18, color_space=space, codec='HEVC')
    entries = [
     dict(index=1, stem='A', frames=90, context_frames=0, timeline=dict(box='A'), video=dict(file='A.mp4', fps=24, frames=90, color_space=space, codec='HEVC')),
     dict(index=2, stem='B', frames=33, context_frames=0, timeline=dict(box='B'), video=dict(file='B.mp4', fps=24, frames=33, color_space=space, codec='HEVC')),
    ]
    record, note = track_output.build(folder, 'test', parsed(), dict(segments=entries), 18, 'full')
    self.assertTrue(record, note)
    with av.open(os.path.join(folder, record['file'])) as container:
     stream = container.streams.video[0]
     ctx = stream.codec_context
     self.assertEqual(ctx.name, 'hevc')
     self.assertEqual(ctx.codec_tag, 'hvc1')
     self.assertEqual(ctx.pix_fmt, 'yuv420p10le')
     self.assertEqual(ctx.colorspace, BT2020_NCL)
     self.assertEqual(ctx.color_primaries, ColorPrimaries.BT2020)
     self.assertEqual(ctx.color_trc, expected_trc)
     self.assertEqual(ctx.color_range, ColorRange.MPEG)
     frames = [f.reformat(format='rgb48le', src_colorspace='bt2020').to_ndarray().astype(np.float32) / 65535.0
               for f in container.decode(video=0)]
    self.assertEqual(len(frames), 90)
    self.assertAlmostEqual(float(frames[10].mean()), 0.65, delta=0.03)
    self.assertAlmostEqual(float(frames[35].mean()), 0.45, delta=0.03)

 def test_hdr_seam_blending_and_streaming_tail_keep_buffer_bound(self):
  from unittest import mock
  p = rules.parse(json.dumps(dict(
   version=1,
   requires=[tracks.FEATURE],
   tracks=[dict(id='v1', type='video', name='Video 1')],
   boxes=[
    dict(id='A', track='v1', start=0, frames=40, exact=True, cut=True, prompt='Opening.'),
    dict(id='B', track='v1', start=40, frames=20, exact=True, cut=False, prompt='Continuing.'),
   ],
  )))
  with tempfile.TemporaryDirectory() as folder:
   # Box A at 0.50 HLG; Box B slightly brighter at 0.54 (8% step -> within exposure gain bounds) with matching overlap.
   a_imgs = torch.full((40, 64, 64, 3), 0.50, dtype=torch.float32)
   b_ov = torch.full((5, 64, 64, 3), 0.54, dtype=torch.float32)
   b_new = torch.full((20, 64, 64, 3), 0.54, dtype=torch.float32)
   media.write_segment_video(os.path.join(folder, 'A.mp4'), a_imgs, 24, 14, color_space='HDR', codec='HEVC')
   media.write_segment_video(os.path.join(folder, 'B.mp4'), b_new, 24, 14, color_space='HDR', codec='HEVC')
   media.write_segment_video(os.path.join(folder, 'B_overlap.mp4'), b_ov, 24, 12, color_space='HDR', codec='HEVC')
   entries = [
    dict(index=1, stem='A', frames=40, context_frames=0, timeline=dict(box='A'),
         video=dict(file='A.mp4', fps=24, frames=40, color_space='HDR', codec='HEVC')),
    dict(index=2, stem='B', frames=25, context_frames=5, timeline=dict(box='B'),
         video=dict(file='B.mp4', fps=24, frames=20, color_space='HDR', codec='HEVC',
                    overlap=dict(file='B_overlap.mp4', frames=5, fps=24, color_space='HDR'))),
   ]
   yielded = 0
   encoded = 0
   max_in_flight = 0
   orig_track_frames = track_output._track_frames
   orig_rgb_to_frame = media._rgb_to_frame

   def spy_track_frames(*args, **kwargs):
    nonlocal yielded, max_in_flight
    for arr in orig_track_frames(*args, **kwargs):
     yielded += 1
     max_in_flight = max(max_in_flight, yielded - encoded)
     yield arr

   def spy_rgb_to_frame(*args, **kwargs):
    nonlocal encoded
    encoded += 1
    return orig_rgb_to_frame(*args, **kwargs)

   blend_calls = []
   orig_blend = media._blend_continuation_seam

   def spy_blend(tail, overlap, k, hdr, *args, **kwargs):
    blend_calls.append((len(tail), hdr))
    return orig_blend(tail, overlap, k, hdr, *args, **kwargs)

   with mock.patch.object(track_output, '_track_frames', side_effect=spy_track_frames), \
        mock.patch.object(media, '_rgb_to_frame', side_effect=spy_rgb_to_frame), \
        mock.patch.object(media, '_blend_continuation_seam', side_effect=spy_blend):
    record, note = track_output.build(folder, 'test', p, dict(segments=entries), 14, 'full')
   self.assertTrue(record, note)
   # At 24fps (k_mult=1), tail_keep == 3. In-flight decoded-but-unencoded frames must stay <= tail_keep (+1 current frame).
   self.assertLessEqual(max_in_flight, 4)
   self.assertEqual(blend_calls, [(3, True)])
   with av.open(os.path.join(folder, record['file'])) as container:
    stream = container.streams.video[0]
    self.assertEqual(stream.codec_context.pix_fmt, 'yuv420p10le')
    frames = [f.reformat(format='rgb48le', src_colorspace='bt2020').to_ndarray().astype(np.float32) / 65535.0
              for f in container.decode(video=0)]
   self.assertEqual(len(frames), 60)
   # Post-seam exposure decay pulls B's first frame (40) down toward A (0.50) and decays back toward B's native 0.54 by frame 59.
   l_seam_start = float(frames[40].mean())
   l_seam_end = float(frames[59].mean())
   self.assertLess(l_seam_start, l_seam_end - 0.015)

 def test_overlap_switch_dissolve_caches_load_waveform_per_segment(self):
  from unittest import mock
  from h3_continuity import store
  p = parsed()
  p.overlap_switches = [dict(id='sw', **{'from': 'A', 'to': 'B', 'at': 40, 'fade': 10, 'sound': 'screen'})]
  with tempfile.TemporaryDirectory() as folder:
   entries = []
   for index, (name, count, value) in enumerate([('A', 90, 0.15), ('B', 33, 0.55)], 1):
    media.write_segment_video(os.path.join(folder, name + '.mp4'), torch.zeros(count, 32, 48, 3), 24, 16)
    entry = dict(index=index, stem=name, frames=count, context_frames=0, audio_sample_rate=8000,
                 timeline=dict(box=name), video=dict(file=name + '.mp4', fps=24, frames=count))
    store.save_segment(folder, entry, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                       torch.full((2, round(count / 24 * 8000)), value))
    entries.append(entry)
   spans = track_output.edit_list(p, dict(segments=entries))
   # Confirm the dissolve actually expanded into many 1-frame rows.
   self.assertGreaterEqual(len(spans), 10)
   with mock.patch.object(store, 'load_waveform', wraps=store.load_waveform) as spy_load:
    record, note = track_output.build(folder, 'test', p, dict(segments=entries), 16, 'full')
   self.assertTrue(record, note)
   # Each unique segment ('A' and 'B') must be loaded from disk at most once despite 10+ dissolve rows.
   self.assertEqual(spy_load.call_count, 2)

 def test_hdr_missing_clip_slate_and_black_gap_render_without_clipping_or_errors(self):
  from av.video.reformatter import ColorPrimaries, ColorTrc
  from comfy_api.latest._input_impl.video_types import BT2020_NCL
  from h3_continuity import color
  p = parsed()
  p.placements['A'].update(start=12, end=102)
  p.placements['B'].update(start=39, end=72)
  with tempfile.TemporaryDirectory() as folder:
   hlg_img = color.convert(torch.full((90, 64, 64, 3), 0.6, dtype=torch.float32), 'sRGB', 'HDR')
   media.write_segment_video(os.path.join(folder, 'A.mp4'), hlg_img, 24, 16, color_space='HDR', codec='HEVC')
   entries = [
    dict(index=1, stem='A', frames=90, context_frames=0, timeline=dict(box='A'),
         video=dict(file='A.mp4', fps=24, frames=90, color_space='HDR', codec='HEVC')),
   ]
   record, note = track_output.build(folder, 'test', p, dict(segments=entries), 16, 'partial')
   self.assertTrue(record, note)
   self.assertIn('B', note)
   with av.open(os.path.join(folder, record['file'])) as container:
    ctx = container.streams.video[0].codec_context
    self.assertEqual(ctx.pix_fmt, 'yuv420p10le')
    self.assertEqual(ctx.colorspace, BT2020_NCL)
    self.assertEqual(ctx.color_primaries, ColorPrimaries.BT2020)
    self.assertEqual(ctx.color_trc, ColorTrc.ARIB_STD_B67)
    frames = [f.reformat(format='rgb48le', src_colorspace='bt2020').to_ndarray().astype(np.float32) / 65535.0
              for f in container.decode(video=0)]
   self.assertEqual(len(frames), 102)
   # Frame 0..11 is black gap -> near 0.0
   self.assertLess(float(frames[5].mean()), 0.02)
   # Frame 39..71 is missing-clip slate for B -> converted from sRGB to HLG (neither black nor clipped to 1.0)
   slate_mean = float(frames[50].mean())
   self.assertGreater(slate_mean, 0.05)
   self.assertLess(slate_mean, 0.85)

 def test_discard_superseded_removes_stale_track_stems_and_keeps_active_stems(self):
  with tempfile.TemporaryDirectory() as folder:
   for name in [
    'tracks@old.mp4', 'tracks@full.mp4',
    'test_tracks_deadbeef_stem_mix.wav', 'test_tracks_deadbeef_stem_generated.flac',
    'test_tracks_12345678_stem_mix.wav', 'test_stem_mix.wav', 'other.wav',
   ]:
    Path(folder, name).write_bytes(b'x')
   manifest = dict(
    track_full=dict(file='tracks@full.mp4', stems=[dict(file='test_tracks_12345678_stem_mix.wav')]),
    segments=[],
   )
   track_output.discard_superseded(folder, manifest)
   self.assertEqual(
    sorted(os.listdir(folder)),
    ['other.wav', 'test_stem_mix.wav', 'test_tracks_12345678_stem_mix.wav', 'tracks@full.mp4'],
   )

 def test_standalone_multitrack_stems_match_build_audio_and_prune_on_format_switch(self):
  from unittest import mock
  from h3_continuity import store, timeline_node
  p = parsed()
  p.placements['A'].update(start=6, end=96)
  p.placements['B'].update(start=33, end=66)
  p.overlap_switches = [dict(id='sw', **{'from': 'A', 'to': 'B', 'at': 45, 'fade': 6, 'sound': 'screen'})]
  with tempfile.TemporaryDirectory() as tmp:
   folder = os.path.join(tmp, 'demo_mt')
   os.makedirs(folder, exist_ok=True)
   entries = []
   for index, (name, count, value) in enumerate([('A', 90, 0.15), ('B', 33, 0.55)], 1):
    media.write_segment_video(os.path.join(folder, name + '.mp4'), torch.zeros(count, 32, 48, 3), 24, 16)
    entry = dict(index=index, stem=name, frames=count, context_frames=0, audio_sample_rate=8000,
                 timeline=dict(box=name), video=dict(file=name + '.mp4', fps=24, frames=count))
    store.save_segment(folder, entry, torch.zeros(1, 24, 1, 1, 1), torch.zeros(1, 1),
                       torch.full((2, round(count / 24 * 8000)), value))
    entries.append(entry)
   store.write_manifest(folder, dict(segments=entries))
   spec_wav = media.resolve_delivery_spec({'export_stems': True, 'stem_format': 'wav'}, default_crf=16, check_available=False)
   record, note = track_output.build(folder, 'demo_mt', p, store.load_manifest(folder), 16, 'full', delivery=spec_wav)
   self.assertTrue(record, note)
   build_mix_stem = next(s for s in record['stems'] if s['role'] == 'mix')
   with av.open(os.path.join(folder, build_mix_stem['file'])) as c:
    build_samples = sum(f.samples for f in c.decode(audio=0))
    resampler = av.AudioResampler(format='fltp', layout='stereo', rate=8000)
   with av.open(os.path.join(folder, build_mix_stem['file'])) as c:
    build_wave = np.concatenate([r.to_ndarray() for f in c.decode(audio=0) for r in resampler.resample(f)], axis=1)

   with mock.patch.object(timeline_node, 'read_request', return_value=(p, folder, {}, 5)), \
        mock.patch('h3_continuity.timeline_api.service.authorize_sequence', lambda *a, **k: None), \
        mock.patch.object(track_output, '_track_frames', side_effect=AssertionError('must not decode video')):
    res_wav = timeline_node.request_export_stems({'name': 'demo_mt', 'stem_format': 'wav'})
    self.assertTrue(res_wav['ok'], res_wav)
    mix_item = next(s for s in res_wav['stems'] if s['role'] == 'mix')
    self.assertEqual(mix_item['samples'], build_samples)
    resampler2 = av.AudioResampler(format='fltp', layout='stereo', rate=8000)
    with av.open(os.path.join(folder, mix_item['file'])) as c:
     standalone_wave = np.concatenate([r.to_ndarray() for f in c.decode(audio=0) for r in resampler2.resample(f)], axis=1)
    self.assertEqual(standalone_wave.shape, build_wave.shape)
    self.assertLess(float(np.max(np.abs(standalone_wave - build_wave))), 1e-4)

    # Switching to FLAC removes old standalone WAV stems while keeping track video stems
    res_flac = timeline_node.request_export_stems({'name': 'demo_mt', 'stem_format': 'flac'})
    self.assertTrue(res_flac['ok'], res_flac)
    self.assertFalse(os.path.exists(os.path.join(folder, 'demo_mt_stem_mix.wav')))
    self.assertTrue(os.path.exists(os.path.join(folder, 'demo_mt_stem_mix.flac')))
    self.assertTrue(os.path.exists(os.path.join(folder, build_mix_stem['file'])))


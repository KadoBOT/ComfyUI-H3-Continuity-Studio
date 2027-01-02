"""A recording that plays through inserted bridges: it runs on while a bridge plays, so every box after the bridge
hears it later by the bridge's time, and the full video plays it unbroken."""
import json
import unittest

import torch

from h3_continuity import audio_tracks, audio_windows, dialogue, timed_text, timeline
from .helpers import box, clip, cue, parse

RATE = 12000
THROUGH = audio_windows.THROUGH
SPANS = [dict(id='a', start=0, duration=4), dict(id='b', start=4, duration=4), dict(id='c', start=8, duration=4)]
BRIDGED = [SPANS[0], dict(SPANS[1], inserted=.5), dict(SPANS[2], inserted=1.0)]


def film(*clips, bridges=True, **extra):
    """Three 4 s boxes joined by cuts, with half a second of bridge before the second and the third."""
    requires = sorted({THROUGH for item in clips if item.get('through_bridges')}
                      | {audio_windows.FEATURE for item in clips if 'box_windows' in item})
    return parse([box('a', 96, exact=True), box('b', 96, cut=True, exact=True), box('c', 96, cut=True, exact=True)],
                 audio_clips=list(clips), requires=requires,
                 bridges=[dict(before='b', frames=12), dict(before='c', frames=12)] if bridges else [], **extra)


def song(**extra):
    return clip(start=0, source_start=0, duration=12, **extra)


def lane(**extra):
    """The song locked to its boxes."""
    item = song(**extra)
    item['box_windows'] = audio_windows.capture(item, SPANS, {'file': item['file']})
    return item


def ramp(seconds=14):
    return torch.arange(seconds * RATE, dtype=torch.float32).reshape(1, 1, -1) / (20 * RATE)


def parts(own=False):
    bridge = lambda: dict(frames=12, coverage=[], **({'own': (torch.full((1, RATE // 2), .25), RATE)} if own else {}))
    cover = lambda name: dict(frames=96, coverage=[dict(box=name, first=0, frames=96)])
    return [cover('a'), bridge(), cover('b'), bridge(), cover('c')]


def heard(windows):
    return [(w['box'], w['start'], w['source_start'], w['duration']) for w in windows]


class FileTest(unittest.TestCase):
    def test_the_setting_is_true_or_false_and_names_its_reader_feature(self):
        self.assertIn(THROUGH, timeline.REQUIRES)
        with self.assertRaisesRegex(ValueError, 'through_bridges must be true or false'):
            parse([box('a', 96)], audio_clips=[song(through_bridges='yes')], requires=[THROUGH])
        with self.assertRaisesRegex(ValueError, THROUGH):
            parse([box('a', 96)], audio_clips=[song(through_bridges=True)])
        parse([box('a', 96)], audio_clips=[song(through_bridges=False)])
        self.assertTrue(film(song(through_bridges=True)).audio_clips[0]['through_bridges'])

    def test_a_box_knows_the_bridge_time_inserted_before_it(self):
        self.assertEqual(timeline.audio_box_spans(film(song())), BRIDGED)
        self.assertEqual(timeline.audio_box_spans(film(song(), bridges=False)), SPANS)
        # A replacement bridge inserts no time.
        replaced = parse([box('a', 107), box('b', 107, cut=True)], audio_clips=[song()],
                         bridges=[dict(before='b', mode='replace', left=14, right=15)])
        self.assertFalse(any('inserted' in span for span in timeline.audio_box_spans(replaced)))


class HeardTest(unittest.TestCase):
    def test_each_box_after_a_bridge_hears_the_recording_later_by_the_bridge(self):
        expected = [('a', 0, 0, 4), ('b', 4, 4.5, 4), ('c', 8, 9.0, 4)]
        self.assertEqual(heard(audio_windows.resolve(song(through_bridges=True), BRIDGED)), expected)
        self.assertEqual(heard(audio_windows.resolve(lane(through_bridges=True), BRIDGED)), expected)
        # Left off, nothing moves; and without a bridge a clip that is not locked to boxes is still one window.
        self.assertEqual(heard(audio_windows.resolve(song(), BRIDGED)), [(None, 0, 0, 12)])
        self.assertEqual(heard(audio_windows.resolve(lane(), BRIDGED)), [('a', 0, 0, 4), ('b', 4, 4, 4), ('c', 8, 8, 4)])
        self.assertEqual(heard(audio_windows.resolve(song(through_bridges=True), SPANS)), [(None, 0, 0, 12)])

    def test_only_bridges_inside_the_recording_move_it(self):
        late = clip(start=5, source_start=2, duration=6, through_bridges=True)
        self.assertEqual(heard(audio_windows.resolve(late, BRIDGED)), [('b', 5, 2, 3), ('c', 8, 5.5, 3)])
        bound = dict(late, box_windows=audio_windows.capture(late, SPANS, {'file': late['file']}))
        self.assertEqual(heard(audio_windows.resolve(bound, BRIDGED)), [('b', 5, 2, 3), ('c', 8, 5.5, 3)])

    def test_a_box_is_given_the_later_sound_and_silence_past_the_end_of_the_file(self):
        source = {'audio1': dict(waveform=ramp(), sample_rate=RATE)}
        for recording in (song(through_bridges=True), lane(through_bridges=True)):
            parsed = film(recording)
            given = [audio_tracks.for_box(parsed, index, 0, source)['audio1']['waveform'] for index in range(3)]
            self.assertTrue(torch.equal(given[0], ramp()[..., :4 * RATE]))
            self.assertTrue(torch.equal(given[1], ramp()[..., round(4.5 * RATE):round(8.5 * RATE)]))
            self.assertTrue(torch.equal(given[2], ramp()[..., 9 * RATE:13 * RATE]))
            short = {'audio1': dict(waveform=ramp(10), sample_rate=RATE)}
            tail = audio_tracks.for_box(parsed, 2, 0, short)['audio1']['waveform']
            self.assertTrue(torch.equal(tail[..., :RATE], ramp()[..., 9 * RATE:10 * RATE]))
            self.assertEqual(tail[..., RATE:].count_nonzero().item(), 0)

    def test_the_boxes_after_a_bridge_are_outdated_until_rendered_with_the_later_sound(self):
        for make in (song, lane):
            plain, through = film(make()), film(make(through_bridges=True))
            self.assertEqual(timeline.layout_key(through, 0, 0), timeline.layout_key(plain, 0, 0))
            keys = [timeline.layout_key(through, index, 0) for index in (1, 2)]
            self.assertNotEqual(keys[0], timeline.layout_key(plain, 1, 0))
            self.assertNotEqual(keys[1], timeline.layout_key(plain, 2, 0))
            self.assertNotEqual(keys[0], keys[1])
            # Without a bridge the setting changes nothing.
            self.assertEqual([timeline.layout_key(film(make(through_bridges=True), bridges=False), index, 0) for index in range(3)],
                             [timeline.layout_key(film(make(), bridges=False), index, 0) for index in range(3)])

    def test_a_line_is_where_its_recording_is_heard(self):
        raw = dict(version=1, cues=[cue(start=5, end=6)])
        plain = next(iter(dialogue.projected(film(song(), dialogue=raw))))
        through = next(iter(dialogue.projected(film(song(through_bridges=True), dialogue=raw))))
        self.assertEqual([tuple(part[:2]) for part in plain['segments']], [(120, 144)])
        self.assertEqual([tuple(part[:2]) for part in through['segments']], [(108, 132)])


    def test_timed_text_synced_to_the_recording_follows_it(self):
        value = dict(version=1, source_name='words', source_sha256='0' * 64, enabled=True, sync_audio=True,
                     audio_slot='audio1', start=0, source_start=0, duration=12, direction='',
                     cues=[dict(id='x', start=5, end=6, text=' Hello')])
        for make, plain_ms, through_ms in ((song, 1000, 500), (lane, 1000, 500)):
            for recording, expected in ((make(), plain_ms), (make(through_bridges=True), through_ms)):
                parsed = film(recording)
                windows = timeline.resolved_audio(parsed)
                text = timed_text.project(value, parsed.audio_clips, 4, 96, placements=windows)
                self.assertEqual([item['start_ms'] for item in text['cues']], [expected])
                at = 4 + expected / 1000
                self.assertEqual([item['text'] for item in timed_text.active(value, parsed.audio_clips, at + .1, placements=windows)], [' Hello'])
                self.assertEqual(timed_text.active(value, parsed.audio_clips, at - .1, placements=windows), [])
        # The clock a Story check compares holds what each box hears, so ticking the setting is a change to it.
        clocks = [timed_text.clock(value, parsed.audio_clips, timeline.resolved_audio(parsed))
                  for parsed in (film(song()), film(song(through_bridges=True)))]
        self.assertNotIn('placements', clocks[0])
        self.assertEqual([w['source_start'] for w in clocks[1]['placements']], [0, 4.5, 9.0])


class FullVideoTest(unittest.TestCase):
    def play(self, clips, own=False):
        source = {item['slot']: dict(waveform=ramp(), sample_rate=RATE) for item in clips}
        return audio_tracks.place(clips, source, parts(own))[0]

    def test_the_recording_plays_unbroken_over_the_longer_video(self):
        for recording in (song(through_bridges=True, in_full_video=True), lane(through_bridges=True, in_full_video=True)):
            marked = audio_tracks.marked(film(recording))
            self.assertTrue(marked[0]['through_bridges'])
            windows = audio_windows.on_output(marked[0], marked[0]['windows'], parts())
            self.assertEqual([(w['start'], w['source_start'], w['duration']) for w in audio_windows.coalesce(windows)],
                             [(0, 0, 13)])
            # 13 seconds of video, 13 seconds of the recording: a second more of it than the Timeline holds.
            self.assertTrue(torch.equal(self.play(marked)[0], ramp()[0, 0, :13 * RATE]))
            # The bridge's own sound stays out while the recording plays over it.
            self.assertTrue(torch.equal(self.play(marked, own=True)[0], ramp()[0, 0, :13 * RATE]))

    def test_left_off_the_recording_still_stops_for_the_bridge(self):
        marked = audio_tracks.marked(film(song(in_full_video=True)))
        self.assertNotIn('through_bridges', marked[0])
        self.assertNotIn('windows', marked[0])
        out = self.play(marked)
        self.assertEqual(out[0, 4 * RATE:round(4.5 * RATE)].count_nonzero().item(), 0)
        self.assertTrue(torch.equal(out[0, round(4.5 * RATE):round(8.5 * RATE)], ramp()[0, 0, 4 * RATE:8 * RATE]))

    def test_a_bridge_the_recording_does_not_cross_keeps_its_own_sound(self):
        # It ends with the first box: the bridge after it is not inside it.
        short = clip(start=0, source_start=0, duration=4, through_bridges=True, in_full_video=True)
        # It starts on the third box: the bridge before it is not inside it.
        late = clip(slot='audio2', start=8, source_start=0, duration=4, through_bridges=True, in_full_video=True)
        marked = audio_tracks.marked(film(short, late))
        out, edge = self.play(marked, own=True), round(.004 * RATE)
        for start in (4, 8.5):
            first, last = round(start * RATE), round((start + .5) * RATE)
            self.assertTrue(torch.equal(out[0, first + edge:last - edge], torch.full((last - first - 2 * edge,), .25)))
        self.assertTrue(torch.equal(out[0, 9 * RATE + edge:], ramp()[0, 0, edge:4 * RATE]))

    def test_one_recording_playing_through_keeps_the_bridge_sound_out_for_all(self):
        through = song(through_bridges=True, in_full_video=True)
        stops = clip(slot='audio2', start=0, source_start=0, duration=12, in_full_video=True)
        marked = audio_tracks.marked(film(through, stops))
        alone = self.play(marked[:1])
        both = self.play(marked, own=True)
        bridge = slice(4 * RATE + 60, round(4.5 * RATE) - 60)
        self.assertTrue(torch.equal(both[0, bridge], alone[0, bridge]))

    def test_a_non_inserted_gap_is_not_backfilled_by_through_bridges(self):
        gap = [dict(frames=96, coverage=[dict(box='a', first=0, frames=96)]), dict(frames=12, coverage=[], inserted=False),
               dict(frames=96, coverage=[dict(box='b', first=0, frames=96)])]
        spans = [SPANS[0], dict(id='b', start=4.5, duration=4)]
        recording = clip(start=0, source_start=0, duration=8.5, through_bridges=True)
        recording['box_windows'] = audio_windows.capture(recording, spans, {'file': recording['file']})
        windows = audio_windows.on_output(recording, audio_windows.resolve(recording, spans), gap)
        self.assertEqual([(w['start'], w['source_start'], w['duration']) for w in audio_windows.coalesce(windows)],
                         [(0, 0, 4), (4.5, 4.5, 4)])
        recording.pop('through_bridges')
        self.assertEqual(len(audio_windows.coalesce(audio_windows.on_output(recording, audio_windows.resolve(recording, spans), gap))), 2)

    def test_disabled_adjacent_bridges_are_excluded_from_spans_and_output(self):
        parsed = parse(
            [
                box('b1', 72, exact=True),
                box('b2', 72, cut=True, exact=True, disabled=True),
                box('b3', 72, cut=True, exact=True),
            ],
            audio_clips=[clip(start=0, source_start=0, duration=9, through_bridges=True, in_full_video=True)],
            requires=['clip-edits-1', THROUGH, 'join-bridges-1'],
            bridges=[dict(before='b2', mode='flf2va', frames=48)],
        )
        spans = timeline.audio_box_spans(parsed)
        self.assertEqual(spans, [
            dict(id='b1', start=0, duration=3.0),
            dict(id='b2', start=3.0, duration=3.0),
            dict(id='b3', start=6.0, duration=3.0),
        ])
        self.assertEqual(timeline.base_audio_box_spans(parsed), spans)
        locked = dict(parsed.audio_clips[0], box_windows=audio_windows.capture(parsed.audio_clips[0], spans, {'file': parsed.audio_clips[0]['file']}))
        resolved = audio_windows.resolve(locked, spans)
        b3 = next(w for w in resolved if w['box'] == 'b3')
        self.assertEqual(b3['source_start'], 6.0)
        disabled_gap_parts = [
            dict(frames=72, coverage=[dict(box='b1', first=0, frames=72)], inserted=False),
            dict(frames=72, coverage=[], inserted=False),
            dict(frames=72, coverage=[dict(box='b3', first=0, frames=72)], inserted=False),
        ]
        out = audio_windows.coalesce(audio_windows.on_output(locked, resolved, disabled_gap_parts))
        self.assertEqual([(w['box'], w['start'], w['source_start'], w['duration']) for w in out],
                         [('b1', 0.0, 0.0, 3.0), ('b3', 6.0, 6.0, 3.0)])

    def test_a_locked_recording_that_plays_through_is_not_broken_by_the_bridge(self):
        self.assertEqual(len([problem for problem in dialogue.lock_conflicts(film(song(in_full_video=True, locked=True)))
                              if 'inserts' in problem]), 2)
        for recording in (song(through_bridges=True, in_full_video=True, locked=True),
                          lane(through_bridges=True, in_full_video=True, locked=True)):
            self.assertEqual(dialogue.lock_conflicts(film(recording)), [])

    def test_lock_conflicts_ignores_disabled_adjacent_consecutive_disabled_and_bypassed_bridges(self):
        disabled_tl = parse(
            [
                box('b1', 72, exact=True),
                box('b2', 72, cut=True, exact=True, disabled=True),
                box('b3', 72, cut=True, exact=True, disabled=True),
                box('b4', 72, cut=True, exact=True),
            ],
            audio_clips=[clip(start=0, source_start=0, duration=12, locked=True, in_full_video=True)],
            requires=['clip-edits-1', 'join-bridges-1'],
            bridges=[
                dict(before='b2', mode='flf2va', frames=48),
                dict(before='b3', mode='flf2va', frames=48),
                dict(before='b4', mode='flf2va', frames=48),
            ],
        )
        self.assertEqual(timeline.active_inserted_bridges(disabled_tl), [])
        self.assertEqual(dialogue.lock_conflicts(disabled_tl), [])
        self.assertFalse(any('inserted' in s for s in timeline.audio_box_spans(disabled_tl)))

        bypassed_tl = parse(
            [
                box('b1', 72, exact=True),
                box('b2', 72, cut=True, exact=True),
                box('b3', 72, cut=True, exact=True),
            ],
            audio_clips=[clip(start=0, source_start=0, duration=9, locked=True, in_full_video=True)],
            requires=['join-bridges-1'],
            bridges=[dict(before='b2', mode='flf2va', frames=48, bypass=True)],
        )
        self.assertEqual(timeline.active_inserted_bridges(bypassed_tl), [])
        self.assertEqual(dialogue.lock_conflicts(bypassed_tl), [])
        self.assertFalse(any('inserted' in s for s in timeline.audio_box_spans(bypassed_tl)))


if __name__ == '__main__':
    unittest.main()

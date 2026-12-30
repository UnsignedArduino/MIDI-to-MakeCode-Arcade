"""`timeline_split_tracks_for_unique_start_ticks`: no two events of a track may start
on the same tick, or the hardware sequencer silences the track until the song loops."""

import pytest
from helpers import FIXTURE_MIDI

from midi2mkcd import convert
from midi2mkcd.arcade.music_types import NoteEvent
from midi2mkcd.midi_to_song.models import AbsoluteCompleteChordWithTick
from midi2mkcd.midi_to_song.timeline.processor import (
    timeline_split_tracks_for_unique_start_ticks,
)


def chord(
    start: int, end: int, velocity: int = 100, *, is_drum: bool = False
) -> AbsoluteCompleteChordWithTick:
    return AbsoluteCompleteChordWithTick(
        start_tick=start,
        end_tick=end,
        notes=[40],
        velocity=velocity,
        instrument=0,
        is_drum=is_drum,
    )


def hardware_events_played(events: list[NoteEvent]) -> int:
    """
    How many of a track's events play in one pass of the song on hardware, going by
    `libs/mixer/sequencer.ts` in pxt-common-packages: each tick plays the current event
    if it starts on that tick, and advances once.
    """
    current = 0
    for tick in range(events[-1].start_tick + 1):
        if current < len(events) and events[current].start_tick == tick:
            current += 1
    return current


def test_no_tracks() -> None:
    assert timeline_split_tracks_for_unique_start_ticks([]) == []


def test_track_with_unique_start_ticks_is_unchanged() -> None:
    # overlapping is fine as long as the start ticks differ
    track = [chord(0, 50), chord(10, 20), chord(20, 30)]
    assert timeline_split_tracks_for_unique_start_ticks([track]) == [track]


@pytest.mark.parametrize("is_drum", [False, True])
def test_shared_start_ticks_go_to_extra_tracks(is_drum: bool) -> None:
    a, b, c = (chord(0, 10, v, is_drum=is_drum) for v in (100, 80, 60))
    d = chord(10, 20, is_drum=is_drum)
    e, f = (chord(20, 30, v, is_drum=is_drum) for v in (100, 80))
    # extra tracks are reused, and later chords go back to the first one
    assert timeline_split_tracks_for_unique_start_ticks([[a, b, c, d, e, f]]) == [
        [a, d, e],
        [b, f],
        [c],
    ]


def test_tracks_are_split_separately() -> None:
    a, b, c = chord(0, 10), chord(0, 20), chord(0, 30)
    assert timeline_split_tracks_for_unique_start_ticks([[a, b], [c]]) == [
        [a],
        [b],
        [c],
    ]


def test_every_fixture_event_plays_on_hardware() -> None:
    # the fixture's drums have kicks and quieter hi-hats on the same tick
    tracks = convert(FIXTURE_MIDI).song.tracks
    for track in tracks:
        starts = [event.start_tick for event in track.notes]
        assert starts == sorted(set(starts))
        assert hardware_events_played(track.notes) == len(track.notes)
    assert sum(len(track.notes) for track in tracks) == 34

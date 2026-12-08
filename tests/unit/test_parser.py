from mido import Message, MetaMessage, MidiFile, MidiTrack

from midi2mkcd.midi_to_song.timeline.parser import (
    find_ignored_instrument_changes,
    timeline_build,
    timeline_find_instrument_data,
)


def make_midi(*tracks: list[Message | MetaMessage]) -> MidiFile:
    mid = MidiFile(type=1, ticks_per_beat=480)
    for messages in tracks:
        mid.tracks.append(MidiTrack(messages))
    return mid


def setup(channel: int, program: int, port: int) -> list[Message | MetaMessage]:
    """One channel's setup block the way MuseScore writes it: midi_port after."""
    return [
        Message("program_change", channel=channel, program=program),
        Message("control_change", channel=channel, control=7, value=100),
        MetaMessage("midi_port", port=port),
    ]


def notes(channel: int, at: int = 480) -> list[Message | MetaMessage]:
    return [
        Message("note_on", channel=channel, note=60, velocity=80, time=at),
        Message("note_off", channel=channel, note=60, velocity=0, time=240),
    ]


def programs_played(mid: MidiFile) -> dict[tuple[int, int], set[int]]:
    """(port, channel) -> programs its note-ons play with."""
    played: dict[tuple[int, int], set[int]] = {}
    for m in timeline_find_instrument_data(timeline_build(mid)):
        if m.msg.type == "note_on":
            played.setdefault((m.port, m.msg.channel), set()).add(m.instrument)
    return played


def musescore_collision() -> MidiFile:
    # "Stimme" plays ch0 as Choir Aahs; "Kontrabass" plays ch14 and its unused
    # tremolo channel wraps onto ch0 in the same port, set at the same tick
    return make_midi(
        [MetaMessage("track_name", name="Stimme"), *setup(0, 52, 0), *notes(0)],
        [
            MetaMessage("track_name", name="Kontrabass"),
            *setup(14, 48, 0),
            *setup(0, 44, 0),
            *notes(14),
        ],
    )


def test_the_track_that_plays_a_channel_keeps_its_program() -> None:
    assert programs_played(musescore_collision()) == {(0, 0): {52}, (0, 14): {48}}


def test_ignored_changes_say_what_was_kept() -> None:
    (change,) = find_ignored_instrument_changes(musescore_collision())
    assert (change.track, change.track_name, change.kind, change.value) == (
        1,
        "Kontrabass",
        "program",
        44,
    )
    assert (change.port, change.channel, change.tick, change.time) == (0, 0, 0, 0.0)
    assert (change.kept_track, change.kept_track_name, change.kept_value) == (
        0,
        "Stimme",
        52,
    )


def test_collisions_on_a_later_port_use_the_prescanned_port() -> None:
    # The setup block comes before the track's first midi_port, as in MuseScore
    mid = make_midi(
        [*setup(1, 0, 1), *notes(1)],
        [*setup(15, 33, 1), *setup(1, 37, 1), *notes(15)],
        [*setup(1, 48, 0), *notes(1)],  # same channel on port 0: no collision
    )
    assert programs_played(mid) == {(1, 1): {0}, (1, 15): {33}, (0, 1): {48}}
    assert [c.value for c in find_ignored_instrument_changes(mid)] == [37]


def test_bank_selects_are_resolved_the_same_way() -> None:
    mid = make_midi(
        [Message("control_change", channel=3, control=0, value=127), *notes(3)],
        [Message("control_change", channel=3, control=0, value=0), *notes(4)],
    )
    (change,) = find_ignored_instrument_changes(mid)
    assert (change.kind, change.value, change.kept_value) == ("bank select MSB", 0, 127)


def test_program_changes_at_different_ticks_are_kept() -> None:
    # A DAW reusing a channel: a setup track with no notes sets ch0 first, then the
    # playing track changes it later; both changes apply
    mid = make_midi(
        [Message("program_change", channel=0, program=40)],
        [
            *notes(0),
            Message("program_change", channel=0, program=73),
            *notes(0, at=0),
        ],
    )
    assert find_ignored_instrument_changes(mid) == []
    assert programs_played(mid) == {(0, 0): {40, 73}}


def test_a_setup_track_without_competition_still_applies() -> None:
    mid = make_midi([Message("program_change", channel=0, program=19)], notes(0))
    assert find_ignored_instrument_changes(mid) == []
    assert programs_played(mid) == {(0, 0): {19}}


def test_same_tick_changes_in_one_track_stay_last_wins() -> None:
    mid = make_midi(
        [
            Message("program_change", channel=0, program=27),
            Message("program_change", channel=0, program=0),
            *notes(0),
        ]
    )
    assert find_ignored_instrument_changes(mid) == []
    assert programs_played(mid) == {(0, 0): {0}}


def test_nothing_is_ignored_when_both_or_neither_track_plays() -> None:
    both = make_midi(
        [Message("program_change", channel=0, program=1), *notes(0)],
        [Message("program_change", channel=0, program=2), *notes(0)],
    )
    neither = make_midi(
        [Message("program_change", channel=0, program=1), *notes(1)],
        [Message("program_change", channel=0, program=2), *notes(2)],
    )
    assert find_ignored_instrument_changes(both) == []
    assert find_ignored_instrument_changes(neither) == []
    assert programs_played(both) == {(0, 0): {2}}


def test_matching_values_are_not_reported() -> None:
    mid = make_midi(
        [Message("program_change", channel=0, program=5), *notes(0)],
        [Message("program_change", channel=0, program=5), *notes(1)],
    )
    assert find_ignored_instrument_changes(mid) == []


def test_times_follow_tempo_changes() -> None:
    # 1 beat at 120 BPM (0.5 s), then 60 BPM: tick 960 is 0.5 + 1.0 s
    mid = make_midi(
        [
            MetaMessage("set_tempo", tempo=500000),
            MetaMessage("set_tempo", tempo=1000000, time=480),
        ],
        [Message("program_change", channel=0, program=1, time=960), *notes(0)],
        [Message("program_change", channel=0, program=2, time=960), *notes(1)],
    )
    (change,) = find_ignored_instrument_changes(mid)
    assert change.time == 1.5

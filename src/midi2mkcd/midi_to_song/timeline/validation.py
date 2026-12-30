import logging

from midi2mkcd.arcade.music_types import Song
from midi2mkcd.errors import SongConstraintError
from midi2mkcd.midi_to_song import (
    AbsoluteCompleteLyricWithTick,
    InstrumentParameterMapping,
)
from midi2mkcd.midi_to_song.models import AbsoluteCompleteChordWithTick

logger = logging.getLogger(__name__)


def timeline_checks(
    song: Song,
    timeline: list[list[AbsoluteCompleteChordWithTick]],
    mapping: InstrumentParameterMapping,
) -> None:
    """
    Run some basic checks on the timeline to verify assumptions before mapping to the
    MakeCode Arcade dataclasses.

    :param song: The MakeCode Arcade `Song` object that will be added to, with the
     correctly configured BPM and TPM.
    :param timeline: A list of lists of `AbsoluteCompleteChordWithTick` objects.
    :param mapping: An `InstrumentParameterMapping` object, loaded from
     `load_instrument_params`.
    :raises SongConstraintError: If the song cannot fit MakeCode Arcade's format.
    :raises RuntimeError: If an internal invariant is violated (a bug).
    """
    logger.debug("Running checks on the timeline")
    # Track count must be less than 256
    if len(timeline) > 255:
        raise SongConstraintError(
            f"Too many tracks in the timeline! (max of 255, found "
            f"{len(timeline)}) Reduce polyphony or unique instruments."
        )
    for track in timeline:
        if len(track) == 0:
            raise SongConstraintError("Empty track in the timeline!")
        track_is_drum = track[0].is_drum
        # Sort by start tick as required, just in case
        track.sort(key=lambda c: c.start_tick)
        # Chords must start on different ticks, otherwise the track goes silent on
        # hardware (see timeline_split_tracks_for_unique_start_ticks)
        if len({chord.start_tick for chord in track}) != len(track):
            raise RuntimeError(
                "Found chords with the same start tick in a track! (please report)"
            )
        # The start and end ticks must be less than 65536
        highest_tick = max(
            [chord.start_tick for chord in track] + [chord.end_tick for chord in track]
        )
        if highest_tick > 65535:
            raise SongConstraintError(
                f"Chord start or end tick is too high! (max of 65535, "
                f"found {highest_tick}) Decrease song length or reduce "
                f"BPM/TPB at the cost of worse timing."
            )
        # The encoded note events must fit in the 16-bit note byte length field
        # (5 bytes header + 1 byte per note for each chord)
        note_byte_length = sum(5 + len(chord.notes) for chord in track)
        if note_byte_length > 65535:
            raise SongConstraintError(
                f"Track's note events are too large to encode! (max of "
                f"65535 bytes, found {note_byte_length} bytes) Reduce "
                f"polyphony or song length."
            )
        # The highest and lowest notes must fit within 64 notes of an integer octave
        # offset for melodic instruments
        if not track_is_drum:
            highest_note = max(max(chord.notes) for chord in track)
            lowest_note = min(min(chord.notes) for chord in track)

            def octave_offset_work(
                octave: int, lowest: int = lowest_note, highest: int = highest_note
            ) -> bool:
                return (((octave - 2) * 12) <= lowest) and (
                    highest <= ((octave - 2) * 12 + 63)
                )

            if not any(octave_offset_work(o) for o in range(10)):
                raise RuntimeError("Track range too big to fit! (please report)")
        # Chord must have less than 256 notes
        max_chord_polyphony = max(len(chord.notes) for chord in track)
        if max_chord_polyphony > 255:
            raise SongConstraintError(
                f"Chord has too many notes! (max of 255, found {max_chord_polyphony})"
            )
        # Chords must last at least 1 tick
        min_chord_duration = min(chord.end_tick - chord.start_tick for chord in track)
        if min_chord_duration < 1:
            raise RuntimeError(
                f"Chord violated minimum duration time! (min of 1 tick, "
                f"found {min_chord_duration} ticks, please report)"
            )
        # All chords must have the same instrument if melodic or all chords must be
        # marked as drums in a drum track
        if track_is_drum:
            if any(not chord.is_drum for chord in track):
                raise RuntimeError(
                    "Found non drum chord in drum track! (please report)"
                )
        else:
            instruments = {chord.instrument for chord in track}
            if len(instruments) > 1:
                raise RuntimeError(
                    f"Track has more than one instrument! (found "
                    f"{len(instruments)}, please report)"
                )
        # Ensure attack < gate length + release in the amp envelope for all chords,
        # otherwise a bug is triggered and the simulator freezes (see
        # https://github.com/microsoft/pxt/pull/11352)
        if not track_is_drum:
            instrument = mapping.melodic_instruments[track[0].instrument]
            attack = instrument.amp_envelope.attack
            release = instrument.amp_envelope.release
            ms_per_tick = (60 / song.beats_per_minute) / song.ticks_per_beat * 1000
            chord_times = (
                round((chord.end_tick - chord.start_tick) * ms_per_tick)
                for chord in track
            )
            if any(
                (not (attack < (chord_time + release))) for chord_time in chord_times
            ):
                raise RuntimeError(
                    "Found chord where instrument's attack time >= "
                    "gate length + release time! (please report)"
                )

    logger.debug("Timeline passes all checks")


def timeline_lyrics_checks(
    song: Song,
    timeline: list[list[AbsoluteCompleteChordWithTick]],
    timeline_lyrics: list[AbsoluteCompleteLyricWithTick],
) -> None:
    """
    Run some basic checks on the timeline lyrics to verify assumptions before mapping to
    the MakeCode Arcade dataclasses.

    :param song: The MakeCode Arcade `Song` object that will be added to, with the
     correctly configured BPM and TPM.
    :param timeline: A list of lists of `AbsoluteCompleteChordWithTick` objects.
    :param timeline_lyrics: A list of lists of `AbsoluteCompleteLyricWithTick` objects.
    :raises SongConstraintError: If any violations are detected.
    """
    # logger.debug("Running checks on the timeline lyrics")

    # As of right now, there are no theoretical ways that the lyrics can really break
    # song export, and therefore is empty
    logger.debug("No checks implemented for timeline lyrics, skipping")

    # logger.debug("Timeline lyrics passes all checks")

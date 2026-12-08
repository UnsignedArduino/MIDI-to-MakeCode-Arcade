import logging
from collections import defaultdict
from collections.abc import Callable

from mido import Message, MidiFile, MidiTrack, tick2second

from midi2mkcd.midi_to_song import AbsoluteTimeLyric
from midi2mkcd.midi_to_song.models import (
    AbsoluteCompleteNote,
    AbsoluteTickMessage,
    AbsoluteTimeMessage,
    AbsoluteTimeMessageWithInstrument,
    ChannelState,
    DrumDeterminationSource,
    IgnoredInstrumentChange,
    InstrumentChangeKind,
)
from midi2mkcd.utils.strings import decode_lyric_text

logger = logging.getLogger(__name__)


def timeline_build(midi_song: MidiFile) -> list[AbsoluteTimeMessage]:
    """
    Look through all tracks and convert MIDI's delta tick time to absolute time in
    seconds while keeping track of tempo and port changes.

    :param midi_song: `MidiFile` object.
    :return: A list of `AbsoluteTimeMessage` objects, which hold time, their original
     track, and the MIDI message itself. It is sorted by time in ascending order and
     filters out unneeded messages.
    """
    # Gather tracks and convert to absolute time
    # Unfortunately we can't simply just merge all the tracks because if channel 0 on
    # track 0 was a piano and channel 0 on track 1 was a flute, then they collide
    # We must keep them separate and build our own global absolute timeline afterward
    # Additionally, we must keep track of tempo changes and port changes

    logger.debug("Building global absolute timeline of MIDI messages")

    # First gather all messages with their relative ticks, and convert to absolute ticks
    # We need to do this in passes because some messages are globally effective while
    # some others are restricted to a track only
    logger.debug("Convert relative ticks to absolute ticks and sort")
    all_msgs_with_abs_ticks: list[AbsoluteTickMessage] = []
    for i, track in enumerate(midi_song.tracks):
        abs_tick = 0
        for j, msg in enumerate(track):
            abs_tick += msg.time
            all_msgs_with_abs_ticks.append(
                AbsoluteTickMessage(tick=abs_tick, track=i, msg=msg, msg_idx=j)
            )
    # Update the sort, time first, then track, then order within the track
    all_msgs_with_abs_ticks.sort(key=lambda m: (m.tick, m.track, m.msg_idx))

    # Now we can convert absolute ticks to absolute time, but we need to keep track of
    # tempo changes and MIDI port changes as well (they are also chronological)
    logger.debug(
        "Convert absolute ticks to absolute time and track tempo and port changes"
    )
    global_timeline: list[AbsoluteTimeMessage] = []
    ticks_per_beat = midi_song.ticks_per_beat
    msgs_skipped = 0

    current_tempo = 500000  # the default
    current_abs_time = 0.0  # in seconds (*_time is seconds)
    last_abs_ticks = 0  # in MIDI ticks (*_ticks is MIDI ticks)

    track_ports = _initial_track_ports(midi_song)

    ignored = find_ignored_instrument_changes(midi_song)
    for change in ignored:
        logger.info(
            f"Ignoring {change.kind} {change.value} from track {change.track} "
            f"({change.track_name!r}) on port {change.port} channel "
            f"{change.channel + 1} at {change.time:.2f}s: track {change.kept_track} "
            f"({change.kept_track_name!r}) plays there and sets "
            f"{change.kept_value} at the same time"
        )
    ignored_msgs = {(change.track, change.msg_idx) for change in ignored}

    for item in all_msgs_with_abs_ticks:
        msg = item.msg
        track_idx = item.track
        abs_ticks = item.tick
        # print(f"{abs_ticks}: {msg}")

        delta_ticks = abs_ticks - last_abs_ticks
        if delta_ticks > 0:
            delta_time = tick2second(delta_ticks, ticks_per_beat, current_tempo)
            current_abs_time += delta_time
        last_abs_ticks = abs_ticks

        if msg.type == "set_tempo":
            current_tempo = msg.tempo
        elif msg.type == "midi_port":
            track_ports[track_idx] = msg.port
        elif (track_idx, item.msg_idx) in ignored_msgs:
            msgs_skipped += 1
        # Keep note on/off, program change, sysex, control change (only if control is 0
        # or 32 which is the bank select MSB/LSB), and lyrics
        elif msg.type in (
            "note_on",
            "note_off",
            "program_change",
            "sysex",
            "lyrics",
        ) or (msg.type == "control_change" and msg.control in (0, 32)):
            global_timeline.append(
                AbsoluteTimeMessage(
                    time=current_abs_time,
                    port=track_ports[track_idx],
                    msg=msg,
                    track=track_idx,
                )
            )
        else:
            msgs_skipped += 1
    logger.debug(
        f"Global timeline has {len(global_timeline)} messages (skipped "
        f"{msgs_skipped}), total song length of {global_timeline[-1].time}s"
    )

    return global_timeline


def _initial_track_ports(midi_song: MidiFile) -> dict[int, int]:
    """
    The port each track starts on: that of its first midi_port message, or 0.

    Although technically we shouldn't need to do this, some notation software (notably
    MuseScore in my testing) writes midi_port after the first batch of CCs and PCs in
    every track instead of before, and so CCs and PCs would go to port 0 while the note
    data goes to another port. This sets up a default port that usually works.
    """
    track_ports = {i: 0 for i in range(len(midi_song.tracks))}
    for i, track in enumerate(midi_song.tracks):
        for msg in track:
            if msg.type == "midi_port":
                track_ports[i] = msg.port
                break
    return track_ports


def _instrument_change(msg: Message) -> tuple[InstrumentChangeKind, int] | None:
    """The kind and value of a program change or bank select, else None."""
    if msg.type == "program_change":
        return "program", msg.program
    if msg.type == "control_change" and msg.control == 0:
        return "bank select MSB", msg.value
    if msg.type == "control_change" and msg.control == 32:
        return "bank select LSB", msg.value
    return None


def timeline_track_names(midi_song: MidiFile) -> list[str | None]:
    """
    The name of each track, decoded like lyrics are.

    :param midi_song: `MidiFile` object.
    :return: Each track's first track_name, or None if it has none.
    """
    names = [_track_name(track) for track in midi_song.tracks]
    return [None if name is None else decode_lyric_text(name) for name in names]


def _track_name(track: MidiTrack) -> str | None:
    for msg in track:
        if msg.type == "track_name":
            return str(msg.name)
    return None


def _tick_to_seconds(midi_song: MidiFile) -> Callable[[int], float]:
    """A function from absolute tick to seconds, following every track's tempo
    changes the way `timeline_build` does."""
    changes: list[tuple[int, int, int, int]] = []  # (tick, track, index, tempo)
    for i, track in enumerate(midi_song.tracks):
        tick = 0
        for j, msg in enumerate(track):
            tick += msg.time
            if msg.type == "set_tempo":
                changes.append((tick, i, j, msg.tempo))
    changes.sort()
    ticks_per_beat = midi_song.ticks_per_beat

    def convert(tick: int) -> float:
        seconds, last_tick, tempo = 0.0, 0, 500000
        for change_tick, _, _, new_tempo in changes:
            if change_tick >= tick:
                break
            seconds += tick2second(change_tick - last_tick, ticks_per_beat, tempo)
            last_tick, tempo = change_tick, new_tempo
        return seconds + float(tick2second(tick - last_tick, ticks_per_beat, tempo))

    return convert


def find_ignored_instrument_changes(
    midi_song: MidiFile,
) -> list[IgnoredInstrumentChange]:
    """
    Find program changes and bank selects that clobber another track's at the same
    tick on a channel only the other track plays, so `timeline_build` skips them.

    MuseScore gives every articulation of an instrument (pizzicato, tremolo, muted
    guitar...) its own channel, and in a big score wraps them onto channels another
    instrument already plays on in the same port. All of their program changes are
    at tick 0, so which one wins depends on track order, and e.g. the voice plays
    as tremolo strings. The order of simultaneous events in different tracks isn't
    defined anyway, so preferring the track that plays there is a safe tie-break:
    program changes at different ticks (a DAW reusing a channel over time) and
    several at the same tick from the same track are left alone.

    :param midi_song: `MidiFile` object.
    :return: The changes to skip, in track order.
    """
    initial_ports = _initial_track_ports(midi_song)
    # (port, channel) -> tracks that play a note there
    players: dict[tuple[int, int], set[int]] = defaultdict(set)
    # (tick, port, channel, kind) -> [(track, message index, value)], in file order
    changes: dict[
        tuple[int, int, int, InstrumentChangeKind], list[tuple[int, int, int]]
    ] = defaultdict(list)
    for i, track in enumerate(midi_song.tracks):
        port = initial_ports[i]
        tick = 0
        for j, msg in enumerate(track):
            tick += msg.time
            if msg.type == "midi_port":
                port = msg.port
            elif msg.type == "note_on" and msg.velocity > 0:
                players[(port, msg.channel)].add(i)
            elif (change := _instrument_change(msg)) is not None:
                kind, value = change
                changes[(tick, port, msg.channel, kind)].append((i, j, value))

    seconds_at = _tick_to_seconds(midi_song)
    names = [_track_name(track) for track in midi_song.tracks]
    ignored: list[IgnoredInstrumentChange] = []
    for (tick, port, channel, kind), group in changes.items():
        senders = {track for track, _, _ in group}
        keepers = senders & players.get((port, channel), set())
        if not keepers or keepers == senders:
            continue
        # The last of the playing tracks' changes is the one that takes effect
        kept_track, _, kept_value = [c for c in group if c[0] in keepers][-1]
        ignored.extend(
            IgnoredInstrumentChange(
                track=track,
                track_name=names[track],
                msg_idx=idx,
                tick=tick,
                time=seconds_at(tick),
                port=port,
                channel=channel,
                kind=kind,
                value=value,
                kept_track=kept_track,
                kept_track_name=names[kept_track],
                kept_value=kept_value,
            )
            for track, idx, value in group
            if track not in keepers and value != kept_value
        )
    ignored.sort(key=lambda c: (c.track, c.msg_idx))
    return ignored


def timeline_find_instrument_data(
    timeline: list[AbsoluteTimeMessage],
) -> list[AbsoluteTimeMessageWithInstrument]:
    """
    Parse the timeline for program_change and control_change (control = 0) messages to
    determine what instrument each message has.

    :param timeline: A list of `AbsoluteTimeMessage` objects.
    :return: A list of `AbsoluteTimeMessageWithInstrument` objects.
    """
    # Read the timeline sequentially and keep track of program_change and
    # control_change (control = 0) to update the current instrument for each channel on
    # a port
    logger.debug("Finding instrument data for each message in the timeline")

    # Initialize channel states, which keep track of the bank_select and program per
    # channel and port
    channel_states = {}
    highest_port = max([m.port for m in timeline], default=0)
    for port in range(highest_port + 1):
        for channel in range(16):
            # By default, channel 10 starts as drum
            channel_states[(port, channel)] = ChannelState(
                program=0,
                bank_select_msb=0,
                bank_select_lsb=0,
                is_drum=channel == 9,
                drum_determined_by=DrumDeterminationSource.DEFAULT,
            )

    # Now search through the timeline and apply control_change (control = 0) and
    # program_change messages to the channel states
    timeline_with_instrument: list[AbsoluteTimeMessageWithInstrument] = []

    instr_msgs_processed = 0
    sysex_msgs_processed = 0

    for item in timeline:
        msg = item.msg
        port = item.port
        channel = getattr(msg, "channel", -1)

        if msg.type == "control_change":
            if msg.control == 0:
                channel_states[(port, channel)].bank_select_msb = msg.value
            elif msg.control == 32:
                channel_states[(port, channel)].bank_select_lsb = msg.value
            is_drum_bank = (
                channel_states[(port, channel)].bank_select_msb in (120, 121, 126, 127)
                or channel == 9
            )
            # Only override if last drum determination was weaker than CC
            if (
                DrumDeterminationSource.CC
                >= channel_states[(port, channel)].drum_determined_by
            ):
                channel_states[(port, channel)].is_drum = is_drum_bank
                channel_states[
                    (port, channel)
                ].drum_determined_by = DrumDeterminationSource.CC
            instr_msgs_processed += 1
        elif msg.type == "program_change":
            channel_states[(port, channel)].program = msg.program
            instr_msgs_processed += 1
        elif msg.type == "sysex":
            data = msg.data
            # check for Roland GS
            if (
                len(data) >= 8
                and data[0] == 0x41  # Roland ID
                and data[1] == 0x10  # device ID
                and data[2] == 0x42  # GS standard layouts
                and data[3] == 0x12
                and data[4] == 0x40  # parameter 1
                and 0x10 <= data[5] <= 0x1F  # 0x1n, channel byte, see below
                and data[6] == 0x15  # part address
                and data[7] in (0, 1, 2)
            ):  # map byte
                # 0x1n is the channel byte, where:
                #   n=0 is channel 9 (midi channel 10)
                #   n=1 through 9 is channels 0 through 8
                #   n=A through F is channels 10 through 15
                def gs_byte_to_channel(val: int) -> int:
                    n = val & 0x0F
                    if n == 0:
                        return 9
                    if n < 10:
                        return n - 1
                    return n

                channel = gs_byte_to_channel(data[5])
                is_drum = data[7] in (1, 2)
                # Only override if last drum determination was weaker than sysex
                if (
                    DrumDeterminationSource.SYSEX
                    >= channel_states[(port, channel)].drum_determined_by
                ):
                    channel_states[(port, channel)].is_drum = is_drum
                    channel_states[
                        (port, channel)
                    ].drum_determined_by = DrumDeterminationSource.SYSEX
                # print(f"Roland GS channel {channel} drum: {is_drum}")
                instr_msgs_processed += 1
                sysex_msgs_processed += 1
            # check for Yamaha XG
            elif (
                len(data) >= 7
                and data[0] == 0x43  # Yamaha ID
                and data[1] == 0x10  # device ID
                and data[2] == 0x4C  # XG model ID
                and data[3] == 0x08  # multi part params
                and 0x00 <= data[4] <= 0x0F  # channel, direct mapping
                and data[5] == 0x07  # part address
                and data[6] >= 0
            ):  # map byte, technically redundant but
                channel = data[4]
                is_drum = data[6] > 0
                # Only override if last drum determination was weaker than sysex
                if (
                    DrumDeterminationSource.SYSEX
                    >= channel_states[(port, channel)].drum_determined_by
                ):
                    channel_states[(port, channel)].is_drum = is_drum
                    channel_states[
                        (port, channel)
                    ].drum_determined_by = DrumDeterminationSource.SYSEX
                # print(f"Yamaha XG channel {channel} drum: {is_drum}")
                instr_msgs_processed += 1
                sysex_msgs_processed += 1
        elif msg.type in ("note_on", "note_off"):
            timeline_with_instrument.append(
                AbsoluteTimeMessageWithInstrument(
                    time=item.time,
                    port=item.port,
                    instrument=channel_states[(port, channel)].program,
                    is_drum=channel_states[(port, channel)].is_drum,
                    msg=msg,
                )
            )
    logger.debug(
        f"Global timeline has {len(timeline_with_instrument)} note messages ("
        f"processed {instr_msgs_processed} instrument messages, "
        f"{sysex_msgs_processed} of which were recognized SysEx messages)"
    )

    return timeline_with_instrument


def timeline_find_lyrics(
    timeline: list[AbsoluteTimeMessage],
) -> list[AbsoluteTimeLyric]:
    """
    Filter for lyrics.

    :param timeline: A list of `AbsoluteTimeMessage` objects.
    :return: A list of `AbsoluteTimeLyric` objects.
    """
    logger.debug("Finding lyrics in the timeline")

    timeline_lyrics = [
        AbsoluteTimeLyric(time=item.time, msg=item.msg, track=item.track)
        for item in timeline
        if item.msg.type == "lyrics"
    ]

    logger.debug(f"Global timeline has {len(timeline_lyrics)} lyric messages")

    return timeline_lyrics


def timeline_group_messages(
    timeline: list[AbsoluteTimeMessageWithInstrument],
) -> list[AbsoluteCompleteNote]:
    """
    Parse the timeline for note_on and note_off messages to determine the start and end
    times of each note.

    :param timeline: A list of `AbsoluteTimeMessageWithInstrument` objects.
    :return: A list of `AbsoluteCompleteNote` objects.
    """
    # Find all note_on and note_on (velocity = 0) and note_off messages, and pair them
    # up
    logger.debug("Grouping messages into complete notes in the timeline")

    timeline_with_complete_notes = []
    highest_port = max([0] + [m.port for m in timeline])
    active_notes: dict[tuple[int, int], list[AbsoluteCompleteNote]] = {
        (port, channel): [] for port in range(highest_port + 1) for channel in range(16)
    }
    last_time = 0.0

    current_poly = 0
    max_poly = 0

    for item in timeline:
        msg = item.msg
        port_and_channel = (item.port, msg.channel)
        last_time = max(last_time, item.time)

        if msg.type == "note_on" and msg.velocity > 0:
            # add to the list of playing notes
            active_notes[port_and_channel].append(
                AbsoluteCompleteNote(
                    start_time=item.time,
                    end_time=item.time,  # will be updated when note_off found
                    note=msg.note,
                    velocity=msg.velocity,
                    instrument=item.instrument,
                    is_drum=item.is_drum,
                )
            )
            current_poly += 1
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            # find the playing note and finish it
            for playing_note in active_notes[port_and_channel]:
                if playing_note.note == msg.note:
                    playing_note.end_time = item.time
                    timeline_with_complete_notes.append(playing_note)
                    active_notes[port_and_channel].remove(playing_note)
                    current_poly -= 1
                    break
            else:
                logger.warning(f"Could not find start of note for {item}")
        max_poly = max(max_poly, current_poly)

    # handle hanging notes
    hanging_count = 0
    for group in active_notes.values():
        for playing_note in group:
            playing_note.end_time = last_time
            timeline_with_complete_notes.append(playing_note)
            hanging_count += 1
            # no need to remove we're cleaning up

    # sort by start instead of when they ended
    timeline_with_complete_notes.sort(key=lambda m: m.start_time)

    logger.debug(
        f"Global timeline has {len(timeline_with_complete_notes)} note events "
        f"(maximum polyphony across all channels and ports was {max_poly} "
        f"notes and had to clean up {hanging_count} hanging notes)"
    )

    return timeline_with_complete_notes

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import IntEnum
from typing import Literal

from mido import Message

logger = logging.getLogger(__name__)


# All intermediate representations used during conversion


@dataclass
class AbsoluteTickMessage:
    tick: int  # absolute MIDI tick
    track: int
    msg: Message
    msg_idx: int


@dataclass
class AbsoluteTimeMessage:
    time: float  # absolute time in seconds
    port: int
    msg: (
        Message  # note_on, note_off, program_change, control_change (where control = 0)
    )
    track: int = 0  # index of the MIDI track the message came from


type InstrumentChangeKind = Literal["program", "bank select MSB", "bank select LSB"]


@dataclass(frozen=True)
class IgnoredInstrumentChange:
    """
    A program change or bank select that is skipped because another track sets the
    same port and channel to something else at the same tick, and only that other
    track plays notes there. MuseScore writes these when a score needs more than 16
    channels: an instrument's unused articulation channels (pizzicato, tremolo,
    muted guitar...) wrap onto channels another instrument already plays on.
    """

    track: int
    track_name: str | None
    msg_idx: int  # index of the message within its track
    tick: int  # absolute MIDI tick
    time: float  # absolute time in seconds
    port: int
    channel: int  # 0-based
    kind: InstrumentChangeKind
    value: int
    # The track whose change is applied instead (the last one at that tick)
    kept_track: int
    kept_track_name: str | None
    kept_value: int


@dataclass
class ChannelState:
    program: int  # instrument
    bank_select_msb: int
    bank_select_lsb: int
    is_drum: bool
    drum_determined_by: DrumDeterminationSource


class DrumDeterminationSource(IntEnum):
    DEFAULT = 0
    CC = 1  # control change
    SYSEX = 2


@dataclass
class AbsoluteTimeMessageWithInstrument:
    time: float
    port: int
    instrument: int  # midi instrument
    is_drum: bool
    msg: Message  # note_on and note_off


@dataclass
class AbsoluteTimeLyric:
    time: float
    msg: Message
    track: int = 0  # index of the MIDI track the lyric came from
    voice: int = 0  # index into the song's lyric voices


@dataclass
class AbsoluteCompleteNote:
    start_time: float
    end_time: float

    note: int
    velocity: int

    instrument: int
    is_drum: bool


@dataclass
class AbsoluteCompleteNoteWithTick:
    start_tick: int
    end_tick: int

    note: int
    velocity: int

    instrument: int
    is_drum: bool


@dataclass
class AbsoluteCompleteLyricWithTick:
    tick: int
    lyric: str
    voice: int = 0  # index into the song's lyric voices


@dataclass
class AbsoluteCompleteChordWithTick:
    start_tick: int
    end_tick: int

    notes: list[int]
    velocity: int

    instrument: int
    is_drum: bool

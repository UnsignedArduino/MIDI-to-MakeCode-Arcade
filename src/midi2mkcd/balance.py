"""
Balance the loudness of the instruments in a params file against each other.

Every melodic instrument is rendered with the simulator port (`audio`) at a few
notes across the range its General MIDI program normally plays in, and every
drum once. Each sound is measured as its peak 100 ms short-term ITU-R BS.1770
K-weighted power, roughly how loud it sounds on a flat speaker (plucks and
drums are judged by how hard they hit, not by their tail). The amplitudes are
then scaled so every instrument lands on a common reference level plus an
offset per GM family, waveform or drum role.

Output is linear in an instrument's amplitude, so one render per test note is
enough: the gain is computed directly, then checked with one more render after
rounding. Melodic instruments scale `amp_envelope.amplitude` and
`amp_lfo.amplitude` (the LFO is absolute and clipped at the envelope's
amplitude) but not `sustain` (a fraction of the amplitude). Drums scale
`start_vol` and every step's `target_vol`. Everything stays at most 1024.

The rewritten YAML keeps the input's comments and formatting: only the numbers
change (see `rewrite_params_text`). `melodic_pitch_comp_k` is set to 0, since
measuring each instrument over its own range replaces it.

Needs numpy (the `audio` extra). Not re-exported from the package root.
"""

from __future__ import annotations

import logging
import math
import re
import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

from yaml import YAMLError, safe_load

from midi2mkcd.arcade.music_types import DrumInstrument, Instrument
from midi2mkcd.audio import drum_instructions, note_instructions, synthesize
from midi2mkcd.errors import InstrumentParamsError, MissingDependencyError
from midi2mkcd.midi_to_song.instruments import (
    InstrumentParameterMapping,
    WaveForm,
    load_instrument_params,
)
from midi2mkcd.utils.gm_names import drum_note_name, melodic_instrument_name
from midi2mkcd.utils.parallel import check_jobs, resolve_jobs, run_in_processes
from midi2mkcd.utils.progress import ProgressCallback

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

__all__ = [
    "DEFAULT_OFFSETS",
    "BalanceEntry",
    "BalanceOffsets",
    "BalanceResult",
    "balance_params",
    "drum_role",
    "k_weighted_loudness",
    "load_offsets",
    "program_family",
    "program_range",
    "range_notes",
    "rewrite_params_text",
]

logger = logging.getLogger(__name__)

Mode = Literal["balance", "range"]

# The K-weighting coefficients below are for 48 kHz
RATE = 48000
DEFAULT_GATE_MS = 400.0
# Sequencer volume for velocity 127 at Arcade's default music.volume()
FULL_VOLUME = 127.0
DEFAULT_NOTES_PER_INSTRUMENT = 5
VOLUME_MAX = 1024
# The simulator's frequency table: Arcade note indices 0-96 are MIDI 23-119
LOWEST_MIDI = 23
HIGHEST_MIDI = 119
# In "range" mode, an instrument's current loudness is taken at this note
RANGE_MODE_REFERENCE_MIDI = 60
_SHORT_TERM_S = 0.1
_NUMPY_INSTALL_ERROR = 'params balance needs numpy: pip install "midi2mkcd[audio]"'

# ITU-R BS.1770 K-weighting at 48 kHz: a high shelf, then the RLB high-pass
_K_WEIGHTING = (
    (
        (1.53512485958697, -2.69169618940638, 1.19839281085285),
        (1.0, -1.69065929318241, 0.73248077421585),
    ),
    (
        (1.0, -2.0, 1.0),
        (1.0, -1.99004745483398, 0.99007225036621),
    ),
)
# Zeros added after a sound before filtering in the frequency domain, so the
# filters' tails (the RLB pole decays below -120 dB in ~0.06 s) don't wrap
_FILTER_TAIL_S = 0.5


# --- General MIDI ranges and roles --------------------------------------------

_FAMILIES = (
    "piano",
    "chromatic_percussion",
    "organ",
    "guitar",
    "bass",
    "strings",
    "ensemble",
    "brass",
    "reed",
    "pipe",
    "synth_lead",
    "synth_pad",
    "synth_fx",
    "ethnic",
    "percussive",
    "sound_fx",
)
# Typical MIDI note range of each family, then of single programs
_FAMILY_RANGES = (
    (36, 84),
    (60, 96),
    (36, 84),
    (40, 76),
    (28, 55),
    (40, 79),
    (40, 79),
    (45, 77),
    (49, 81),
    (60, 91),
    (48, 84),
    (40, 79),
    (40, 84),
    (48, 84),
    (48, 84),
    (48, 72),
)
_PROGRAM_RANGES = {
    14: (60, 77),  # Tubular Bells
    40: (55, 88),  # Violin
    41: (48, 76),  # Viola
    42: (36, 67),  # Cello
    43: (28, 55),  # Contrabass
    44: (40, 79),  # Tremolo Strings
    45: (40, 79),  # Pizzicato Strings
    46: (36, 91),  # Orchestral Harp
    47: (40, 55),  # Timpani
    56: (55, 82),  # Trumpet
    57: (40, 70),  # Trombone
    58: (28, 55),  # Tuba
    67: (36, 69),  # Baritone Sax
    68: (58, 91),  # Oboe
    69: (52, 81),  # English Horn
    70: (34, 72),  # Bassoon
    71: (50, 91),  # Clarinet
    72: (74, 102),  # Piccolo
    73: (60, 96),  # Flute
    87: (36, 72),  # Lead 8 (bass + lead)
    116: (36, 60),  # Taiko Drum
    117: (36, 60),  # Melodic Tom
    118: (36, 60),  # Synth Drum
}

_DRUM_ROLES: dict[int, str] = {
    **dict.fromkeys((35, 36), "kick"),
    **dict.fromkeys((38, 39, 40), "snare"),  # 37 Side Stick is percussion
    **dict.fromkeys((41, 43, 45, 47, 48, 50), "tom"),
    **dict.fromkeys((42, 44, 46), "hihat"),
    **dict.fromkeys((49, 51, 52, 53, 55, 57, 59), "cymbal"),
}
DRUM_ROLES = ("kick", "snare", "tom", "hihat", "cymbal", "percussion")


def program_family(program: int) -> str:
    """The General MIDI family of a melodic program, e.g. 33 -> "bass"."""
    if not 0 <= program < 128:
        raise ValueError(f"MIDI program must be 0-127, got {program}")
    return _FAMILIES[program // 8]


def program_range(program: int) -> tuple[int, int]:
    """The MIDI note range a program normally plays in, inside the simulator's
    frequency table (MIDI 23-119)."""
    program_family(program)  # validates
    low, high = _PROGRAM_RANGES.get(program) or _FAMILY_RANGES[program // 8]
    return max(low, LOWEST_MIDI), min(high, HIGHEST_MIDI)


def range_notes(program: int, count: int = DEFAULT_NOTES_PER_INSTRUMENT) -> list[int]:
    """`count` MIDI notes spread evenly across `program_range`, ends included."""
    if count < 1:
        raise ValueError(f"count must be at least 1, got {count}")
    low, high = program_range(program)
    if count == 1:
        return [round((low + high) / 2)]
    return sorted({round(low + (high - low) * i / (count - 1)) for i in range(count)})


def drum_role(note: int) -> str:
    """The balancing role of a GM drum note: kick, snare, tom, hihat, cymbal or
    percussion (everything else)."""
    return _DRUM_ROLES.get(note, "percussion")


# --- Offsets ------------------------------------------------------------------


@dataclass(frozen=True)
class BalanceOffsets:
    """
    Target loudness offsets in dB, relative to the reference level.

    A melodic instrument's offset is its entry in `programs` if there is one,
    else its family's offset plus its waveform's. A drum's is its entry in
    `drums`, else its role's. Missing names count as 0.
    """

    families: Mapping[str, float] = field(default_factory=dict)
    waveforms: Mapping[str, float] = field(default_factory=dict)
    programs: Mapping[int, float] = field(default_factory=dict)
    drum_roles: Mapping[str, float] = field(default_factory=dict)
    drums: Mapping[int, float] = field(default_factory=dict)

    def melodic(self, program: int, waveform: int) -> float:
        if program in self.programs:
            return self.programs[program]
        family = self.families.get(program_family(program), 0.0)
        return family + self.waveforms.get(waveform_name(waveform), 0.0)

    def drum(self, note: int) -> float:
        if note in self.drums:
            return self.drums[note]
        return self.drum_roles.get(drum_role(note), 0.0)


DEFAULT_OFFSETS = BalanceOffsets(
    families={
        "piano": -1.0,
        "chromatic_percussion": -2.0,
        "organ": -1.0,
        "guitar": -1.0,
        "bass": 0.0,
        "strings": -3.0,
        "ensemble": -3.0,
        "brass": -1.0,
        "reed": -1.0,
        "pipe": -1.0,
        "synth_lead": 0.0,
        "synth_pad": -3.0,
        "synth_fx": -3.0,
        "ethnic": -1.0,
        "percussive": -2.0,
        "sound_fx": -3.0,
    },
    drum_roles={
        "kick": 0.0,
        "snare": 0.0,
        "tom": -2.0,
        "hihat": -6.0,
        "cymbal": -4.0,
        "percussion": -4.0,
    },
)


def load_offsets(
    yaml_text: str, base: BalanceOffsets = DEFAULT_OFFSETS
) -> BalanceOffsets:
    """
    Read offsets from YAML, merged over `base` (each given name replaces the
    base's value; the rest are kept). Every section is optional::

        families: { strings: -2, synth_pad: -4 }
        waveforms: { sawtooth: 3, square_50: 3 }
        programs: { 73: -2 }            # Flute; replaces family + waveform
        drum_roles: { hihat: -8 }
        drums: { 42: -9 }               # Closed Hi-Hat

    :raises InstrumentParamsError: If the YAML is invalid or a name is unknown.
    """
    try:
        data = safe_load(yaml_text)
    except YAMLError as e:
        raise InstrumentParamsError(f"Invalid offsets YAML: {e}") from e
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise InstrumentParamsError("Invalid offsets: expected a mapping")
    known = {"families", "waveforms", "programs", "drum_roles", "drums"}
    if unknown := set(data) - known:
        raise InstrumentParamsError(
            f"Unknown offsets section(s) {sorted(unknown)}; expected {sorted(known)}"
        )

    def section[K](
        name: str, base_values: Mapping[K, float], check: Callable[[Any], K]
    ) -> dict[K, float]:
        values = data.get(name) or {}
        if not isinstance(values, dict):
            raise InstrumentParamsError(f"Invalid offsets: {name!r} must be a mapping")
        merged = dict(base_values)
        for key, value in values.items():
            if not isinstance(value, int | float) or isinstance(value, bool):
                raise InstrumentParamsError(
                    f"Invalid offset {name}.{key}: {value!r} is not a number"
                )
            merged[check(key)] = float(value)
        return merged

    def one_of(names: Iterable[str], what: str) -> Callable[[Any], str]:
        allowed = set(names)

        def check(key: Any) -> str:
            if key not in allowed:
                raise InstrumentParamsError(
                    f"Unknown {what} {key!r} in offsets; expected one of "
                    f"{sorted(allowed)}"
                )
            return str(key)

        return check

    def number_in(low: int, high: int, what: str) -> Callable[[Any], int]:
        def check(key: Any) -> int:
            if not isinstance(key, int) or not low <= key <= high:
                raise InstrumentParamsError(
                    f"Invalid {what} {key!r} in offsets; expected {low}-{high}"
                )
            return key

        return check

    return BalanceOffsets(
        families=section("families", base.families, one_of(_FAMILIES, "family")),
        waveforms=section(
            "waveforms",
            base.waveforms,
            one_of((w.name.lower() for w in WaveForm), "waveform"),
        ),
        programs=section("programs", base.programs, number_in(0, 127, "MIDI program")),
        drum_roles=section(
            "drum_roles", base.drum_roles, one_of(DRUM_ROLES, "drum role")
        ),
        drums=section("drums", base.drums, number_in(0, 127, "drum note")),
    )


def waveform_name(waveform: int) -> str:
    """E.g. 15 -> "square_50"; unknown numbers as "wave_N"."""
    try:
        return WaveForm(waveform).name.lower()
    except ValueError:
        return f"wave_{waveform}"


# --- Loudness -----------------------------------------------------------------


def _numpy() -> Any:
    try:
        import numpy
    except ImportError:
        raise MissingDependencyError(_NUMPY_INSTALL_ERROR) from None
    return numpy


def k_weight(samples: NDArray[Any], rate: int = RATE) -> NDArray[np.float64]:
    """
    Apply ITU-R BS.1770 K-weighting (48 kHz coefficients) to `samples`, as two
    biquads would, but in the frequency domain so it's vectorized.

    The result has the input's length followed by the filters' tail.
    """
    if rate != RATE:
        raise ValueError(f"K-weighting is only defined here at {RATE} Hz, got {rate}")
    np_ = _numpy()
    x = np_.asarray(samples, dtype=np_.float64)
    n = len(x) + int(_FILTER_TAIL_S * rate)
    z1 = np_.exp(-2j * np_.pi * np_.arange(n // 2 + 1) / n)  # z^-1 at each bin
    response = np_.ones_like(z1)
    for b, a in _K_WEIGHTING:
        response *= (b[0] + b[1] * z1 + b[2] * z1**2) / (
            a[0] + a[1] * z1 + a[2] * z1**2
        )
    result: NDArray[np.float64] = np_.fft.irfft(np_.fft.rfft(x, n) * response, n)
    return result


def k_weighted_loudness(samples: NDArray[Any], rate: int = RATE) -> float:
    """
    Peak 100 ms short-term K-weighted power of `samples`, in dB (full-scale
    sine at 997 Hz: about -2.3; no -0.691 LUFS offset). -inf for silence.
    """
    np_ = _numpy()
    power = k_weight(samples, rate) ** 2
    window = int(_SHORT_TERM_S * rate)
    if len(power) < window:
        power = np_.pad(power, (0, window - len(power)))
    sums = np_.concatenate(([0.0], np_.cumsum(power)))
    peak = float((sums[window:] - sums[:-window]).max()) / window
    return 10 * math.log10(peak) if peak > 1e-20 else -math.inf


def _loudness_of(instructions: bytes) -> float:
    return k_weighted_loudness(synthesize([(0.0, instructions)], RATE))


def _measure_melodic(
    instrument: Instrument, midi_notes: tuple[int, ...], gate_ms: float
) -> list[float]:
    """Loudness of each test note. Runs in a worker process with `jobs`."""
    instrument = replace(instrument, octave=0)
    return [
        _loudness_of(
            note_instructions(instrument, note - LOWEST_MIDI, gate_ms, FULL_VOLUME)
        )
        for note in midi_notes
    ]


def _measure_drum(drum: DrumInstrument) -> list[float]:
    """Loudness of one hit. Runs in a worker process with `jobs`."""
    if not drum.steps:
        return [-math.inf]
    return [_loudness_of(drum_instructions(drum, FULL_VOLUME))]


def _measure_task(
    kind: str, sound: Instrument | DrumInstrument, notes: tuple[int, ...], gate: float
) -> list[float]:
    if kind == "melodic":
        assert isinstance(sound, Instrument)
        return _measure_melodic(sound, notes, gate)
    assert isinstance(sound, DrumInstrument)
    return _measure_drum(sound)


def _combine(values: list[float]) -> float:
    """One instrument's loudness from its test notes: the mean in dB."""
    if any(math.isinf(v) for v in values):
        return -math.inf
    return statistics.fmean(values)


# --- Scaling ------------------------------------------------------------------


def _scaled(value: int, factor: float) -> int:
    return min(VOLUME_MAX, max(0, round(value * factor)))


def _melodic_volumes(instrument: Instrument) -> list[int]:
    values = [instrument.amp_envelope.amplitude]
    if instrument.amp_lfo is not None:
        values.append(instrument.amp_lfo.amplitude)
    return values


def _drum_volumes(drum: DrumInstrument) -> list[int]:
    return [drum.start_volume, *(step.volume for step in drum.steps)]


def scale_instrument(instrument: Instrument, factor: float) -> Instrument:
    """`instrument` with its amplitude and amp LFO amplitude scaled (rounded,
    at most 1024). `sustain` is relative, so it is left alone."""
    lfo = instrument.amp_lfo
    return replace(
        instrument,
        amp_envelope=replace(
            instrument.amp_envelope,
            amplitude=_scaled(instrument.amp_envelope.amplitude, factor),
        ),
        amp_lfo=None
        if lfo is None
        else replace(lfo, amplitude=_scaled(lfo.amplitude, factor)),
    )


def scale_drum(drum: DrumInstrument, factor: float) -> DrumInstrument:
    """`drum` with its start and step volumes scaled (rounded, at most 1024)."""
    return replace(
        drum,
        start_volume=_scaled(drum.start_volume, factor),
        steps=[replace(s, volume=_scaled(s.volume, factor)) for s in drum.steps],
    )


def _headroom_db(volumes: list[int]) -> float:
    """How much louder (dB) the sound can get before a volume passes 1024."""
    loudest = max(volumes, default=0)
    if loudest <= 0:
        return math.inf
    return 20 * math.log10(VOLUME_MAX / loudest)


# --- Results ------------------------------------------------------------------


@dataclass(frozen=True)
class BalanceEntry:
    """What balancing did to one melodic instrument or drum note."""

    kind: Literal["melodic", "drum"]
    number: int  # MIDI program (melodic) or MIDI drum note (drum)
    name: str
    waveform: str | None  # melodic only
    notes: tuple[int, ...]  # MIDI test notes (melodic only)
    measured_db: float  # before, mean over the test notes
    offset_db: float
    target_db: float
    gain_db: float  # wanted
    applied_db: float  # wanted, limited by the 1024 ceiling
    old_peak: int  # amplitude (melodic) or loudest volume (drum), before
    new_peak: int
    verified_db: float | None  # after rounding, if verified

    @property
    def shortfall_db(self) -> float:
        """How far below the target the 1024 ceiling left it (0 if reached)."""
        return self.gain_db - self.applied_db

    @property
    def error_db(self) -> float | None:
        """Verified loudness minus target, if verified."""
        if self.verified_db is None:
            return None
        return self.verified_db - self.target_db


@dataclass(frozen=True)
class BalanceResult:
    """The balanced params and a report of what changed."""

    yaml_text: str  # the input text with only the numbers changed
    mapping: InstrumentParameterMapping
    entries: list[BalanceEntry]
    mode: Mode
    reference_db: float
    reference_given: bool
    original_k: float
    skipped: list[str]  # silent instruments left unchanged

    @property
    def median_gain_db(self) -> float:
        gains = [e.applied_db for e in self.entries]
        return statistics.median(gains) if gains else 0.0


# --- Balancing ----------------------------------------------------------------


@dataclass(frozen=True)
class _Sound:
    kind: Literal["melodic", "drum"]
    number: int
    sound: Instrument | DrumInstrument
    notes: tuple[int, ...]


def _measure_all(
    sounds: list[_Sound],
    gate_ms: float,
    jobs: int | None,
    on_done: Callable[[], None],
) -> list[list[float]]:
    tasks = [(s.kind, s.sound, s.notes, gate_ms) for s in sounds]
    results: list[list[float]] = [[] for _ in tasks]
    workers = resolve_jobs(jobs, len(tasks))
    if workers > 1:

        def store(index: int, values: list[float]) -> None:
            results[index] = values
            on_done()

        run_in_processes(_measure_task, tasks, workers, store)
    else:
        for i, task in enumerate(tasks):
            results[i] = _measure_task(*task)
            on_done()
    return results


def balance_params(
    yaml_text: str,
    *,
    offsets: BalanceOffsets = DEFAULT_OFFSETS,
    mode: Mode = "balance",
    reference_db: float | None = None,
    notes_per_instrument: int = DEFAULT_NOTES_PER_INSTRUMENT,
    gate_ms: float = DEFAULT_GATE_MS,
    verify: bool = True,
    progress: ProgressCallback | None = None,
    jobs: int | None = 1,
) -> BalanceResult:
    """
    Rewrite a params file's amplitudes so its instruments are balanced.

    :param yaml_text: The params file's text (not a path).
    :param offsets: Target offsets per family, waveform, program, drum role or
     drum note (`"balance"` mode only).
    :param mode: `"balance"`: every instrument's loudness over its typical range
     goes to the reference level plus its offset. `"range"`: keep the current
     balance as heard at MIDI 60, and only even out the difference between that
     and each instrument's typical range (drums are only shifted with the rest).
    :param reference_db: The reference level. Default: as high as possible
     without any amplitude passing 1024, so nothing falls short. If given,
     instruments that can't reach their target are clamped at 1024 (see
     `BalanceEntry.shortfall_db`).
    :param notes_per_instrument: Test notes per melodic instrument, spread
     across `program_range`.
    :param gate_ms: How long each melodic test note is held.
    :param verify: Render again after rounding and record the result.
    :param progress: Called as ``progress(done, total)`` with instruments
     measured so far (both passes count with `verify`).
    :param jobs: Worker processes: 1 (default) renders here, None means one per
     CPU. See `utils.parallel`.
    :return: The new params text and the report.
    :raises InstrumentParamsError: If the params can't be loaded, or the
     amplitudes can't be rewritten in place.
    :raises MissingDependencyError: If numpy isn't installed.
    """
    _numpy()
    check_jobs(jobs)
    mapping = load_instrument_params(yaml_text)
    if mapping.melodic_pitch_comp_k:
        logger.warning(
            f"melodic_pitch_comp_k is {mapping.melodic_pitch_comp_k}; measuring "
            "without it and writing 0, since balancing over each instrument's "
            "range replaces it"
        )

    sounds = [
        _Sound(
            "melodic",
            program,
            instrument,
            tuple(
                sorted(
                    {*range_notes(program, notes_per_instrument)}
                    | ({RANGE_MODE_REFERENCE_MIDI} if mode == "range" else set())
                )
            ),
        )
        for program, instrument in sorted(mapping.melodic_instruments.items())
        if 0 <= program < 128
    ] + [
        _Sound("drum", note, drum, ())
        for note, drum in sorted(mapping.drum_instruments.items())
    ]

    total = len(sounds) * (2 if verify else 1)
    done = 0

    def advance() -> None:
        nonlocal done
        done += 1
        if progress is not None:
            progress(done, total)

    if progress is not None:
        progress(0, total)
    logger.info(f"Measuring {len(sounds)} instruments")
    measurements = _measure_all(sounds, gate_ms, jobs, advance)

    # Per sound: measured, base (target before the reference), headroom
    plans = []
    skipped = []
    for s, values in zip(sounds, measurements, strict=True):
        if s.kind == "melodic":
            assert isinstance(s.sound, Instrument)
            range_values = [
                v
                for note, v in zip(s.notes, values, strict=True)
                if mode != "range"
                or note in range_notes(s.number, notes_per_instrument)
            ]
            measured = _combine(range_values)
            volumes = _melodic_volumes(s.sound)
            if mode == "range":
                base = values[s.notes.index(RANGE_MODE_REFERENCE_MIDI)]
                offset = 0.0
            else:
                offset = offsets.melodic(s.number, s.sound.waveform)
                base = offset
        else:
            assert isinstance(s.sound, DrumInstrument)
            measured = _combine(values)
            volumes = _drum_volumes(s.sound)
            offset = 0.0 if mode == "range" else offsets.drum(s.number)
            base = measured if mode == "range" else offset
        if math.isinf(measured) or math.isinf(base):
            skipped.append(f"{_describe(s.kind, s.number)} is silent; left unchanged")
            continue
        plans.append((s, measured, offset, base, _headroom_db(volumes)))

    given = reference_db is not None
    if reference_db is None:
        # The highest reference at which every instrument can reach its target
        reference_db = min(
            (headroom + measured - base for _, measured, _, base, headroom in plans),
            default=0.0,
        )

    factors: dict[tuple[str, int], float] = {}
    pending = []
    for s, measured, offset, base, headroom in plans:
        target = reference_db + base
        gain = target - measured
        applied = min(gain, headroom)
        factor = 10 ** (applied / 20)
        factors[(s.kind, s.number)] = factor
        pending.append((s, measured, offset, target, gain, applied, factor))

    new_text = rewrite_params_text(
        yaml_text,
        melodic={n: f for (k, n), f in factors.items() if k == "melodic"},
        drums={n: f for (k, n), f in factors.items() if k == "drum"},
    )
    new_mapping = load_instrument_params(new_text)

    scaled: list[_Sound] = []
    for s, *_rest in pending:
        if s.kind == "melodic":
            scaled.append(replace(s, sound=new_mapping.melodic_instruments[s.number]))
        else:
            scaled.append(replace(s, sound=new_mapping.drum_instruments[s.number]))
    verified: list[float | None] = [None] * len(scaled)
    if verify:
        logger.info(f"Verifying {len(scaled)} instruments")
        verify_sounds = [
            replace(s, notes=tuple(range_notes(s.number, notes_per_instrument)))
            if s.kind == "melodic"
            else s
            for s in scaled
        ]
        verified = [
            _combine(v) for v in _measure_all(verify_sounds, gate_ms, jobs, advance)
        ]
        # Silent instruments weren't re-rendered; keep the bar honest
        for _ in range(len(sounds) - len(scaled)):
            advance()

    entries = []
    for (s, measured, offset, target, gain, applied, _), after, v in zip(
        pending, scaled, verified, strict=True
    ):
        if s.kind == "melodic":
            assert isinstance(s.sound, Instrument)
            assert isinstance(after.sound, Instrument)
            old_peak = s.sound.amp_envelope.amplitude
            new_peak = after.sound.amp_envelope.amplitude
            wave: str | None = waveform_name(s.sound.waveform)
            name = melodic_instrument_name(s.number)
            notes = tuple(range_notes(s.number, notes_per_instrument))
        else:
            assert isinstance(s.sound, DrumInstrument)
            assert isinstance(after.sound, DrumInstrument)
            old_peak = max(_drum_volumes(s.sound))
            new_peak = max(_drum_volumes(after.sound))
            wave = None
            name = s.sound.name or drum_note_name(s.number)
            notes = ()
        entries.append(
            BalanceEntry(
                kind=s.kind,
                number=s.number,
                name=name,
                waveform=wave,
                notes=notes,
                measured_db=measured,
                offset_db=offset,
                target_db=target,
                gain_db=gain,
                applied_db=applied,
                old_peak=old_peak,
                new_peak=new_peak,
                verified_db=v,
            )
        )

    return BalanceResult(
        yaml_text=new_text,
        mapping=new_mapping,
        entries=entries,
        mode=mode,
        reference_db=reference_db,
        reference_given=given,
        original_k=float(mapping.melodic_pitch_comp_k),
        skipped=skipped,
    )


def _describe(kind: str, number: int) -> str:
    if kind == "melodic":
        return f"Melodic instrument {number} ({melodic_instrument_name(number)})"
    return f"Drum note {number} ({drum_note_name(number)})"


# --- Rewriting the YAML in place ----------------------------------------------

_SECTION = re.compile(r"^(melodic_instruments|drum_instruments)\s*:")
_TOP_LEVEL = re.compile(r"^[A-Za-z_]")
_K_LINE = re.compile(r"^(melodic_pitch_comp_k\s*:\s*)([^#\s]+)(.*)$")
_ENTRY = re.compile(r"^(\s*)-\s+(instrument|note)\s*:\s*(\d+)\s*(?:#.*)?$")
_FLOW_BLOCK = re.compile(r"^(\s*)(amp_envelope|amp_lfo)\s*:\s*\{")
_BLOCK_START = re.compile(r"^(\s*)(amp_envelope|amp_lfo)\s*:\s*(?:#.*)?$")
_NUMBER = r"-?\d+(?:\.\d+)?"


def rewrite_params_text(
    yaml_text: str,
    *,
    melodic: Mapping[int, float],
    drums: Mapping[int, float],
    pitch_comp_k: float = 0,
) -> str:
    """
    Scale amplitudes in a params file's text, keeping everything else as is.

    For melodic programs in `melodic`, the `amplitude` of `amp_envelope` and
    `amp_lfo` is multiplied by the factor; for drum notes in `drums`,
    `start_vol` and every `target_vol`. Values are rounded and kept at most
    1024. `melodic_pitch_comp_k` is set to `pitch_comp_k` (added if missing).
    Flow mappings (``amp_envelope: { ..., amplitude: 768 }``, as in the
    bundled file) and block mappings are both handled.

    The result is loaded again and compared with the scaled instruments, so a
    layout this can't edit is an error rather than a silently wrong file.

    :raises InstrumentParamsError: If the text can't be loaded, or the edited
     text doesn't load to the expected values.
    """
    original = load_instrument_params(yaml_text)
    lines = yaml_text.splitlines(keepends=True)
    out = []
    section: str | None = None
    factor: float | None = None
    entry_indent = -1
    block_indent: int | None = None  # inside a block-style amp_envelope/amp_lfo
    saw_k = False

    for line in lines:
        body = line.rstrip("\r\n")
        ending = line[len(body) :]
        indent = len(body) - len(body.lstrip())
        stripped = body.strip()

        if _TOP_LEVEL.match(body):
            section = None
            factor = None
            block_indent = None
            if m := _SECTION.match(body):
                section = m.group(1)
            elif m := _K_LINE.match(body):
                saw_k = True
                out.append(
                    f"{m.group(1)}{_format_number(pitch_comp_k)}{m.group(3)}{ending}"
                )
                continue
            out.append(line)
            continue

        if section is not None and (m := _ENTRY.match(body)):
            entry_indent = len(m.group(1))
            number = int(m.group(3))
            factors = melodic if section == "melodic_instruments" else drums
            factor = factors.get(number)
            block_indent = None
            out.append(line)
            continue
        if section is not None and stripped.startswith("- ") and indent <= entry_indent:
            # Another entry whose key isn't first; not edited (caught by the check)
            factor = None

        if factor is None or not stripped or stripped.startswith("#"):
            out.append(line)
            continue

        if block_indent is not None and indent <= block_indent:
            block_indent = None
        if section == "melodic_instruments":
            if _FLOW_BLOCK.match(body):
                body = _scale_key(body, "amplitude", factor)
            elif m := _BLOCK_START.match(body):
                block_indent = len(m.group(1))
            elif block_indent is not None:
                body = _scale_key(body, "amplitude", factor)
        else:
            body = _scale_key(body, "start_vol", factor)
            body = _scale_key(body, "target_vol", factor)
        out.append(body + ending)

    text = "".join(out)
    if not saw_k:
        text = f"melodic_pitch_comp_k: {_format_number(pitch_comp_k)}\n" + text

    expected = InstrumentParameterMapping(
        melodic_pitch_comp_k=pitch_comp_k,
        melodic_instruments={
            n: scale_instrument(i, melodic[n]) if n in melodic else i
            for n, i in original.melodic_instruments.items()
        },
        drum_instruments={
            n: scale_drum(d, drums[n]) if n in drums else d
            for n, d in original.drum_instruments.items()
        },
    )
    try:
        got = load_instrument_params(text)
    except InstrumentParamsError as e:
        raise InstrumentParamsError(
            f"Rewriting the amplitudes broke the params file, please report: {e}"
        ) from e
    if got != expected:
        bad = [
            f"melodic instrument {n}"
            for n, i in expected.melodic_instruments.items()
            if got.melodic_instruments.get(n) != i
        ] + [
            f"drum note {n}"
            for n, d in expected.drum_instruments.items()
            if got.drum_instruments.get(n) != d
        ]
        raise InstrumentParamsError(
            "Couldn't rewrite the amplitudes of "
            f"{', '.join(bad) or 'the file'} in place: write each entry as "
            "'- instrument: N' / '- note: N' followed by its fields, as in "
            "'midi2mkcd params show'"
        )
    return text


def _scale_key(line: str, key: str, factor: float) -> str:
    def scale(m: re.Match[str]) -> str:
        value = round(float(m.group(2)))
        return f"{m.group(1)}{_scaled(value, factor)}"

    return re.sub(rf"(\b{key}\s*:\s*)({_NUMBER})", scale, line)


def _format_number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))

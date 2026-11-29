"""`balance.py`: loudness measurement, GM ranges and offsets, the in-place YAML
rewrite and the solver, on small hand-written params files."""

import math
import textwrap

import pytest

from midi2mkcd import balance, render
from midi2mkcd.balance import (
    BalanceOffsets,
    balance_params,
    k_weight,
    k_weighted_loudness,
    load_offsets,
    rewrite_params_text,
)
from midi2mkcd.errors import InstrumentParamsError
from midi2mkcd.midi_to_song.instruments import load_instrument_params

np = pytest.importorskip("numpy")

RATE = balance.RATE


def melodic_entry(
    program: int, waveform: str, amplitude: int, lfo_amplitude: int = 0
) -> str:
    return (
        f"  - instrument: {program}\n"
        f"    _comment: entry {program}\n"
        f"    waveform: {waveform}\n"
        f"    amp_envelope: {{ attack: 5, decay: 100, sustain: 512, release: 100, "
        f"amplitude: {amplitude} }}\n"
        f"    pitch_envelope: {{ attack: 0, decay: 0, sustain: 0, release: 0, "
        f"amplitude: 0 }}\n"
        f"    amp_lfo: {{ frequency: 4, amplitude: {lfo_amplitude} }}\n"
        f"    pitch_lfo: {{ frequency: 0, amplitude: 0 }}\n"
    )


DRUMS = """\
drum_instruments:
  # A comment that must survive
  - note: 36
    _comment: Kick
    start_freq: 150
    start_vol: 1024
    steps:
      - { waveform: sine, target_freq: 40, target_vol: 512, duration: 80 }
      - { waveform: sine, target_freq: 35, target_vol: 0, duration: 80 }
  - note: 42
    _comment: Hat
    start_freq: 4000
    start_vol: 200
    steps:
      - { waveform: noise, target_freq: 0, target_vol: 0, duration: 40 }
"""


def params_text(*melodics: str, k: str = "0.1") -> str:
    return (
        '_comment: "header kept as is"\n'
        f"melodic_pitch_comp_k: {k}  # trailing comment\n"
        + ("melodic_instruments:\n" if melodics else "melodic_instruments: []\n")
        + "".join(melodics)
        + DRUMS
    )


# --- Loudness -------------------------------------------------------------------


def direct_form(x: list[float]) -> list[float]:
    """The two K-weighting biquads as plain recursions, for reference."""
    for b, a in balance._K_WEIGHTING:
        y = []
        x1 = x2 = y1 = y2 = 0.0
        for v in x:
            out = b[0] * v + b[1] * x1 + b[2] * x2 - a[1] * y1 - a[2] * y2
            x2, x1, y2, y1 = x1, v, y1, out
            y.append(out)
        x = y
    return x


def test_k_weight_matches_the_biquads() -> None:
    rng = np.random.default_rng(1)
    x = rng.standard_normal(3000)
    got = k_weight(x)
    assert len(got) >= len(x)
    np.testing.assert_allclose(got[: len(x)], direct_form(list(x)), atol=1e-9)


def test_full_scale_997_hz_sine_is_about_minus_2_3_db() -> None:
    t = np.arange(RATE) / RATE
    # BS.1770: -3.01 dB mean square, +0.69 dB K-weighting gain at 997 Hz
    assert k_weighted_loudness(np.sin(2 * np.pi * 997 * t)) == pytest.approx(
        -2.32, abs=0.05
    )


def test_silence_is_minus_infinity() -> None:
    assert k_weighted_loudness(np.zeros(100)) == -math.inf


def test_short_sounds_are_averaged_over_a_whole_window() -> None:
    # 10 ms of a sine has a tenth of the 100 ms power: -10 dB
    t = np.arange(RATE) / RATE
    sine = np.sin(2 * np.pi * 997 * t)
    full = k_weighted_loudness(sine)
    assert k_weighted_loudness(sine[: RATE // 100]) == pytest.approx(full - 10, abs=0.3)


def test_level_is_linear_in_amplitude() -> None:
    # The fact the solver relies on: halving the amplitude (not sustain) is -6 dB
    half = params_text(melodic_entry(0, "sawtooth", 512))
    full = params_text(melodic_entry(0, "sawtooth", 1024))
    notes = (60,)
    quiet = balance._measure_melodic(
        load_instrument_params(half).melodic_instruments[0], notes, 400
    )
    loud = balance._measure_melodic(
        load_instrument_params(full).melodic_instruments[0], notes, 400
    )
    assert quiet[0] - loud[0] == pytest.approx(-6.02, abs=0.2)


# --- Ranges, roles and offsets ----------------------------------------------------


def test_program_ranges() -> None:
    assert balance.program_family(33) == "bass"
    assert balance.program_range(33) == (28, 55)
    assert balance.program_range(73) == (60, 96)  # Flute, a per-program range
    assert balance.program_range(72) == (74, 102)
    with pytest.raises(ValueError):
        balance.program_range(128)


def test_range_notes_are_spread_across_the_range() -> None:
    assert balance.range_notes(33, 5) == [28, 35, 42, 48, 55]
    assert balance.range_notes(33, 1) == [42]
    assert balance.range_notes(33, 2) == [28, 55]


def test_drum_roles() -> None:
    assert balance.drum_role(36) == "kick"
    assert balance.drum_role(42) == "hihat"
    assert balance.drum_role(37) == "percussion"  # Side Stick
    assert balance.drum_role(81) == "percussion"


def test_offsets_combine_family_and_waveform_unless_a_program_is_given() -> None:
    offsets = BalanceOffsets(
        families={"bass": -1}, waveforms={"sawtooth": 3}, programs={34: 5}
    )
    assert offsets.melodic(33, 2) == 2  # bass + sawtooth
    assert offsets.melodic(33, 3) == -1  # sine has no waveform offset
    assert offsets.melodic(34, 2) == 5
    assert offsets.melodic(0, 1) == 0


def test_load_offsets_merges_over_the_defaults() -> None:
    offsets = load_offsets("waveforms: { sawtooth: 3 }\ndrums: { 42: -9 }\n")
    assert offsets.waveforms == {"sawtooth": 3.0}
    assert offsets.drum(42) == -9.0
    assert offsets.drum(46) == balance.DEFAULT_OFFSETS.drum(46)
    assert offsets.families == balance.DEFAULT_OFFSETS.families
    assert load_offsets("") == balance.DEFAULT_OFFSETS


@pytest.mark.parametrize(
    "text",
    [
        "bogus: {}",
        "families: { nope: 1 }",
        "waveforms: { sawtooth: loud }",
        "programs: { 200: 1 }",
        "drum_roles: [1, 2]",
        "[",
    ],
)
def test_bad_offsets_are_errors(text: str) -> None:
    with pytest.raises(InstrumentParamsError):
        load_offsets(text)


# --- Rewriting the YAML -----------------------------------------------------------


def test_rewrite_changes_only_the_numbers() -> None:
    text = params_text(
        melodic_entry(0, "sine", 800, 100), melodic_entry(1, "sine", 600)
    )
    new = rewrite_params_text(text, melodic={0: 0.5}, drums={42: 2.0})
    assert '_comment: "header kept as is"' in new
    assert "melodic_pitch_comp_k: 0  # trailing comment" in new
    assert "# A comment that must survive" in new
    mapping = load_instrument_params(new)
    zero = mapping.melodic_instruments[0]
    assert zero.amp_envelope.amplitude == 400
    assert zero.amp_envelope.sustain == 512  # relative, so not scaled
    assert zero.amp_lfo is not None and zero.amp_lfo.amplitude == 50
    assert mapping.melodic_instruments[1].amp_envelope.amplitude == 600
    assert mapping.drum_instruments[36].start_volume == 1024
    hat = mapping.drum_instruments[42]
    assert hat.start_volume == 400
    assert mapping.melodic_pitch_comp_k == 0
    # Same number of lines: nothing was re-dumped
    assert len(new.splitlines()) == len(text.splitlines())


def test_rewrite_clamps_at_1024() -> None:
    new = rewrite_params_text(params_text(), melodic={}, drums={36: 3.0})
    kick = load_instrument_params(new).drum_instruments[36]
    assert kick.start_volume == 1024
    assert [s.volume for s in kick.steps] == [1024, 0]


def test_rewrite_handles_block_mappings() -> None:
    entry = textwrap.indent(
        textwrap.dedent("""\
            - instrument: 5
              waveform: triangle
              amp_envelope:
                attack: 5
                decay: 100
                sustain: 512
                release: 100
                amplitude: 768
              pitch_envelope:
                attack: 0
                decay: 0
                sustain: 0
                release: 0
                amplitude: 99
              amp_lfo:
                frequency: 2
                amplitude: 40
              pitch_lfo: { frequency: 0, amplitude: 7 }
            """),
        "  ",
    )
    new = rewrite_params_text(params_text(entry), melodic={5: 0.5}, drums={})
    inst = load_instrument_params(new).melodic_instruments[5]
    assert inst.amp_envelope.amplitude == 384
    assert inst.pitch_envelope is not None and inst.pitch_envelope.amplitude == 99
    assert inst.amp_lfo is not None and inst.amp_lfo.amplitude == 20
    assert inst.pitch_lfo is not None and inst.pitch_lfo.amplitude == 7


def test_rewrite_adds_a_missing_k() -> None:
    text = params_text().replace("melodic_pitch_comp_k: 0.1  # trailing comment\n", "")
    new = rewrite_params_text(text, melodic={}, drums={})
    assert new.startswith("melodic_pitch_comp_k: 0\n")


def test_rewrite_refuses_layouts_it_cant_edit() -> None:
    # The key isn't the first field, so the entry can't be found
    entry = melodic_entry(3, "sine", 800).replace("  - instrument: 3\n", "  -\n")
    entry = entry.replace(
        "    _comment: entry 3\n", "    _comment: x\n    instrument: 3\n"
    )
    with pytest.raises(InstrumentParamsError, match="melodic instrument 3"):
        rewrite_params_text(params_text(entry), melodic={3: 0.5}, drums={})


# --- Balancing --------------------------------------------------------------------


NO_OFFSETS = BalanceOffsets()


def test_balance_evens_out_waveforms() -> None:
    text = params_text(
        melodic_entry(80, "sine", 1024), melodic_entry(81, "square", 384)
    )
    result = balance_params(text, offsets=NO_OFFSETS, notes_per_instrument=2)
    by_number = {(e.kind, e.number): e for e in result.entries}
    sine, square = by_number["melodic", 80], by_number["melodic", 81]
    assert sine.measured_db - square.measured_db > 5  # sine is louder per amplitude
    assert sine.new_peak < 1024
    # Everything lands on the same level; the hardest one exactly fits 1024
    assert max(e.new_peak for e in result.entries) == 1024
    for e in result.entries:
        assert e.shortfall_db == 0
        assert e.error_db is not None and abs(e.error_db) < 0.3
        assert e.target_db == pytest.approx(result.reference_db)
    assert result.original_k == 0.1
    assert result.mapping.melodic_pitch_comp_k == 0
    assert load_instrument_params(result.yaml_text) == result.mapping


def test_offsets_move_targets() -> None:
    text = params_text(melodic_entry(80, "sine", 1024))
    offsets = BalanceOffsets(drum_roles={"hihat": -6})
    result = balance_params(text, offsets=offsets, notes_per_instrument=1)
    by_number = {(e.kind, e.number): e for e in result.entries}
    hat, kick = by_number["drum", 42], by_number["drum", 36]
    assert hat.target_db == pytest.approx(kick.target_db - 6)
    assert hat.verified_db is not None and kick.verified_db is not None
    assert hat.verified_db - kick.verified_db == pytest.approx(-6, abs=0.3)


def test_a_given_reference_reports_shortfalls() -> None:
    text = params_text(melodic_entry(80, "square", 384))
    result = balance_params(
        text, offsets=NO_OFFSETS, reference_db=0.0, notes_per_instrument=1
    )
    assert result.reference_given
    for e in result.entries:
        assert e.new_peak == 1024
        assert e.shortfall_db > 10
    report = render.balance_report(result)
    assert "fall short" in report
    assert "Reference level: +0.0 dB (given)" in report


def test_range_mode_keeps_the_current_balance() -> None:
    text = params_text(
        melodic_entry(80, "sine", 1024), melodic_entry(81, "square", 384)
    )
    result = balance_params(text, mode="range", notes_per_instrument=3, verify=False)
    # A uniform shift for the drums, and no offsets
    gains = {e.number: e.applied_db for e in result.entries}
    assert gains[36] == pytest.approx(gains[42])
    assert all(e.offset_db == 0 for e in result.entries)
    assert all(e.verified_db is None for e in result.entries)
    assert "Global shift" in render.balance_report(result)


def test_progress_counts_both_passes() -> None:
    text = params_text(melodic_entry(80, "sine", 1024))
    calls: list[tuple[int, int]] = []
    balance_params(
        text, notes_per_instrument=1, progress=lambda d, t: calls.append((d, t))
    )
    assert calls[0] == (0, 6)
    assert calls[-1] == (6, 6)


def test_silent_instruments_are_left_alone() -> None:
    text = params_text(melodic_entry(80, "sine", 0), melodic_entry(81, "sine", 512))
    result = balance_params(text, notes_per_instrument=1)
    assert [e.number for e in result.entries if e.kind == "melodic"] == [81]
    assert result.skipped and "80" in result.skipped[0]
    assert result.mapping.melodic_instruments[80].amp_envelope.amplitude == 0

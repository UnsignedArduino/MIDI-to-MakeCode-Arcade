"""`timeline_lyrics_assign_voices`: splitting lyrics into voices."""

from mido import MetaMessage

from midi2mkcd.midi_to_song.models import AbsoluteTimeLyric
from midi2mkcd.midi_to_song.timeline.processor import (
    MIN_LYRICS_PER_VOICE,
    timeline_lyrics_assign_voices,
)

# (time, track, text)
Lyric = tuple[float, int, str]


def assign(
    lyrics: list[Lyric], names: list[str | None] | None = None
) -> tuple[list[tuple[float, str, int]], list[str]]:
    """Assign voices; return (time, text, voice) of each lyric kept and the names."""
    timeline = [
        AbsoluteTimeLyric(time=t, msg=MetaMessage("lyrics", text=text), track=track)
        for t, track, text in lyrics
    ]
    if names is None:
        names = [f"T{i}" for i in range(1 + max((l[1] for l in lyrics), default=0))]
    res, voice_names = timeline_lyrics_assign_voices(timeline, names)
    return [(l.time, l.msg.text, l.voice) for l in res], voice_names


def line(track: int, words: str, start: float = 0.0) -> list[Lyric]:
    """One lyric per word, a second apart."""
    return [(start + i, track, w) for i, w in enumerate(words.split())]


WORDS = "a b c d e f g h i j"  # at least MIN_LYRICS_PER_VOICE words
assert len(WORDS.split()) >= MIN_LYRICS_PER_VOICE


def test_no_lyrics() -> None:
    assert assign([]) == ([], [])


def test_one_track_is_one_voice_even_with_close_syllables() -> None:
    # Syllables a hair apart (which round to one song tick) stay in one voice
    lyrics = [(0.0, 0, "Hel"), (0.001, 0, "lo"), (1.0, 0, "world")]
    res, names = assign(lyrics)
    assert [v for _, _, v in res] == [0, 0, 0]
    assert names == ["T0"]


def test_each_track_is_a_voice() -> None:
    backing = line(3, "s t u v w x y z", start=0.5)
    lyrics = sorted(line(1, WORDS) + backing, key=lambda l: l[0])
    res, names = assign(lyrics, [None, "Lead", None, None])
    assert names == ["Lead", "Track 3"]
    assert [(t, text) for t, text, v in res if v == 1] == [
        (t, w) for t, _, w in backing
    ]
    assert len(res) == len(lyrics)


def test_verses_at_the_same_tick_split_a_track() -> None:
    lyrics = [
        (0.0, 0, "to"),
        (0.0, 0, "I"),
        (1.0, 0, "night"),
        (1.0, 0, "found"),
        (2.0, 0, "alone"),  # by itself, so the first verse
    ]
    res, names = assign(lyrics, ["Soprano"])
    assert names == ["Soprano", "Soprano (2)"]
    assert res == [
        (0.0, "to", 0),
        (0.0, "I", 1),
        (1.0, "night", 0),
        (1.0, "found", 1),
        (2.0, "alone", 0),
    ]


def test_a_copy_of_an_earlier_track_is_dropped() -> None:
    lyrics = sorted(line(0, WORDS) + line(1, WORDS), key=lambda l: (l[0], l[1]))
    res, names = assign(lyrics)
    assert names == ["T0"]
    assert res == [(t, text, 0) for t, _, text in line(0, WORDS)]


def test_partial_unison_keeps_every_lyric() -> None:
    # The second part only sings some of the same words, and adds its own
    lead = line(0, WORDS)
    backing = [lyric[:1] + (1,) + lyric[2:] for lyric in lead[::2]]
    backing += line(1, "u v w x y z o p", start=0.5)
    res, names = assign(sorted(lead + backing, key=lambda l: (l[0], l[1])))
    assert names == ["T0", "T1"]
    assert len(res) == len(lead) + len(backing)


def test_stray_lyrics_fold_into_the_nearest_free_voice() -> None:
    lead = line(0, WORDS)
    backing = line(1, WORDS, start=20.0)
    strays = [
        (2.0, 2, "c"),  # a copy of the lead's lyric: dropped
        (25.5, 2, "ahh"),  # nearest the backing voice
        (3.5, 2, "ooh"),  # nearest the lead voice
    ]
    lyrics = sorted(lead + backing + strays, key=lambda l: (l[0], l[1]))
    res, names = assign(lyrics)
    assert names == ["T0", "T1"]
    assert (25.5, "ahh", 1) in res
    assert (3.5, "ooh", 0) in res
    assert len(res) == len(lead) + len(backing) + 2


def test_a_stray_lyric_with_no_free_voice_keeps_its_own() -> None:
    lead = line(0, WORDS)
    lyrics = sorted(lead + [(0.0, 1, "ahh")], key=lambda l: (l[0], l[1]))
    res, names = assign(lyrics)
    assert names == ["T0", "T1"]
    assert (0.0, "ahh", 1) in res


def test_only_tiny_voices_are_left_alone() -> None:
    lyrics = [(0.0, 0, "a"), (0.5, 1, "b")]
    res, names = assign(lyrics)
    assert names == ["T0", "T1"]
    assert res == [(0.0, "a", 0), (0.5, "b", 1)]

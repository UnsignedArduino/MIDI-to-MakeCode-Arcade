# MIDI-to-MakeCode-Arcade

A Python tool to convert a MIDI file to a MakeCode Arcade song! (Work in
progress) Supports General MIDI 1 (all 128 melodic instruments and the standard
drum kit), the extended drum note range of General MIDI 2, and some Roland GS/
Yamaha XG SysEx commands.

## Install

`midi2mkcd` is on [PyPI](https://pypi.org/project/midi2mkcd/) and needs
Python 3.14 or newer.

The quickest way is [`uv`](https://docs.astral.sh/uv/)'s `uvx`, which runs it
without installing anything permanently (and fetches Python 3.14 if needed):

```commandline
uvx midi2mkcd convert song.mid
```

To keep it installed as a `midi2mkcd` command, use `uv tool install midi2mkcd`
or `pipx install midi2mkcd`. Or install it with pip, into a virtual environment
or as a library for your own code:

```commandline
pip install midi2mkcd
```

Some features need optional extras:

* `optional`: `--copy` (copy the output to the clipboard, which needs
  `pyperclip`).
* `audio`: `render`, `tune ... --audio`, `params soundfont` and
  `params balance` (which need `numpy`, and `tqdm` for the progress bar; with
  `tqdm` installed, `convert` and `recover-midi` show one too).
* `compress`: also write FLAC, Ogg, Opus and MP3 audio and SF3 SoundFonts
  (which need `soundfile`).

Add them in brackets, quoted so the shell leaves the brackets alone:

```commandline
uvx --from "midi2mkcd[audio,compress]" midi2mkcd render song.mid -o song.flac
uv tool install "midi2mkcd[audio,compress]"
pip install "midi2mkcd[audio,compress]"
```

### From source

1. Install Python (>=3.14) and the `uv` package manager.
2. Clone this repo.
3. Run `uv sync` to create a virtual environment with all dependencies. Its
   dev tools include what the `audio` and `compress` extras need; add
   `--extra optional` for `--copy`.
4. Run commands with `uv run midi2mkcd ...` at the root of the repository.

## Usage

`midi2mkcd` is a CLI app (`python -m midi2mkcd` works too). The examples below
call it `midi2mkcd`; with `uvx` write `uvx midi2mkcd`, and from a clone
`uv run midi2mkcd`. Every command is a subcommand:

* `convert`: convert a MIDI file to Arcade code.
* `recover-midi`: turn converted Arcade code back into a MIDI file (lossy; see
  [Recovering a MIDI file](#recovering-a-midi-file)).
* `render`: play a MIDI file or converted song into an audio file, sounding like
  the MakeCode Arcade simulator (see
  [Listening without Arcade](#listening-without-arcade)).
* `tune replace`, `tune sample`, `tune report`: tools for writing and tuning
  instrument parameter files (see
  [Defining your own instrument parameter file](#defining-your-own-instrument-parameter-file)).
* `params show`, `params check`: print or lint instrument parameter files.
* `params balance`: rewrite a params file's amplitudes so its instruments are
  equally loud (see
  [Balancing instrument loudness](#balancing-instrument-loudness)).
* `params soundfont`: export instrument parameters as an SF2 or SF3 SoundFont, to hear
  Arcade-like instruments in a MIDI editor (see
  [Hearing the instruments in a MIDI editor](#hearing-the-instruments-in-a-midi-editor)).

Run `midi2mkcd COMMAND -h` for a command's options. Options go after
the subcommand (`midi2mkcd convert song.mid -v`).

~~As of the time of this writing, this code outputs velocity information properly
but the MakeCode Arcade song playback will ignore it - per chord velocity is
only available in beta.~~ Per-chord velocity is now generally available in 
MakeCode Arcade!

### Converting MIDI files to MakeCode Arcade Songs

To convert the MIDI file `Never Gonna Give You Up.mid`:

```commandline
midi2mkcd convert "Never Gonna Give You Up.mid"
```

This will print out the song buffer (a `` hex`...` `` literal) which you can
paste into MakeCode Arcade. Only the code goes to stdout; log messages go to
stderr. It uses
[`instrument_params.yaml`](src/midi2mkcd/resources/instrument_params.yaml)
(bundled with the package), which is an instrument parameter file that defines
what each of the general MIDI 1's 128 melodic instruments and standard drum kit
sound like. To use your own instrument parameter file, pass it with `-p`:

```commandline
midi2mkcd convert "Never Gonna Give You Up.mid" -p "my_params.yaml"
```

If the output is too big to easily copy from the terminal, use `-o` to write to
a file (this will **overwrite it**), or `--copy` to also copy it to the
clipboard:

```commandline
midi2mkcd convert "Never Gonna Give You Up.mid" -o "Never Gonna Give You Up.ts"
```

On Windows, prefer `-o` over redirecting with `>`: Windows PowerShell 5.1's
`>` writes UTF-16, which MakeCode Arcade won't accept as pasted text. `-o`
always writes UTF-8.

`-f` (`--format`) picks what is generated:

* `hex` (the default): just the `` hex`...` `` song buffer.
* `code`: a statement that plays the song in Arcade, ready to paste and run.
* `code_extra`: constants for the Song-Visualizer project (see below).

If you would like to visualize your song output, you can import
https://github.com/UnsignedArduino/Song-Visualizer and replace the code at the
top with the output of this command:

```commandline
midi2mkcd convert "Never Gonna Give You Up.mid" -f code_extra
```

`-f code_extra` writes out extra variables that the visualizer above can use
to make the visuals more accurate.
[Here](https://arcade.makecode.com/17599-66404-81028-76431) is an example. In
the visualizer, you can press B to switch through the main interface, the track 
viewer (use arrow keys to highlight a track if desired), and the lyric viewer. 
Any lyrics (lyric meta message only so far) in the MIDI file will also be 
exported.

Lyrics sung at the same time are split into voices: each track's lyrics are a
voice, and so is each verse when a score editor writes several verses under the
same notes (several lyrics at the same MIDI tick in a track). A track that only
repeats another's lyrics is dropped, and tracks with only a few stray lyrics are
folded into the other voices. `lyricVoices` gives the voice of each lyric (an
index into `lyricVoiceNames`, the voices' track names); both are empty when a
song has a single voice, so `lyricTicks` and `lyricTexts` stay as they were.

Add `-v` to any command for debug logging (and full tracebacks for errors).

#### Simulator crash risk (WebAudio memory leak)

Long or dense songs can crash the MakeCode Arcade **browser simulator** (the
"Aw, Snap!" page). It seems like the simulator's WebAudio playback leaks a few
KB of memory per note (pxtsim keeps every note's audio nodes alive for the
whole simulator session), and Chrome kills the renderer process when it runs
out of memory.

The limit is **not a fixed note count** — it depends on how much memory the
rest of your game uses (sprites, arrays, etc.), which browser you use, and how
many notes the simulator has already played. Measured on a modest test game
(Aug 2026): crashes started around 24,000–24,500 cumulative notes in Chrome,
but a memory-heavy game may crash earlier, while Firefox tolerates more (at the
cost of worse performance). Notes from previous plays or other songs in the
same page session all count toward the limit; **reloading the simulator resets
it**.

The converter logs a warning when a song has 15,000 or more note events.

#### MIDI standards/features supported

Standards:

* [General MIDI 1](https://en.wikipedia.org/wiki/General_MIDI) melodic
  instruments (0-127) and standard drum kit notes (35-81)
* [General MIDI 2](https://en.wikipedia.org/wiki/General_MIDI_Level_2) extended
  drum note range (27-87) on the standard drum kit only
* Roland GS/Yamaha XG SysEx messages for track switching to standard drums only

Features:

* Tempo changes
* MIDI ports and channels
* Common control changes and Roland GS/Yamaha XG SysEx messages to switch a
  track to a drum track and back (will only use the standard drum kit notes)
* Per note velocity (stored per chord in the song)
* Lyric meta messages

##### MuseScore exports

MuseScore's MIDI export has quirks that make some songs sound wrong in any MIDI
player. The converter works around these:

* **Port set after the instrument setup:** each track's first `midi_port`
  message comes after its first program changes and control changes, which
  would put them on port 0 while the notes play on another port. A track's
  messages before its first `midi_port` use that first port instead.
* **Channels shared between instruments:** in scores that need more than 16
  channels, an instrument's unused articulation channels (pizzicato, tremolo,
  muted guitar...) can land on channels another instrument already plays on in
  the same port. All their program changes come at the start, so e.g. the voice
  plays as tremolo strings. When tracks set the same channel's instrument at the
  same moment and only some of them play there, the playing tracks' settings
  win. `tune report` lists the changes it ignored.

### Recovering a MIDI file

If you only have the converted code, `recover-midi` turns it back into a MIDI
file (`-o` is required):

```commandline
midi2mkcd recover-midi "Never Gonna Give You Up.ts" -o "recovered.mid"
```

The input is a text file holding exactly one `` hex`...` `` song, i.e. the
output of `convert` in any format (not `tune sample`, which holds several).
It is lossy: timing is quantized to the song's ticks (20 ms each),
note lengths include the converter's gate fix, and velocities are approximate.
A `-f code_extra` file gives the exact instruments, drum notes and lyrics
(each lyric voice in its own track).
From plain hex, instruments and drums are found by matching each track
against the instrument parameter file (pass the one you converted with as
`-p`), and lyrics are lost. More than 15 instruments spill onto a second MIDI
port.

### Listening without Arcade

`render` synthesizes a song the way the MakeCode Arcade browser simulator
plays it (Chrome's Web Audio) and writes a mono audio file (`-o` is
required). It needs numpy (the `audio` extra, see [Install](#install)).

```commandline
midi2mkcd render "Never Gonna Give You Up.mid" -o "never.wav"
midi2mkcd render "Never Gonna Give You Up.ts" -o "never.ogg"
```

The format comes from the output's extension:

| Extension | Format | Notes |
| --- | --- | --- |
| `.wav` | 16-bit PCM | Default choice; needs no other extra. A 3-minute song at 48 kHz is ~17 MB. |
| `.flac` | FLAC, lossless | The same samples as the WAV, about half the size. |
| `.ogg` | Ogg Vorbis, lossy | Roughly a tenth of the WAV. |
| `.opus` | Ogg Opus, lossy | Only at `--rate` 8000, 12000, 16000, 24000 or 48000. |
| `.mp3` | MP3, lossy | Only at `--rate` 8000 to 48000 (the MPEG rates). |

All but WAV need the `compress` extra (see [Install](#install)), which
installs `soundfile`.
`--quality Q` (0-1, default 0.5) trades size for quality in the lossy
formats; for FLAC it only changes encoding speed against size.

The input is a MIDI file (converted first; `-p` picks the instrument
parameter file) or a text file holding one `` hex`...` `` song. The file's
content decides which, not its extension. `--volume` is the game's
`music.volume()` (0-255, default 128 like Arcade, which plays songs 18 dB below
full scale), `--no-velocity` plays every note at full velocity (as older Arcade
versions did), and `--rate` sets the sample rate (default 48000 Hz).

Songs are written at 125 BPM, where a tick is exactly 20 ms. Like in the
simulator, songs converted by older versions (at 120 BPM) play about 4% fast,
because Arcade rounds their 20.83 ms ticks down to 20 ms; convert them again to
fix it. On real hardware, busy passages can still play slower than written.

Checked against a recording of the simulator, the render matches to within
about 0.1 dB in level, tone and timing. A progress bar is shown on
stderr when it's a terminal and `tqdm` is installed (it comes with the `audio`
extra).

`-j N` (`--jobs`) renders in N worker processes, and `-j` alone (or `-j auto`)
uses one per CPU, like a compiler's `-j`. On 6 cores a 3.5-minute song renders
about 4x faster. Without `-j` (or with `-j 1`) no worker processes are started,
and in Pyodide `-j` is ignored. With workers the samples can differ from a
serial render by float rounding, which doesn't show in 16-bit output. A bare
`-j` takes a number that follows it, so put it after INPUT (or write
`-j auto`). `tune replace` and `tune sample` take `-j` too, for `--audio`.

### Defining your own instrument parameter file

If you would like to create your own instrument parameter file, start from a
copy of the bundled one, which was tuned by me, or from a blank template:

```commandline
midi2mkcd params show -o "my_params.yaml"
midi2mkcd params show --blank -o "my_params.yaml"
```

The bundled file is
[`instrument_params.yaml`](src/midi2mkcd/resources/instrument_params.yaml);
its header comment documents the YAML format and units. In the
[`examples`](examples) directory,
[`instrument_params_2.yaml`](examples/instrument_params_2.yaml) was generated
completely by Claude and sounds interesting.
[`instrument_params_old.yaml`](examples/instrument_params_old.yaml) is the
bundled file as it was before it was balanced with `params balance` (see
[Balancing instrument loudness](#balancing-instrument-loudness)), for songs
tuned against it; use it with `-p`.

`params check` lints a file without playing anything and prints one problem per
line (out-of-range values, invalid or duplicate entries, and General MIDI
instruments or drum notes with no entry). It exits with status 1 if it found
any:

```commandline
midi2mkcd params check -p "my_params.yaml"
```

### Balancing instrument loudness

Instruments tuned one at a time can each sound fine alone but be unbalanced in a
song. In the bundled file before balancing, for example, sine instruments
measured about 10 dB louder than square and sawtooth ones playing the same note,
though bright waves like square and sawtooth can sound louder than they
measure, so trust your ears over the numbers. `params balance` renders every instrument at a few notes across its General MIDI
program's usual range (and every drum once), measures how loud each sounds
(peak 100 ms ITU-R BS.1770 K-weighted power, as on a flat speaker) and scales
amplitudes so each one reaches a common reference level plus an offset for its
family, waveform or drum role. It writes a copy with only those numbers changed
(comments and layout are kept) and `melodic_pitch_comp_k` set to 0, and prints a
before/after table. Needs the `audio` extra.

```commandline
midi2mkcd params balance -p "my_params.yaml" -o "balanced.yaml" -j
midi2mkcd params balance -p "my_params.yaml" -o "balanced.yaml" --offsets "offsets.yaml"
```

By default the reference level is the highest that keeps every amplitude at most
1024, so most instruments get quieter; turn the game's `music.setVolume()` up to
make up for it. The default offsets favour bass and leads over pads and strings,
and kicks and snares over hi-hats and cymbals. Change them with `--offsets`, a
YAML file merged over the defaults:

```yaml
families: { strings: -2, synth_pad: -4 }
waveforms: { sawtooth: 3, square_50: 3 }  # added to the family's offset
programs: { 73: -2 }                      # replaces family + waveform
drum_roles: { hihat: -8 }
drums: { 42: -9 }
```

`--mode range` keeps the current balance (as heard at MIDI 60) and only evens
out the difference between that and each instrument's usual range. This
balances instruments heard alone, not masking in a dense mix, so listen to the
result in Arcade.

To see what a song needs, `tune report` lists the instruments and drum notes it
uses (with their General MIDI names), their note and velocity ranges, and
whether your file has an entry for each:

```commandline
midi2mkcd tune report "basic_test.mid" -p "my_params.yaml"
```

```
kind     number  name                  notes  range  velocity  mapped
melodic  0       Acoustic Grand Piano  14     53-67  60-100    yes
melodic  48      String Ensemble 1     3      48-55  80-80     NO
drum     36      Bass Drum 1           4      36-36  100-100   yes
```

If instruments sound swapped, the lines after the table list any program
changes that were ignored because another track sets the same channel at the
same time (see [MuseScore exports](#musescore-exports)).

You can use something like
[SpessaSynth](https://spessasus.github.io/SpessaSynth/) as it is a simple web
app that you can use to reference your favorite MIDI sound font files when
defining your own file. (it is a good MIDI visualizer as well)

All `tune` commands take `--allow-incomplete`, which skips incomplete or
invalid entries in the `-p` file instead of failing, since the file you are
working on may not have every instrument defined yet. (A song that uses a
skipped instrument still fails.)

#### Defining melodic instruments

This tool supports all 128 general MIDI 1 instruments. The following commands
can be helpful as you write or tune melodic instruments, alongside
[this tool](https://arcade.makecode.com/18336-29202-55655-79439) by @riknoll.

`basic_test.mid` can be a simple song written for the piano or any other
instrument. `tune replace --melodics N` plays every melodic note with MIDI
program N (0-127) and outputs code ready to play (`-f code` is the default
here). `--copy` also copies it to the clipboard.

```commandline
midi2mkcd tune replace "basic_test.mid" --melodics 48 -p "my_params.yaml" --allow-incomplete --copy
```

`tune sample --melodics` outputs one program that plays the song several
times, once per instrument, useful to compare multiple instruments in a family
together. Use commas to separate what you want (e.g. `1,2,4-6` -> [1, 2, 4, 5,
6]).

```commandline
midi2mkcd tune sample "basic_test.mid" --melodics 3-6 -p "my_params.yaml" --allow-incomplete --copy
```

To listen without pasting into Arcade, give either command `--audio OUT`
(or its older name `--wav`) instead of `-o`/`--copy`/`-f`: it renders the
result the way `render` does, in the format of OUT's extension (see
[Listening without Arcade](#listening-without-arcade); needs the `audio`
extra, and `compress` for formats other than WAV). `tune sample --audio` plays
the songs one after another, 1 s apart, and logs when each instrument starts
(e.g. `0:04 program 4 (Electric Piano 1)`).

```commandline
midi2mkcd tune sample "basic_test.mid" --melodics 3-6 -p "my_params.yaml" --allow-incomplete --audio "sample.wav"
```

#### Defining drum notes

This tool only supports the standard drum kit, so define notes 27 through 87.

The drum counterparts of the commands above are `--drums`: `tune replace
--drums N` plays every drum note as drum note N, and `tune sample --drums`
plays the song once per drum note in a range. (`tune replace` accepts
`--melodics` and `--drums` together.)

```commandline
midi2mkcd tune replace "basic_test_3.mid" --drums 38 -p "my_params.yaml" --allow-incomplete --copy
midi2mkcd tune sample "basic_test_3.mid" --drums 35-40 -p "my_params.yaml" --allow-incomplete --copy
```

### Hearing the instruments in a MIDI editor

`params soundfont` renders every instrument in a params file the way the
simulator plays it and writes an SF2 SoundFont, so you can hear roughly what
Arcade will play while you write the song in a MIDI editor. Melodic programs
are bank 0 presets 0-127 and the drum kit is bank 128 preset 0. Samples are as
loud as Arcade at velocity 127 and the default `music.volume()` (`--volume` to
change), and loudness follows velocity linearly, as in the simulator. Needs the
`audio` extra.

```commandline
midi2mkcd params soundfont -p "my_params.yaml" -o "arcade.sf2"
midi2mkcd params soundfont -o "arcade_small.sf2" --step 3
midi2mkcd params soundfont -o "arcade_small.sf3" --step 3
```

Rendering every note of the bundled params gives a ~350 MB file at the default
22050 Hz (about 15 s to build); `--step N` renders every Nth note and
pitch-shifts the others, and `--notes` limits the range (the default, MIDI
23-119, is the simulator's frequency table). With `--step 3` the SF2 is
~150 MB.

An output ending in `.sf3` writes an SF3 instead: the same SoundFont with each
sample compressed as Ogg Vorbis (`--quality`, 0-1, default 0.5). With
`--step 3` it is ~32 MB, and `--step 12` (~8.5 MB) still sounds good. Every sample carries a few KB of Vorbis headers, so
short samples shrink less than long ones. FluidSynth, MuseScore, Polyphone and
SpessaSynth read SF3, but not every player does. It needs the `compress`
extra.

`-j` renders (and for SF3, encodes) the samples in worker processes, as for
`render`: on 6 cores the full SF2 builds about 2.5x faster and the SF3 about 5x
faster. The SoundFont is the same either way.

The SoundFont is a preview, not an exact copy:

* Held notes loop a slice of the sustain, crossfaded at the loop end.
* The SF2 release only approximates Arcade's (which is linear in amplitude).
* With one velocity layer, pitch compensation is applied without Arcade's clamp
  at velocity 127, so loud low notes can be louder than in Arcade.
  `--velocity-layers N` renders exact levels at N times the size.
* Synths differ in how they apply SoundFont velocity curves and releases.

### Use as a library

`midi2mkcd` is also an importable library. `convert()` takes MIDI bytes, a
binary file object or a path, and optionally instrument parameters as YAML
text (or a mapping from `load_instrument_params()`); without them it uses the
bundled parameters.

```python
from pathlib import Path

from midi2mkcd import convert

result = convert(Path("song.mid").read_bytes())
print(result.to_typescript("code"))  # "hex" (default), "code" or "code_extra"
for warning in result.warnings:  # e.g. the simulator crash-risk warning
    print(warning)
```

Pass `progress=callback` to get `callback(done, total)` after each conversion
step (it starts with `(0, total)`), e.g. to show a progress bar in a web front
end where conversion is slower.

#### Errors

Errors from bad input are subclasses of `midi2mkcd.Midi2MkcdError`:

| Exception                | Raised when                                                                      |
|--------------------------|----------------------------------------------------------------------------------|
| `InvalidMidiError`       | The MIDI could not be parsed.                                                    |
| `InstrumentParamsError`  | Bad YAML, invalid entries, or an instrument the song uses has no entry.          |
| `SongConstraintError`    | The song can't fit Arcade's song format.                                         |
| `InvalidSongError`       | Arcade song text can't be read back.                                             |
| `MissingDependencyError` | An optional dependency (such as numpy) isn't installed.                          |

The library only logs through the standard `logging` module (the `midi2mkcd`
logger) and never prints.

#### Other modules

- **Tuning:** the tuning tools are in `midi2mkcd.tuning`.
- **Recovering MIDI:** `midi2mkcd.song_to_midi.song_to_midi(text, params=None)`
  returns recovered MIDI file bytes. It takes `progress=callback` too.
- **Audio** (`midi2mkcd.audio`, needs numpy):
  - `render_song(result.song)` gives float32 samples. Pass `progress=callback`
    to get `callback(done, total)` per sound, and `jobs=N` for N worker
    processes (`jobs=None` for one per CPU; the default `1` starts none).
  - `to_wav_bytes(samples)` gives a WAV file.
  - `to_audio_bytes(samples, rate, fmt, quality=None)` gives any of `"wav"`,
    `"flac"`, `"ogg"`, `"opus"` or `"mp3"`; `audio_format_for(path)` picks the
    format from a file extension.
  - To render several songs one after another, `songs_events(songs)` lays them
    out 1 s apart for `synthesize`. `tuning.melodic_samples` /
    `tuning.drum_samples` give the songs `tune sample` plays.
- **SoundFont:** `midi2mkcd.soundfont.build_soundfont(params, SoundFontOptions(...))`
  returns SF2 file bytes (SF3 with `SoundFontOptions(sf3=True)`), and takes
  `jobs` too.

### Help text

```commandline
usage: midi2mkcd [-h] [--version]
                 {convert,recover-midi,render,tune,params} ...

Convert a MIDI file to a MakeCode Arcade song.

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit

commands:
  {convert,recover-midi,render,tune,params}
    convert             Convert a MIDI file to Arcade code.
    recover-midi        Recover a MIDI file from a converted song (lossy).
    render              Render a MIDI file or converted song to audio, as the
                        simulator plays it.
    tune                Tools for auditioning instrument parameters against a
                        song.
    params              Print, check or export instrument parameter files.

Run 'midi2mkcd COMMAND -h' for a command's options.
```

```commandline
usage: midi2mkcd convert [-h] [-f {hex,code,code_extra}] [-p PARAMS] [-o OUT]
                         [--copy] [-v]
                         INPUT

Convert a MIDI file to a MakeCode Arcade song.

positional arguments:
  INPUT                 MIDI file to convert.

options:
  -h, --help            show this help message and exit
  -f, --format {hex,code,code_extra}
                        hex: a hex`...` literal.
                        code: a statement that plays the song in Arcade.
                        code_extra: constants for the Song-Visualizer project.
                        Default: hex.
  -p, --params PARAMS   Instrument parameter YAML file. Default: the bundled
                        parameters (see 'midi2mkcd params show').
  -o, --output OUT      Write the output to this file (UTF-8, overwritten if
                        it exists). Default: stdout.
  --copy                Also copy the output to the clipboard (needs the
                        'optional' extra: pip install "midi2mkcd[optional]").
  -v, --verbose         Show debug logging on stderr, and tracebacks for
                        errors.
```

```commandline
usage: midi2mkcd recover-midi [-h] [-p PARAMS] -o OUT [-v] INPUT

Turn a converted song back into a MIDI file, for when the original
is lost. Lossy: timing is quantized, note lengths include the gate
fix, and velocities are approximate.

INPUT is convert's output in any format. A code_extra file gives the
exact programs, drum notes and lyrics; otherwise programs and drums
are found by matching each track's instrument against PARAMS, and
lyrics are lost.

positional arguments:
  INPUT                Text file with one hex`...` song (convert's output).

options:
  -h, --help           show this help message and exit
  -p, --params PARAMS  The instrument parameter YAML the song was converted
                       with, to match instruments and undo pitch compensation.
                       Default: the bundled parameters.
  -o, --output OUT     MIDI file to write (overwritten if it exists).
                       Required: binary output never goes to stdout.
  -v, --verbose        Show debug logging on stderr, and tracebacks for
                       errors.
```

```commandline
usage: midi2mkcd render [-h] [-p PARAMS] [--rate HZ] [--volume 0-255]
                        [--no-velocity] [--quality 0-1] [-j [N]] -o OUT [-v]
                        INPUT

Synthesize a song the way the MakeCode Arcade simulator plays it
(Chrome's Web Audio) and write a mono audio file. Needs numpy:
pip install "midi2mkcd[audio]".

The format comes from OUT's extension: .wav (16-bit PCM) or, with
soundfile (pip install "midi2mkcd[compress]"), .flac (lossless),
.ogg (Vorbis), .opus (only at 8, 12, 16, 24 or 48 kHz) or .mp3
(8 to 48 kHz).

INPUT is a MIDI file (converted first, with PARAMS) or a text file
with one hex`...` song (convert's output in any format). The type
is decided by the file's content, not its extension.

Like in the simulator, songs converted by older versions (at 120 BPM)
play 4% fast.

positional arguments:
  INPUT                MIDI file, or text file with one hex`...` song.

options:
  -h, --help           show this help message and exit
  -p, --params PARAMS  Instrument parameter YAML file for MIDI input. Default:
                       the bundled parameters. Not allowed for song text
                       input, whose instruments are in the song.
  --rate HZ            Sample rate. Default: 48000.
  --volume 0-255       music.volume() in the game. Default: 128, Arcade's
                       default.
  --no-velocity        Play every note at full velocity, as Arcade versions
                       that ignore the velocity section do.
  --quality 0-1        Compression quality for Ogg, Opus and MP3: higher is
                       better and bigger. Default: 0.5. For FLAC it only
                       trades encoding speed against size; ignored for WAV.
  -j, --jobs [N]       Render in N worker processes. -j alone (or -j auto)
                       uses one per CPU, like a compiler's -j. Default: 1,
                       which uses no worker processes.
  -o, --output OUT     Audio file to write: .wav, .flac, .ogg, .opus or .mp3
                       (overwritten if it exists). Required: binary output
                       never goes to stdout.
  -v, --verbose        Show debug logging on stderr, and tracebacks for
                       errors.
```

```commandline
usage: midi2mkcd tune [-h] {replace,sample,report} ...

Tools for auditioning instrument parameters against a song.

options:
  -h, --help            show this help message and exit

commands:
  {replace,sample,report}
    replace             Convert the song with every melodic and/or drum
                        instrument replaced.
    sample              Play the song once per instrument in a range.
    report              List the instruments and drum notes the song uses.
```

```commandline
usage: midi2mkcd params [-h] {show,check,soundfont} ...

Print, check or export instrument parameter files.

options:
  -h, --help            show this help message and exit

commands:
  {show,check,soundfont}
    show                Print the bundled instrument parameters (or a blank
                        template).
    check               Lint an instrument parameter file.
    soundfont           Export the instruments as an SF2 or SF3 SoundFont, for
                        a MIDI editor.
```

```commandline
usage: midi2mkcd params soundfont [-h] [-p PARAMS] [--notes RANGE] [--step N]
                                  [--rate HZ] [--velocity-layers N]
                                  [--volume 0-255] [--allow-incomplete]
                                  [--quality 0-1] [-j [N]] -o OUT [-v]

Render every instrument in PARAMS the way the simulator plays it
and write an SF2 SoundFont: General MIDI programs in bank 0 and
the drum kit in bank 128, as loud as Arcade at the given volume.
Needs numpy: pip install "midi2mkcd[audio]".

Melodic samples loop their sustain, and the SF2 release only
approximates Arcade's. Rendering every note gives a large file
(hundreds of MB): use --step to render fewer notes, or write an
SF3 (OUT ending in .sf3: samples compressed with Ogg Vorbis, read
by FluidSynth, MuseScore, Polyphone and SpessaSynth; needs
soundfile: pip install "midi2mkcd[compress]").

options:
  -h, --help           show this help message and exit
  -p, --params PARAMS  Instrument parameter YAML file. Default: the bundled
                       parameters.
  --notes RANGE        MIDI notes to map, e.g. "36-96". Default: 23-119, the
                       simulator's frequency table (others play with no
                       pitch).
  --step N             Render every Nth note and pitch-shift the others from
                       it. Default: 1 (every note).
  --rate HZ            Sample rate. Default: 22050.
  --velocity-layers N  Render N velocity layers per note, for Arcade's exact
                       loudness with pitch compensation, at N times the size.
                       Default: 1.
  --volume 0-255       music.volume() to match. Default: 128, Arcade's
                       default.
  --allow-incomplete   Skip incomplete or invalid entries in the params file
                       instead of failing.
  --quality 0-1        Compression quality for SF3 samples: higher is better
                       and bigger. Default: 0.5. Ignored for SF2.
  -j, --jobs [N]       Render (and for SF3, encode) samples in N worker
                       processes. -j alone (or -j auto) uses one per CPU, like
                       a compiler's -j. Default: 1, which uses no worker
                       processes.
  -o, --output OUT     SoundFont to write: SF3 if it ends in .sf3, else SF2
                       (overwritten if it exists). Required: binary output
                       never goes to stdout.
  -v, --verbose        Show debug logging on stderr, and tracebacks for
                       errors.
```

Each other `tune` and `params` subcommand has its own `-h` too.

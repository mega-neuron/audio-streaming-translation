# Live JA → EN meeting interpreter

Listens to whatever your PC is playing — Teams, Zoom, Meet, Slack huddles — and
shows a running English translation on the left and the Japanese, with furigana
or rōmaji, on the right, while the meeting is still happening.

```
┌───────────────────────────────────┬───────────────────────────────────┐
│ ENGLISH                           │ 日本語                             │
├───────────────────────────────────┼───────────────────────────────────┤
│                                   │      らいしゅう      みつ            │
│ Please submit the quote by        │ 来週までに見積もりを提出してください。   │
│ next week.                        │ Raishuu made ni mitsumori wo …    │
└───────────────────────────────────┴───────────────────────────────────┘
```

```
system audio ──► WASAPI loopback ──► 24 kHz mono PCM ──► OpenAI Realtime ──┬─► Japanese  ┐
   (Windows)      no virtual cable      resampled                          └─► English   ├─► browser
                                                                                         ┘
```

One socket does both jobs: input transcription reports what was actually said
(the Japanese) and the model's reply is the translation (the English), so the
two halves of a subtitle come from the same turn and stay in step.

## Setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

copy .env.example .env       # then put your key in OPENAI_API_KEY
```

Get a key from [platform.openai.com/api-keys](https://platform.openai.com/api-keys).

## Run

```powershell
.\.venv\Scripts\python.exe -m livetl
```

Your browser opens on <http://127.0.0.1:8760>. Join the meeting as usual and the
subtitles start when someone speaks. Put the tab on a second monitor, or in a
narrow window beside the call.

| Key | |
|---|---|
| `M` | pause / resume listening |
| `R` | cycle pronunciation: furigana → rōmaji → off |
| `J` | show or hide the Japanese column |
| `+` `-` | text size |

Hiding the Japanese collapses the page to a single English column. All of these
are remembered between sessions.

**Save** downloads the whole meeting as Markdown, with the Japanese, the rōmaji
and the English.

## Pronunciation

Furigana and rōmaji are generated locally by a morphological analyser — no API
calls, no added latency, no cost — and appear once a line is finalised. While a
sentence is still streaming the Japanese shows plain, because readings computed
over half a sentence would be wrong and would visibly jitter.

The two use deliberately different sources: ruby text has to match how a word is
*written*, while rōmaji has to match how it *sounds*. So the topic particle は
appears as は in the furigana and as `wa` in the rōmaji, and 学校へ becomes
`gakkou e`. Loanwords are transliterated rather than translated back —
プロジェクト is `purojekuto`, not "project" — since the point is what you will
hear.

Readings come from a dictionary, so rare names and unusual kanji compounds are
occasionally read wrong. Adding them to `LIVETL_KEYWORDS` helps the transcriber
get the surface text right, which is what the readings are derived from.

## Choosing what it listens to

It captures the loopback of your **default playback device**, so it hears the
other participants and not you. Switch your Windows output device and it follows
on the next restart.

To pin a specific device:

```powershell
.\.venv\Scripts\python.exe -m tools.list_devices    # shows indices
```

then set `LIVETL_DEVICE_INDEX` in `.env`.

Two caveats worth knowing:

- It hears **only what reaches your speakers**. In a face-to-face meeting where
  people talk in the room, there is nothing on the loopback to capture — that
  needs a microphone source instead.
- Anything else playing on that device (a video, a notification chime) goes to
  the model too. Mute other apps, or give the meeting its own output device.

## Teaching it your team's vocabulary

The single highest-value setting. Put the names the recogniser keeps mangling —
colleagues, products, your company, recurring project codenames — into
`LIVETL_KEYWORDS` as a comma-separated list:

```ini
LIVETL_KEYWORDS=Tanaka-san, Kawasaki, Hikari project, ringi
```

These go to the transcriber as recognition hints *and* into the translator's
instructions, so names are both heard correctly and spelled the way your team
writes them.

## Cost

Realtime audio is billed per minute of audio, so an hour-long meeting is not
free. Two things keep it down:

- **`LIVETL_MODEL` defaults to `gpt-realtime-mini`**, the cheaper model. If
  translations feel flat or miss nuance in keigo, switch to `gpt-realtime` —
  it is a one-line change in `.env` and the main quality lever you have.
- **The silence gate is on**, so the quiet parts of a meeting are not streamed
  or billed.

Check current per-minute rates on OpenAI's pricing page before a long meeting.

## Tuning

All optional, all in `.env`.

| Setting | Default | |
|---|---|---|
| `LIVETL_MODEL` | `gpt-realtime-mini` | Translation quality. `gpt-realtime` is better and dearer. |
| `LIVETL_TRANSCRIBE_MODEL` | `gpt-4o-mini-transcribe` | Produces the Japanese column. Falls back to `whisper-1` automatically if unavailable. |
| `LIVETL_LANGUAGE` | `ja` | Language hint. Improves accuracy and latency; clear it for mixed-language meetings. |
| `LIVETL_VAD_EAGERNESS` | `medium` | How readily a pause ends a turn. `high` shows subtitles sooner but chops sentences; `low` waits for a complete thought. |
| `LIVETL_SILENCE_GATE` | `1` | Skips near-silent audio so you are not billed for the quiet parts. |
| `LIVETL_SILENCE_THRESHOLD` | `0.006` | Raise if background noise keeps the stream open; lower if quiet speakers get clipped. |
| `LIVETL_SILENCE_HANGOVER_MS` | `1500` | Audio kept streaming after speech stops. This is what lets the model decide a sentence has ended, so do not drop it far below ~1s or the last line of each utterance will hang unfinished. |

Run `python -m tools.list_models` to see which models your key can actually
reach.

With the gate on, a long silence means no audio is sent and the API may close an
idle session. That is fine — it reconnects on its own, and you will see the dot
flick amber. Set `LIVETL_SILENCE_GATE=0` to hold the connection open instead.

## How the translation behaves

The model is instructed to act as an interpreter, not a participant: output only
English, keep names and figures exact, translate keigo into ordinary polite
business English, and stay silent when there is no speech. If someone asks a
question in the meeting it translates the question rather than answering it.
Japanese business terms with no clean equivalent (*nemawashi*, *ringi*) are kept
in romaji with a short gloss the first time.

That prompt lives in [`livetl/config.py`](livetl/config.py) as
`BASE_INSTRUCTION`. It is the first thing to edit if the register is off for
your team — for example if you would rather have literal translations.

## Layout

| | |
|---|---|
| [`livetl/audio.py`](livetl/audio.py) | WASAPI loopback capture, downmix, resample, silence gate |
| [`livetl/realtime.py`](livetl/realtime.py) | Realtime session, reconnection, JA/EN segment assembly |
| [`livetl/reading.py`](livetl/reading.py) | Furigana and rōmaji |
| [`livetl/server.py`](livetl/server.py) | FastAPI app, WebSocket fan-out, export |
| [`livetl/transcript.py`](livetl/transcript.py) | Segment record and Markdown output |
| [`livetl/web/`](livetl/web/) | The page |

## Tests

```powershell
.\.venv\Scripts\python.exe -m tests.run
```

No API key or audio device needed. They cover the resampling (a pitch-shift bug
would silently produce nonsense translations), the turn logic that decides which
Japanese belongs with which English, and the readings.

## Privacy

Meeting audio is sent to OpenAI's API. If your company treats meeting content as
confidential, check that this is permitted before using it — and note that a
fully local build (whisper.cpp) is possible if it is not.

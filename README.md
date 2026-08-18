# Live JA → EN meeting interpreter

Listens to whatever your PC is playing — Teams, Zoom, Meet, Slack huddles — and
shows the Japanese and a running English translation side by side in a browser
tab, while the meeting is still happening.

```
system audio ──► WASAPI loopback ──► 16 kHz mono PCM ──► Gemini Live ──┬─► Japanese  ┐
   (Windows)      no virtual cable      resampled                      └─► English   ├─► browser
                                                                                     ┘
```

One socket does both jobs: Gemini reports what it heard (the Japanese) and
answers with the translation (the English), so the two stay in step and there is
no second API hop to pay for or wait on.

## Setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

copy .env.example .env       # then put your key in GOOGLE_API_KEY
```

Get a key from [aistudio.google.com/apikey](https://aistudio.google.com/apikey).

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
| `J` | show or hide the Japanese |
| `+` `-` | text size |

**Save** downloads the whole meeting as Markdown with both languages.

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

## Tuning

All optional, all in `.env`.

| Setting | Default | |
|---|---|---|
| `LIVETL_MODEL` | `gemini-2.0-flash-live-001` | Run `python -m tools.list_models` to see what your key can reach. A newer live model usually reads Japanese better — worth trying if translations feel flat. |
| `LIVETL_SILENCE_GATE` | `1` | Skips near-silent audio so you are not billed for the quiet parts of a meeting. |
| `LIVETL_SILENCE_THRESHOLD` | `0.006` | Raise it if room noise keeps the stream open; lower it if quiet speakers get clipped. |
| `LIVETL_SILENCE_HANGOVER_MS` | `1500` | Audio kept streaming after speech stops. This is what lets the model decide a sentence has ended, so do not drop it far below ~1s or the last line of each utterance will hang unfinished. |

With the gate on, a long silence means no audio is sent, and the API may close
an idle session. That is fine — it reconnects on its own within a second or two,
and you will see the dot flick amber. Set `LIVETL_SILENCE_GATE=0` to hold the
connection open continuously instead, at the cost of streaming silence.

## Long meetings

Live sessions do not last forever. The server sends a warning before it drops
one, and the app reconnects immediately, resuming the previous session and
compacting its context so a two-hour meeting keeps working. Reconnects lose at
most the sentence in flight.

## How the translation behaves

The model is instructed to act as an interpreter, not a participant: output only
English, keep names and figures exact, translate keigo into ordinary polite
business English, and stay silent when there is no speech. If someone asks a
question in the meeting it translates the question rather than answering it.
Japanese business terms with no clean equivalent (*nemawashi*, *ringi*) are kept
in romaji with a short gloss the first time.

That prompt lives in [`livetl/config.py`](livetl/config.py) as
`SYSTEM_INSTRUCTION`. It is the first thing to edit if the register is off for
your team — for example if you would rather have literal translations, or want
your product names spelled a particular way.

## Layout

| | |
|---|---|
| [`livetl/audio.py`](livetl/audio.py) | WASAPI loopback capture, downmix, resample, silence gate |
| [`livetl/gemini.py`](livetl/gemini.py) | Live session, reconnection, JA/EN segment assembly |
| [`livetl/server.py`](livetl/server.py) | FastAPI app, WebSocket fan-out, export |
| [`livetl/transcript.py`](livetl/transcript.py) | Segment record and Markdown output |
| [`livetl/web/`](livetl/web/) | The page |

## Tests

```powershell
.\.venv\Scripts\python.exe -m tests.run
```

No API key or audio device needed. They cover the resampling (a pitch-shift bug
would silently produce nonsense translations) and the JA/EN segment pairing.

## Privacy

Meeting audio is sent to Google's Gemini API. If your company treats meeting
content as confidential, check that this is permitted before using it — and note
that a fully local build (whisper.cpp) is possible if it is not.

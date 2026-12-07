# Voice

## Two different ElevenLabs products

They are easy to confuse, and your screenshots show both stories at once.

**1. ElevenLabs TTS** — a plain REST API that turns text into audio. This is
what Open WebUI uses. It is what `ELEVENLABS_API_KEY` and `ELEVENLABS_VOICE_ID`
in `.env` configure. No websockets, nothing to keep alive. If `./stack doctor`
says the key and voice resolve, this half is wired.

**2. ElevenLabs Agents** (the `elevenlabs.io/app/agents` page in your
screenshot) — a *hosted* conversational agent with its own prompt, its own
turn-taking, and a live websocket to the browser. It is a separate product from
the TTS your assistant uses. You do not need it for the stack in this repo.

## About that red banner

> No user message received for 60 seconds – the websocket connection was closed,
> or a network error occurred.

This is Agents, not TTS, and in the state shown it is **not a bug**. The page
was sitting on "Ready to start chatting? / Start Chat" with an open socket and
nothing sent. Agents closes an idle session; the banner is the socket reporting
its own timeout. Click Start Chat and actually send a turn and it goes away.

It becomes a real problem only if it fires *mid-conversation*. Then, in order:

- **Microphone permission.** In voice mode Safari must have granted the mic. If
  it hasn't, the agent hears silence and times out exactly like an idle tab.
  Safari → Settings for elevenlabs.io → Microphone → Allow. Note that mic access
  needs HTTPS; `http://localhost` is blocked in some browsers.
- **Turn timeout.** The agent's own `turn_timeout` (how long it waits through
  silence before taking a turn) is configurable per agent, 1–30 seconds. Too
  short and it talks over you; too long and it feels dead.
- **Max conversation duration.** Defaults to 600 seconds. A long session ending
  abruptly at the ten-minute mark is this, not a network fault.
- **Safari specifically.** If it works in Chrome and not Safari, it is almost
  always the mic permission or an autoplay restriction, not your network.

## Speech to text

`AUDIO_STT_ENGINE` is blank by default, which means Open WebUI transcribes with
a local faster-whisper model: no API key, no per-minute cost, and your audio
never leaves the machine. `WHISPER_MODEL=base` is the speed/accuracy tradeoff to
start with; `small` is noticeably better and roughly three times the memory.

The model downloads on first use, so the first thing you say takes a while and
everything after is fast. If it never finishes, the Docker VM is out of memory —
see step 1 in the README.

Set `AUDIO_STT_ENGINE=openai` or `deepgram` instead if you want lower latency
and don't mind the audio going to a third party.

# Privé Assistant — local AI stack

A personal assistant that runs on your Mac: **Open WebUI** as the front end,
**Ollama** for local models, **ElevenLabs** for voice in and out. Every setting
lives in `.env` and every byte of chat history lives in one Docker volume, so
the whole thing survives a reboot, a Docker Desktop update, and a bad night.

```
  you ──▶ Open WebUI  (Docker, :3000)
             │
             ├─▶ Ollama          native on macOS, :11434   ← the GPU lives here
             ├─▶ OpenAI API      optional, hosted models
             ├─▶ ElevenLabs TTS  the assistant's voice
             └─▶ Whisper STT     in-container, free, private
```

## Why Ollama is not in this compose file

Docker Desktop on macOS cannot pass the Mac's GPU into a container. An Ollama
running inside Docker would be CPU-only and several times slower, and it would
be fighting Open WebUI for the same small VM memory budget. So Ollama runs
natively and Open WebUI reaches it at `host.docker.internal:11434`.

## Setup, in order

**1. Give Docker more memory.** Your Docker VM is at 3.73 GB. Open WebUI plus
Whisper wants more headroom than that. Docker Desktop → Settings → Resources →
Memory → **8 GB** minimum, then Apply & Restart.

**2. Install and start Ollama natively, pull a model.**

```sh
brew install ollama
brew services start ollama
ollama pull llama3.2          # ~2 GB, a good first local model
```

**3. Configure this stack.**

```sh
cd prive-ai-stack
./stack init                  # creates .env, generates a session key
```

Then open `.env` and fill in two things from elevenlabs.io:
- `ELEVENLABS_API_KEY` — profile → API Keys
- `ELEVENLABS_VOICE_ID` — Voices → your voice → copy the **ID**, not the name

**4. Retire the hand-started container.** You have one running from a bare
`docker run`. Compose adopts its data volume, but not the container itself:

```sh
docker stop open-webui && docker rm open-webui
```

Your chats are safe — they are in the `open-webui` *volume*, which this compose
file claims by name. Confirm before you delete anything:

```sh
docker volume inspect open-webui   # should exist and predate today
```

**5. Start it and check every wire.**

```sh
./stack up
./stack doctor
```

`doctor` checks Docker, `.env`, Ollama reachability and model count, the
ElevenLabs key *and* voice ID against the live API, the web UI's health
endpoint, the data volume, and whether you have a backup. It exits non-zero if
anything critical is down, so it works in a cron job too.

**6. Turn the voice on inside the UI.** The env vars set the defaults, but
per-user settings override them. In Open WebUI: Settings → Audio → confirm TTS
reads *ElevenLabs*, then pick your voice. Admin Panel → Settings → Audio holds
the instance-wide default.

**7. Back it up before you trust it.**

```sh
./stack backup
```

## Day to day

| | |
|---|---|
| `./stack up` / `down` | start / stop |
| `./stack doctor` | is anything broken |
| `./stack logs` | follow the logs |
| `./stack backup` | snapshot chats and settings into `./backups` |
| `./stack update` | backup, pull latest images, restart |
| `./stack restore <file>` | roll back |

`restart: unless-stopped` means the stack comes back on its own after a reboot,
as long as Docker Desktop is set to start at login.

## Voice

See [`VOICE.md`](VOICE.md) — how the two ElevenLabs products differ, and what
the websocket timeout on the Agents page actually means.

## Security

- `.env` is gitignored. It holds live API keys. Never commit it.
- `ENABLE_SIGNUP=false` — the first account you create becomes admin; after
  that nobody else can register.
- Port 3000 binds to all interfaces. On a shared or public network, put it
  behind a reverse proxy with TLS, or change the mapping to `127.0.0.1:3000:8080`.

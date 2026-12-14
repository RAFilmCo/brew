# Architecture

```
        "Alexa, ask my assistant what's on my plate"
                        |
                   Echo Show 1st gen  (classic Alexa, office hub)
                        |
                   Amazon Alexa service
                        |  signed HTTPS POST, ~8s deadline
                        v
   +---------------------------------------------------+
   |  bridge_server.py                                  |
   |    1. alexa_verify: signature, replay, skill ID    |
   |    2. per-user rolling conversation history        |
   |    3. Claude (Messages API + tools, effort=low)    |
   |    4. answer in budget?  yes -> speak              |
   |                          no  -> defer + announce   |
   +---------------------------------------------------+
         |                    |                    |
         | tools              | slow work          | outbound
         v                    v                    v
   notes.md            research_deeply       announce.py
   (remember/recall)   (web search,          -> Home Assistant
                        high effort)            -> Echo speaks
```

## Why a custom skill, and not something cleverer

Four things people try first, and why they do not hold up:

| Idea | Reality |
|---|---|
| Replace the Alexa wake word with Claude | Not exposed. Alexa's own NLU owns the wake word; a skill is the only door. |
| Use Alexa+ as the model | Alexa+ is Amazon's assistant, not a hosting surface for yours - and an Echo Show 1st gen is excluded from it entirely. |
| Drive the Alexa app / website from code | No public API, credentials-based, breaks on every login change. Home Assistant's `alexa_media_player` does exactly this, which is why it is the *outbound-only* fallback and not the foundation. |
| Alexa Voice Service (AVS) | Puts Alexa on your own hardware. It is the opposite of what is wanted here. |

So: a custom skill, kept permanently in the developer console's **development
stage**. That stage is not a limitation - it works on every Echo on the account,
needs no certification, and never faces review. Publishing would only matter if
other people needed it.

## The two lanes

**Voice lane** (must finish in ~6s): short answers, notes, recall, anything the
assistant already knows. `effort=low`, `max_tokens=1500`, at most 4 tool rounds.

**Background lane** (unbounded): `research_deeply` and any voice turn that
overruns its budget. Full effort, web search, result announced on the Echo and
saved to notes. The user hears "Still working on that one" and then, a minute
later, the Echo chimes with the answer.

Keeping these separate is what makes the thing feel fast without making it dumb.

## State

- **Conversation history** - in memory, per Alexa `userId`, carried across
  sessions for `CARRYOVER_SECONDS` (default 30 min) so a follow-up after a pause
  still makes sense. Lost on restart, deliberately: voice context is cheap to
  rebuild and stale context is worse than none.
- **Notes** - `NOTES_DIR/notes.md`, append-only markdown. Plain text on purpose:
  greppable, editable by hand, syncable, and readable by any other tool.
- **Transcript** - `NOTES_DIR/transcript.jsonl`, one line per turn. Set
  `LOG_TRANSCRIPT=0` to disable. It records what was *heard*, which is the only
  way to debug a mis-transcription.

## Security posture

The endpoint is a public URL that spends money and reads notes, so
`alexa_verify.py` runs on every request: certificate chain from Amazon's S3 path
only, chain validated to a system root with the `echo-api.amazon.com` SAN,
RSA-SHA1 signature over the raw body, a 150-second replay window, and a skill-ID
match. `ALEXA_SKIP_VERIFY=1` turns all of that off and exists only for local
tests - never set it on a reachable host.

The Home Assistant token in `.env` can control the whole house. Treat that file
like a password manager export.

---
name: alexa-echo-bridge
description: Connect an Amazon Alexa account and Echo devices (including an Echo Show 1st gen office hub) to a Claude-powered assistant - a custom Alexa skill endpoint that answers by voice, plus a path to announce answers, reminders, and job results back through the Echo. Use when the user wants to talk to their AI through Alexa, wire Alexa/Echo into their workflow, set up or debug the bridge server, change what the assistant can do by voice, or push spoken notifications to an Echo.
---

# Alexa / Echo <-> Claude bridge

Two directions, built separately because Amazon treats them very differently:

| Direction | Mechanism | Status |
|---|---|---|
| **Voice in** - "Alexa, ask my assistant …" -> Claude -> spoken answer | A custom Alexa skill whose endpoint is `scripts/bridge_server.py` | Fully supported, official API |
| **Voice out** - Claude/scripts -> Echo speaks unprompted | Home Assistant (`alexa_media_player`, or the official `alexa_devices` integration) driven by `scripts/announce.py` | Works, but unofficial - see `references/outbound-announcements.md` |

There is no official Amazon API that makes an arbitrary Echo speak on demand, and
no supported way to "log into the Alexa app" from code. Do not promise one.

## Before anything else: check the hardware

Run this check whenever a device is named. An **Echo Show 1st gen (2017)** runs
classic Alexa and is **excluded from Alexa+**; it no longer gets feature updates.
That is not a blocker here - it is the reason this design works: classic Alexa
still runs custom skills, and a custom skill is the only durable way to put a
personal assistant on that device. Alexa+ on newer hardware does *not* replace
this; it also does not expose an API for your own model. Say this plainly if the
user expects Alexa itself to become Claude - what they get is a named assistant
they invoke, not a replacement wake word.

## Working on this skill

1. **Never invent Alexa protocol details.** The request/response envelope, the
   directive shapes, and the signature rules are in
   `references/setup-alexa-skill.md`; anything not there, fetch from
   `developer.amazon.com/en-US/docs/alexa/`.
2. **Run `scripts/selftest.py` after touching `bridge_server.py`.** It pushes
   synthetic Alexa envelopes through the real handler and checks the security
   rules - no Amazon account, no API spend.
3. **Run `scripts/verify_setup.py --online` before blaming code** for a failure
   in a live setup. Most breakage is config: an unreachable endpoint, an expired
   Home Assistant token, a skill ID mismatch.
4. **Secrets never enter the repo.** `.env.example` is the template; the filled
   `.env` stays out of git. If the user pastes a token into chat, use it, but
   tell them to rotate it afterwards.

## The 8-second rule (the constraint that shapes everything)

Alexa kills a skill turn after roughly 8 seconds. So `bridge_server.py` gives
Claude `ANSWER_BUDGET_SECONDS` (default 6). If the answer lands in time, Alexa
speaks it. If not, Alexa says it will follow up, **the same job keeps running**,
and the finished answer is announced on the Echo. Anything genuinely slow
(current facts, comparisons, real analysis) goes to the `research_deeply` tool,
which returns instantly and announces later.

When adding a capability, decide which lane it belongs in. A tool that can take
more than ~2 seconds must not run inside the voice turn - hand it to the
background lane instead. Never "fix" a slow turn by raising the budget past 7.

## Setup, in order

Full detail per step is in `references/setup-alexa-skill.md`. The short path:

1. Amazon developer account **on the same email as the Amazon account the Echo is
   signed into** - otherwise the skill will never appear on the device.
2. Create a custom skill, set the invocation name (default: *my assistant*),
   import `assets/interaction-model.json`, build the model.
3. Stand the server up somewhere with a public HTTPS URL and a trusted
   certificate (Cloudflare Tunnel, Tailscale Funnel, a VPS, or ngrok for a
   day of testing). Self-signed certificates need the console's wildcard option.
4. Point the skill's endpoint at `https://<host>/alexa`, copy the skill ID into
   `ALEXA_SKILL_ID`.
5. Enable testing on the Test tab. The skill now works on every Echo on that
   account, under *Skills > Your Skills > Dev*, with no certification and no
   publishing.
6. For the outbound direction, follow `references/outbound-announcements.md`.

Then: `python scripts/verify_setup.py --online --public-url https://<host>`

## Extending it

- **New voice capability** -> add a tool to `TOOLS` in `bridge_server.py` and a
  handler branch in `run_tool`. Tools are how the assistant reaches the real
  world; the system prompt is only for *how it talks*.
- **New phrasing** -> `assets/interaction-model.json`, then rebuild the model in
  the console. `AMAZON.SearchQuery` samples must contain at least one carrier
  word (`"ask {query}"`, never a bare `"{query}"`).
- **Different personality or context** -> `assets/system-prompt.md`, re-read on
  every turn, no restart. Keep it short: it is billed on every request.
- **On-screen output for the Echo Show** -> the handler already sends a
  `BodyTemplate1` when the device reports the `Display` interface.

## Files

```
SKILL.md                        this file
.env.example                    every setting, documented
assets/interaction-model.json   voice model - import into the developer console
assets/system-prompt.md         who the assistant is (edit freely, no restart)
scripts/bridge_server.py        the skill endpoint: verify -> Claude -> speak
scripts/alexa_verify.py         request signature / replay / skill-ID checks
scripts/announce.py             make an Echo speak (CLI + importable)
scripts/verify_setup.py         preflight a live setup
scripts/selftest.py             offline protocol + security tests
references/architecture.md      how the pieces fit, and what Amazon does not allow
references/setup-alexa-skill.md the console walkthrough, endpoint, and hosting
references/outbound-announcements.md  making the Echo speak unprompted
references/troubleshooting.md   symptom -> cause, for both directions
```

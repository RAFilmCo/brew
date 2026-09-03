# Making the Echo speak unprompted

This is the harder half. Amazon has no public API that makes an Echo you own say
an arbitrary sentence on demand. Everything below is a workaround; pick by how
much fragility you can accept.

## Option A - Home Assistant + `alexa_media_player` (what `announce.py` uses)

A custom integration (installed through HACS) that signs into your Amazon account
and drives the same private endpoints the Alexa app uses. It can announce on any
Echo on the account, an Echo Show 1st gen included.

Setup:

1. Home Assistant running somewhere the bridge can reach.
2. HACS > Integrations > **Alexa Media Player** > install > restart.
3. Settings > Devices & Services > Add Integration > Alexa Media Player. Sign in
   with the Amazon account; expect a 2FA prompt. Adding the Amazon TOTP secret
   during setup is what keeps it from logging out every few weeks.
4. Your Echoes appear as `media_player.*` entities. Note the office one, e.g.
   `media_player.office_echo_show`.
5. Profile > Security > **Long-lived access token**. Put it, the HA URL, and the
   entity ID into `.env` (`HA_TOKEN`, `HA_BASE_URL`, `ANNOUNCE_TARGETS`).

```bash
python scripts/announce.py "The render finished."
python scripts/announce.py --mode tts "Reading you the summary now."
```

`announce` chimes first and cuts through what is playing; `tts` is plain speech
and is quieter but can be swallowed by music. The bridge uses `announce` for
deferred answers, which is the right default for a hub in an office.

**Known costs:** it breaks when Amazon changes login, needs a re-auth after a
password change, and is against the spirit of Amazon's terms even on your own
account. It is the most capable option and the least stable one. Expect to
re-authenticate once or twice a year.

## Option B - Home Assistant's official `alexa_devices` integration

First-party in Home Assistant, no scraping. Exposes `notify.<device>_announce`
entities. Narrower device support - check yours before committing, especially for
2017 hardware.

```bash
ANNOUNCE_MODE=notify_entity ANNOUNCE_NOTIFY_ENTITY=notify.office_echo_show_announce \
  python scripts/announce.py "Standup in five."
```

Prefer this when it supports the device: it survives Amazon login changes.

## Option C - Alexa Notifications / Proactive Events (official, but not speech)

Amazon's supported push channel for skills. It makes the device chime and show a
yellow ring/notification the user then asks to hear - it does **not** speak
immediately, and Proactive Events requires a published skill with defined event
schemas. Reach for it only if unprompted speech turns out not to matter and you
want something Amazon actually blesses.

## Option D - Reminders API (official, from inside a skill turn)

During a voice turn, the skill can create a reminder that Alexa will read out at
a set time, with the user's permission. Good for "remind me at four" - it is time
based, not event based, so it does not cover "tell me when the build finishes".

## Choosing

- Want the Echo to speak the moment something happens -> **A**, or **B** if the
  device is supported.
- Want zero unofficial dependencies -> **C** or **D**, and accept that the user
  must ask to hear it.
- Deferred answers from the bridge need real speech, so the default is **A**.

If none of these are acceptable, say so rather than implying otherwise: the
honest answer is that Amazon does not offer this to third parties.

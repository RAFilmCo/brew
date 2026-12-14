# Troubleshooting

Work top to bottom - the symptoms are ordered by how often they actually happen.

## The skill does not show up on the device

- **Different accounts.** The single most common cause. The developer account
  email must match the Amazon account the Echo is signed into. Check both.
- Testing is still *Off* - Test tab, switch to **Development**.
- The interaction model was edited but not rebuilt. Build Model again.
- Look in the Alexa app under Skills & Games > Your Skills > **Dev**.

## "There was a problem with the requested skill's response"

The generic Alexa failure. In order of likelihood:

1. **The endpoint took longer than ~8 seconds.** Check the server log for a slow
   turn. Lower `ANSWER_BUDGET_SECONDS`, or move the slow work into
   `research_deeply`. The bridge is built to avoid this - if it happens, something
   is blocking inside a tool.
2. **Signature verification rejected the request.** The log line says which check
   failed. Clock drift on the host trips the 150-second replay window; run NTP.
3. **The skill ID does not match.** `ALEXA_SKILL_ID` must be the current skill's
   ID; it changes if you recreated the skill.
4. **TLS.** Amazon needs a trusted chain. Self-signed certificates only work with
   the console's matching certificate option.
5. **Malformed response.** Run `python scripts/selftest.py` - it checks the
   response shapes Alexa requires.

## It answers, but always says "Still working on that one"

The turn is exceeding its budget every time. Check, in order: `CLAUDE_EFFORT` is
`low` (not `high`); the host is not CPU-starved; network latency to the API;
`MAX_HISTORY_MESSAGES` has not been raised into the hundreds. The deferred answer
should still arrive by announcement - if it does not, the outbound path is broken
too, and that is a separate fix.

## Deferred answers never arrive on the Echo

Outbound path only. `python scripts/announce.py "test"` and read the error.

- `could not reach Home Assistant` - URL or firewall between bridge and HA.
- `HTTP 401` - the long-lived token was revoked or mistyped.
- `HTTP 400` with an unknown service - `HA_NOTIFY_SERVICE` is wrong. In HA,
  Developer Tools > Actions, search for `notify.` to see the real name.
- It returns success but nothing is spoken - wrong entity in `ANNOUNCE_TARGETS`,
  the Echo is muted, or `alexa_media_player` has been logged out. Re-authenticate
  the integration.

## It mishears specific words

Alexa's speech recognition, not Claude. `NOTES_DIR/transcript.jsonl` records what
was actually heard - check there before assuming the model got it wrong. Names
and brand words are the usual victims; teach the system prompt the phonetic
variants it should map back ("if you hear X, they mean Y").

## Answers are too long, too formal, or read markdown aloud

`assets/system-prompt.md`. Re-read on every turn, so no restart is needed. The
built-in rules already forbid markdown and URLs; if bullets are being spoken,
something in that file is asking for structure.

## It forgets what was just said

Expected past `CARRYOVER_SECONDS` (default 30 min) and after any restart -
history is in memory only. Raise it if you want longer continuity. For facts that
must survive, the answer is `remember`, not a bigger window.

## Costs more than expected

Each voice turn is a full request with history. Check `transcript.jsonl` for
volume, keep `assets/system-prompt.md` short (it is billed every turn), keep
`CLAUDE_EFFORT=low` for the voice lane, and remember `research_deeply` runs at
high effort with web search - that is where spend concentrates.

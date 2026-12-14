#!/usr/bin/env python3
"""Alexa custom-skill endpoint backed by Claude.

Voice in -> Claude -> voice out, on any Echo signed into your Amazon account,
including an Echo Show 1st gen (which runs classic Alexa and is excluded from
Alexa+, so a custom skill is the only durable way to put your own assistant on
it).

The one hard constraint that shapes this file: **Alexa gives a skill endpoint
about 8 seconds to answer.** So a turn runs on a budget. Claude gets
ANSWER_BUDGET_SECONDS to finish; if it does, Alexa speaks the answer. If it
doesn't, Alexa says it will follow up, the same job keeps running in the
background, and the finished answer is announced on the Echo through
announce.py. Nothing is dropped and nothing hangs.

Run:
    uvicorn bridge_server:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import anthropic
from fastapi import FastAPI, Request, Response

import alexa_verify
from announce import AnnounceError, announce

log = logging.getLogger("alexa-bridge")
logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))

# --------------------------------------------------------------------------- config

SKILL_ID = os.environ.get("ALEXA_SKILL_ID")
SKIP_VERIFY = os.environ.get("ALEXA_SKIP_VERIFY") == "1"
MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5")
EFFORT = os.environ.get("CLAUDE_EFFORT", "low")  # voice turns want speed, not depth
DEEP_EFFORT = os.environ.get("CLAUDE_DEEP_EFFORT", "high")  # background jobs want depth
ANSWER_BUDGET_SECONDS = float(os.environ.get("ANSWER_BUDGET_SECONDS", "6.0"))
CARRYOVER_SECONDS = float(os.environ.get("CARRYOVER_SECONDS", "1800"))
MAX_HISTORY_MESSAGES = int(os.environ.get("MAX_HISTORY_MESSAGES", "16"))
MAX_SPEECH_CHARS = int(os.environ.get("MAX_SPEECH_CHARS", "1200"))
NOTES_DIR = Path(os.environ.get("NOTES_DIR", "~/.alexa-bridge")).expanduser()
NOTES_FILE = NOTES_DIR / "notes.md"
TRANSCRIPT_FILE = NOTES_DIR / "transcript.jsonl"
PROMPT_FILE = Path(
    os.environ.get("SYSTEM_PROMPT_FILE", Path(__file__).parent.parent / "assets" / "system-prompt.md")
).expanduser()

client = anthropic.Anthropic()

# --------------------------------------------------------------------------- tools


TOOLS: list[dict[str, Any]] = [
    {
        "name": "remember",
        "description": (
            "Save a durable note for the principal: a decision, a commitment, a lead, a lyric or "
            "sound idea, a follow-up. Use it whenever they say remember / note / log / add to my "
            "list, and whenever a turn produces something they will want back later."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "note": {"type": "string", "description": "The note, written so it stands alone weeks later."},
                "tag": {
                    "type": "string",
                    "description": "Short bucket, e.g. prive-detail, music, admin, idea.",
                },
            },
            "required": ["note"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "recall",
        "description": "Read back saved notes. Optionally filter by a keyword or tag.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword or tag to filter on. Omit for the most recent."},
                "limit": {"type": "integer", "description": "How many notes to return (default 10)."},
            },
            "required": [],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "research_deeply",
        "description": (
            "Hand a question off to a slower, web-connected background run. Returns immediately; the "
            "finished answer is announced on the Echo when ready. Use this for anything that needs "
            "current facts, comparison, or real thinking - never make the speaker wait on it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "Self-contained question, with any context from this conversation folded in."}
            },
            "required": ["question"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


def _tool_remember(note: str, tag: str = "general") -> str:
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
    with NOTES_FILE.open("a", encoding="utf-8") as handle:
        handle.write(f"- [{stamp}] ({tag}) {note.strip()}\n")
    return "saved"


def _tool_recall(query: str = "", limit: int = 10) -> str:
    if not NOTES_FILE.exists():
        return "No notes saved yet."
    lines = [line.strip() for line in NOTES_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    if query:
        needle = query.lower()
        lines = [line for line in lines if needle in line.lower()]
    if not lines:
        return f"No notes matching {query!r}."
    return "\n".join(lines[-max(1, limit) :])


def _tool_research_deeply(question: str, *, user_id: str) -> str:
    threading.Thread(target=_deep_research_job, args=(question, user_id), daemon=True).start()
    return "queued - the answer will be announced on the Echo when it is ready"


def _deep_research_job(question: str, user_id: str) -> None:
    try:
        response = client.with_options(timeout=600.0).messages.create(
            model=MODEL,
            max_tokens=8000,
            output_config={"effort": DEEP_EFFORT},
            system=(
                f"{system_prompt()}\n\nYou are answering in the background. The reply will be READ ALOUD "
                "on a kitchen-counter speaker, so give the finding in at most six spoken sentences, "
                "concrete details first, no preamble and no markdown."
            ),
            tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 8}],
            messages=[{"role": "user", "content": question}],
        )
        answer = _text_of(response) or "I could not find a solid answer to that one."
        _tool_remember(f"Research: {question}\n  -> {answer}", tag="research")
        announce(f"Following up on {question}. {answer}")
    except AnnounceError as exc:
        log.error("deep research finished but could not announce: %s", exc)
    except Exception:  # noqa: BLE001 - a background thread must never take the server down
        log.exception("deep research job failed")


def run_tool(name: str, args: dict, *, user_id: str) -> str:
    try:
        if name == "remember":
            return _tool_remember(args["note"], args.get("tag", "general"))
        if name == "recall":
            return _tool_recall(args.get("query", ""), int(args.get("limit", 10)))
        if name == "research_deeply":
            return _tool_research_deeply(args["question"], user_id=user_id)
    except Exception as exc:  # noqa: BLE001 - report the failure to Claude, don't crash the turn
        log.exception("tool %s failed", name)
        return f"tool error: {exc}"
    return f"unknown tool: {name}"


# --------------------------------------------------------------------------- claude


def system_prompt() -> str:
    base = (
        "You are the principal's private executive assistant, reached by voice through an Echo "
        "Show in their office. Answers are SPOKEN, so: no markdown, no lists read as bullets, no "
        "URLs, no spelling things out. Two or three sentences unless asked for more. Lead with the "
        "answer, then the one detail that matters. If you need current facts or real analysis, call "
        "research_deeply instead of guessing or stalling. If they hand you something worth keeping, "
        "call remember without being asked."
    )
    try:
        extra = PROMPT_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return base
    return f"{base}\n\n{extra}" if extra else base


def _text_of(response: Any) -> str:
    return " ".join(block.text.strip() for block in response.content if block.type == "text").strip()


def run_turn(history: list[dict], user_text: str, *, user_id: str) -> str:
    """Run one conversational turn, resolving tool calls. Returns spoken text."""
    messages = history + [{"role": "user", "content": user_text}]
    for _ in range(4):  # bounded: a voice turn must not loop forever
        response = client.with_options(timeout=120.0).messages.create(
            model=MODEL,
            max_tokens=1500,
            output_config={"effort": EFFORT},
            system=[{"type": "text", "text": system_prompt(), "cache_control": {"type": "ephemeral"}}],
            tools=TOOLS,
            messages=messages,
        )
        if response.stop_reason == "refusal":
            return "I can't help with that one."
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            history[:] = messages[-MAX_HISTORY_MESSAGES:]
            return _text_of(response) or "Done."
        results = [
            {
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": run_tool(block.name, block.input, user_id=user_id),
            }
            for block in response.content
            if block.type == "tool_use"
        ]
        messages.append({"role": "user", "content": results})
    history[:] = messages[-MAX_HISTORY_MESSAGES:]
    return "That took more steps than I can do out loud. I'll keep working on it."


# --------------------------------------------------------------------------- session state

_sessions: dict[str, dict[str, Any]] = {}
_sessions_lock = threading.Lock()


def history_for(user_id: str) -> list[dict]:
    """Per-user rolling history that survives short gaps between Alexa sessions."""
    now = time.time()
    with _sessions_lock:
        entry = _sessions.get(user_id)
        if entry is None or now - entry["seen"] > CARRYOVER_SECONDS:
            entry = {"messages": [], "seen": now}
            _sessions[user_id] = entry
        entry["seen"] = now
        return entry["messages"]


# --------------------------------------------------------------------------- alexa protocol


def speak(text: str, *, end: bool = False, title: str = "Assistant", display: bool = False) -> dict:
    text = " ".join(text.split())[:MAX_SPEECH_CHARS]
    response: dict[str, Any] = {
        "outputSpeech": {"type": "PlainText", "text": text},
        "card": {"type": "Simple", "title": title, "content": text},
        "shouldEndSession": end,
    }
    if not end:
        response["reprompt"] = {"outputSpeech": {"type": "PlainText", "text": "Anything else?"}}
    if display:
        response["directives"] = [
            {
                "type": "Display.RenderTemplate",
                "template": {
                    "type": "BodyTemplate1",
                    "backButton": "HIDDEN",
                    "title": title,
                    "textContent": {"primaryText": {"type": "RichText", "text": text}},
                },
            }
        ]
    return {"version": "1.0", "response": response}


def has_display(envelope: dict) -> bool:
    interfaces = (
        ((envelope.get("context") or {}).get("System") or {}).get("device") or {}
    ).get("supportedInterfaces") or {}
    return "Display" in interfaces


def send_progressive(envelope: dict, text: str) -> None:
    """Say a holding line while Claude thinks. Best effort; never raises."""
    system = (envelope.get("context") or {}).get("System") or {}
    endpoint, token = system.get("apiEndpoint"), system.get("apiAccessToken")
    request_id = (envelope.get("request") or {}).get("requestId")
    if not (endpoint and token and request_id):
        return
    payload = json.dumps(
        {
            "header": {"requestId": request_id},
            "directive": {"type": "VoicePlayer.Speak", "speech": text},
        }
    ).encode()
    request = urllib.request.Request(
        f"{endpoint}/v1/directives",
        data=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(request, timeout=3).close()  # noqa: S310 - endpoint comes from the signed Alexa request
    except (urllib.error.URLError, TimeoutError) as exc:
        log.debug("progressive response skipped: %s", exc)


def log_transcript(user_id: str, heard: str, said: str) -> None:
    if os.environ.get("LOG_TRANSCRIPT", "1") != "1":
        return
    try:
        NOTES_DIR.mkdir(parents=True, exist_ok=True)
        with TRANSCRIPT_FILE.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "at": datetime.now(timezone.utc).isoformat(),
                        "user": user_id[-8:],
                        "heard": heard,
                        "said": said,
                    }
                )
                + "\n"
            )
    except OSError as exc:
        log.debug("transcript not written: %s", exc)


def answer_within_budget(envelope: dict, user_text: str, user_id: str) -> str:
    """Answer inside Alexa's timeout, or defer to an announcement and keep working."""
    history = history_for(user_id)
    state: dict[str, Any] = {"answer": None, "delivered": False}
    done = threading.Event()
    lock = threading.Lock()

    def worker() -> None:
        try:
            answer = run_turn(history, user_text, user_id=user_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("turn failed")
            answer = f"Something went wrong on my side: {exc}"
        with lock:
            state["answer"] = answer
            already_spoken = state["delivered"]
        done.set()
        if already_spoken:
            # Alexa's turn is over - deliver through the Echo instead.
            try:
                announce(answer)
            except AnnounceError as exc:
                log.error("late answer could not be announced: %s", exc)

    threading.Thread(target=worker, daemon=True).start()
    send_progressive(envelope, "Working on it.")
    if done.wait(ANSWER_BUDGET_SECONDS):
        return str(state["answer"])
    with lock:
        if state["answer"] is not None:  # landed in the race window
            return str(state["answer"])
        state["delivered"] = True
    return "Still working on that one. I'll announce it here as soon as I have it."


# --------------------------------------------------------------------------- http


app = FastAPI(title="Alexa <-> Claude bridge")


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "model": MODEL, "verify": not SKIP_VERIFY}


@app.post("/alexa")
async def alexa(request: Request) -> Response:
    raw = await request.body()
    try:
        envelope = json.loads(raw)
    except json.JSONDecodeError:
        return Response(status_code=400, content="bad json")

    if SKIP_VERIFY:
        log.warning("ALEXA_SKIP_VERIFY=1 - request signature NOT checked (local testing only)")
    else:
        try:
            alexa_verify.verify_request(
                request.headers, raw, envelope, application_id=SKILL_ID
            )
        except alexa_verify.AlexaVerificationError as exc:
            log.warning("rejected unverified request: %s", exc)
            return Response(status_code=400, content="verification failed")

    return Response(
        content=json.dumps(handle_envelope(envelope)),
        media_type="application/json",
    )


def handle_envelope(envelope: dict) -> dict:
    request_body = envelope.get("request") or {}
    kind = request_body.get("type")
    user_id = (
        ((envelope.get("session") or {}).get("user") or {}).get("userId")
        or (((envelope.get("context") or {}).get("System") or {}).get("user") or {}).get("userId")
        or "anonymous"
    )
    display = has_display(envelope)

    if kind == "LaunchRequest":
        return speak("I'm here. What do you need?", display=display)

    if kind == "SessionEndedRequest":
        return {"version": "1.0", "response": {}}

    if kind != "IntentRequest":
        return speak("I didn't catch that.", display=display)

    intent = request_body.get("intent") or {}
    name = intent.get("name", "")

    if name in ("AMAZON.StopIntent", "AMAZON.CancelIntent"):
        return speak("Talk soon.", end=True, display=display)
    if name == "AMAZON.HelpIntent":
        return speak(
            "Ask me anything the way you'd ask a person. Say 'remember' to save something, "
            "or 'brief me' for where things stand.",
            display=display,
        )

    if name == "BriefingIntent":
        user_text = (
            "Give me my brief: what I asked you to hold onto recently, anything I said I'd follow "
            "up on, and what looks most worth my attention right now."
        )
    else:
        slots = intent.get("slots") or {}
        user_text = (slots.get("query") or {}).get("value") or ""

    if not user_text.strip():
        return speak("Say that again with a bit more detail?", display=display)

    answer = answer_within_budget(envelope, user_text, user_id)
    log_transcript(user_id, user_text, answer)
    return speak(answer, display=display)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))

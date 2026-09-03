#!/usr/bin/env python3
"""Offline test of the Alexa protocol layer - no Amazon, no API calls, no cost.

Stubs the Claude turn and pushes synthetic Alexa envelopes through the same
handler the live endpoint uses, checking the response shapes Alexa requires.

    python selftest.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.setdefault("ALEXA_SKIP_VERIFY", "1")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-selftest-placeholder")
os.environ.setdefault("NOTES_DIR", "/tmp/alexa-bridge-selftest")

import bridge_server  # noqa: E402

FAILURES: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'ok  ' if condition else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))
    if not condition:
        FAILURES.append(label)


def envelope(kind: str, *, intent: str | None = None, query: str | None = None, display: bool = True) -> dict:
    body: dict = {"type": kind, "requestId": "amzn1.echo-api.request.test", "timestamp": "2026-01-01T00:00:00Z"}
    if intent:
        slots = {"query": {"name": "query", "value": query}} if query is not None else {}
        body["intent"] = {"name": intent, "slots": slots}
    return {
        "version": "1.0",
        "session": {"user": {"userId": "amzn1.ask.account.SELFTEST"}},
        "context": {
            "System": {
                "user": {"userId": "amzn1.ask.account.SELFTEST"},
                "device": {"supportedInterfaces": {"Display": {}} if display else {}},
            }
        },
        "request": body,
    }


def check_verifier() -> None:
    """The security-critical half: which cert URLs and bodies are accepted."""
    import alexa_verify as av

    good = "https://s3.amazonaws.com/echo.api/echo-api-cert-12.pem"
    try:
        av._check_cert_url(good)
        check("cert url: accepts amazon's", True)
    except av.AlexaVerificationError as exc:
        check("cert url: accepts amazon's", False, str(exc))

    for bad, why in [
        ("http://s3.amazonaws.com/echo.api/cert.pem", "plain http"),
        ("https://evil.example.com/echo.api/cert.pem", "wrong host"),
        ("https://s3.amazonaws.com/evil/cert.pem", "wrong path"),
        ("https://s3.amazonaws.com/echo.api/../evil/cert.pem", "path traversal"),
        ("https://s3.amazonaws.com:8443/echo.api/cert.pem", "wrong port"),
    ]:
        try:
            av._check_cert_url(bad)
            check(f"cert url: rejects {why}", False, bad)
        except av.AlexaVerificationError:
            check(f"cert url: rejects {why}", True)

    fresh = {"request": {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}}
    try:
        av.check_timestamp(fresh)
        check("timestamp: accepts fresh", True)
    except av.AlexaVerificationError as exc:
        check("timestamp: accepts fresh", False, str(exc))

    try:
        av.check_timestamp({"request": {"timestamp": "2020-01-01T00:00:00Z"}})
        check("timestamp: rejects replay", False)
    except av.AlexaVerificationError:
        check("timestamp: rejects replay", True)

    envelope_ok = {"session": {"application": {"applicationId": "amzn1.ask.skill.mine"}}}
    try:
        av.check_application_id(envelope_ok, "amzn1.ask.skill.mine")
        av.check_application_id(envelope_ok, None)
        check("skill id: accepts own skill", True)
    except av.AlexaVerificationError as exc:
        check("skill id: accepts own skill", False, str(exc))

    try:
        av.check_application_id(envelope_ok, "amzn1.ask.skill.someone-else")
        check("skill id: rejects other skills", False)
    except av.AlexaVerificationError:
        check("skill id: rejects other skills", True)


def main() -> int:
    bridge_server.send_progressive = lambda *a, **k: None  # no network in tests

    def fake_turn(history, user_text, *, user_id):
        history.append({"role": "user", "content": user_text})
        return f"heard: {user_text}"

    bridge_server.run_turn = fake_turn

    launch = bridge_server.handle_envelope(envelope("LaunchRequest"))
    check("launch speaks", launch["response"]["outputSpeech"]["text"] != "")
    check("launch keeps session open", launch["response"]["shouldEndSession"] is False)

    ask = bridge_server.handle_envelope(
        envelope("IntentRequest", intent="AskAssistantIntent", query="what is on my plate today")
    )
    spoken = ask["response"]["outputSpeech"]["text"]
    check("intent answers", spoken == "heard: what is on my plate today", spoken)
    check("echo show gets a display card", ask["response"]["directives"][0]["type"] == "Display.RenderTemplate")

    plain = bridge_server.handle_envelope(
        envelope("IntentRequest", intent="AskAssistantIntent", query="hello", display=False)
    )
    check("non-display device gets no directive", "directives" not in plain["response"])

    empty = bridge_server.handle_envelope(envelope("IntentRequest", intent="AskAssistantIntent", query=""))
    check("empty slot reprompts", "again" in empty["response"]["outputSpeech"]["text"].lower())

    stop = bridge_server.handle_envelope(envelope("IntentRequest", intent="AMAZON.StopIntent"))
    check("stop ends session", stop["response"]["shouldEndSession"] is True)

    brief = bridge_server.handle_envelope(envelope("IntentRequest", intent="BriefingIntent"))
    check("briefing builds its own prompt", "brief" in brief["response"]["outputSpeech"]["text"].lower())

    history = bridge_server.history_for("amzn1.ask.account.SELFTEST")
    check("history carries across turns", len(history) >= 2, f"{len(history)} messages")

    # A turn that overruns the budget must defer rather than hang.
    bridge_server.ANSWER_BUDGET_SECONDS = 0.3
    announced: list[str] = []
    bridge_server.announce = lambda text, **kw: announced.append(text)

    def slow_turn(history, user_text, *, user_id):
        time.sleep(1.0)
        return "the slow answer"

    bridge_server.run_turn = slow_turn
    slow = bridge_server.handle_envelope(
        envelope("IntentRequest", intent="AskAssistantIntent", query="something hard")
    )
    check("slow turn defers in time", "still working" in slow["response"]["outputSpeech"]["text"].lower())
    time.sleep(1.2)
    check("deferred answer is announced", announced == ["the slow answer"], str(announced))

    check_verifier()

    print("\n" + (f"{len(FAILURES)} failed: {FAILURES}" if FAILURES else "all checks passed"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())

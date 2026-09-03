#!/usr/bin/env python3
"""Preflight the bridge: config, dependencies, Home Assistant, Claude, endpoint.

    python verify_setup.py              # local checks only
    python verify_setup.py --online     # also call Home Assistant and Claude
    python verify_setup.py --online --public-url https://voice.example.com

Exit status is non-zero if anything required is broken, so it can gate a deploy.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

OK, WARN, FAIL = "ok  ", "warn", "FAIL"
_failed = False


def report(status: str, label: str, detail: str = "") -> None:
    global _failed
    if status == FAIL:
        _failed = True
    print(f"[{status}] {label}" + (f" - {detail}" if detail else ""))


def check_imports() -> None:
    for module, why in [
        ("anthropic", "Claude SDK"),
        ("fastapi", "HTTP server"),
        ("uvicorn", "ASGI runner"),
        ("cryptography", "Alexa signature verification"),
        ("certifi", "certificate roots for chain validation"),
    ]:
        try:
            __import__(module)
            report(OK, f"import {module}")
        except ImportError:
            report(FAIL, f"import {module}", f"{why} - pip install -r requirements.txt")


def check_config() -> None:
    if os.environ.get("ALEXA_SKIP_VERIFY") == "1":
        report(WARN, "ALEXA_SKIP_VERIFY=1", "signature checks OFF - local testing only")
    if os.environ.get("ALEXA_SKILL_ID", "").startswith("amzn1.ask.skill."):
        report(OK, "ALEXA_SKILL_ID")
    else:
        report(FAIL, "ALEXA_SKILL_ID", "set it from the developer console, or any skill can call you")
    for key, required in [
        ("ANTHROPIC_API_KEY", False),
        ("HA_BASE_URL", True),
        ("HA_TOKEN", True),
        ("ANNOUNCE_TARGETS", True),
    ]:
        if os.environ.get(key):
            report(OK, key)
        elif required:
            report(FAIL, key, "needed to speak back to the Echo")
        else:
            report(WARN, key, "unset - the SDK will fall back to an `ant auth login` profile")


def check_home_assistant() -> None:
    base, token = os.environ.get("HA_BASE_URL", "").rstrip("/"), os.environ.get("HA_TOKEN", "")
    if not (base and token):
        report(WARN, "home assistant", "skipped - HA_BASE_URL/HA_TOKEN unset")
        return
    request = urllib.request.Request(f"{base}/api/", headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            json.loads(response.read())
        report(OK, "home assistant reachable", base)
    except urllib.error.HTTPError as exc:
        report(FAIL, "home assistant", f"HTTP {exc.code} - check the long-lived token")
    except Exception as exc:  # noqa: BLE001
        report(FAIL, "home assistant", str(exc))


def check_claude() -> None:
    try:
        import anthropic

        model = os.environ.get("CLAUDE_MODEL", "claude-opus-5")
        anthropic.Anthropic().models.retrieve(model)
        report(OK, "claude credentials", f"{model} reachable")
    except Exception as exc:  # noqa: BLE001
        report(FAIL, "claude credentials", str(exc))


def check_endpoint(url: str) -> None:
    target = url.rstrip("/") + "/healthz"
    try:
        with urllib.request.urlopen(target, timeout=10) as response:  # noqa: S310
            body = json.loads(response.read())
        report(OK, "public endpoint", f"{target} -> {body}")
        if not target.startswith("https://"):
            report(FAIL, "public endpoint scheme", "Alexa requires https with a trusted certificate")
    except Exception as exc:  # noqa: BLE001
        report(FAIL, "public endpoint", f"{target}: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--online", action="store_true", help="also contact Home Assistant and Claude")
    parser.add_argument("--public-url", help="https base URL Alexa will call, e.g. https://voice.example.com")
    args = parser.parse_args()

    check_imports()
    check_config()
    if args.online:
        check_home_assistant()
        check_claude()
    if args.public_url:
        check_endpoint(args.public_url)

    print("\n" + ("something above needs fixing" if _failed else "all good"))
    return 1 if _failed else 0


if __name__ == "__main__":
    sys.exit(main())

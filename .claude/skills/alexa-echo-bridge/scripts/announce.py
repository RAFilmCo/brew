#!/usr/bin/env python3
"""Push spoken text OUT to an Echo device (the Claude -> Echo direction).

Amazon has no public API that lets an arbitrary program make an Echo speak.
The two paths that actually work:

  * Home Assistant + the ``alexa_media_player`` custom integration (default
    here). It logs in with your Amazon credentials and drives the same private
    endpoint the Alexa app uses, so it can announce on any Echo on the account,
    including an Echo Show 1st gen.
  * Home Assistant's official ``alexa_devices`` integration, which exposes
    ``notify.<device>_announce`` entities. Fewer moving parts, narrower device
    support. Set ANNOUNCE_MODE=notify_entity to use it.

Usage:
    python announce.py "The render finished."
    python announce.py --mode tts "Reading you the summary now."
    ANNOUNCE_TARGETS=media_player.office_show python announce.py "Standup in five."
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


class AnnounceError(RuntimeError):
    pass


def _ha_call(service_path: str, payload: dict) -> str:
    base = os.environ.get("HA_BASE_URL", "").rstrip("/")
    token = os.environ.get("HA_TOKEN", "")
    if not base or not token:
        raise AnnounceError("HA_BASE_URL and HA_TOKEN must be set (see .env.example)")
    request = urllib.request.Request(
        f"{base}/api/services/{service_path}",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - operator-configured host
            return response.read().decode()
    except urllib.error.HTTPError as exc:
        raise AnnounceError(f"Home Assistant returned {exc.code}: {exc.read().decode()[:300]}") from exc
    except urllib.error.URLError as exc:
        raise AnnounceError(f"could not reach Home Assistant at {base}: {exc.reason}") from exc


def announce(text: str, *, mode: str | None = None, targets: list[str] | None = None) -> str:
    """Speak ``text`` on the configured Echo device(s).

    mode: "announce" (chime + Alexa voice, cuts through), "tts" (plain speech),
    or "notify_entity" (official alexa_devices integration).
    """
    text = " ".join(text.split())
    if not text:
        raise AnnounceError("nothing to announce")
    mode = mode or os.environ.get("ANNOUNCE_MODE", "announce")
    targets = targets or [
        t.strip() for t in os.environ.get("ANNOUNCE_TARGETS", "").split(",") if t.strip()
    ]

    if mode == "notify_entity":
        service = os.environ.get("HA_NOTIFY_SERVICE", "send_message")
        entity = os.environ.get("ANNOUNCE_NOTIFY_ENTITY")
        if not entity:
            raise AnnounceError("ANNOUNCE_NOTIFY_ENTITY must be set for mode=notify_entity")
        return _ha_call(f"notify/{service}", {"entity_id": entity, "message": text})

    if not targets:
        raise AnnounceError("ANNOUNCE_TARGETS is empty - name the Echo's media_player entity")
    service = os.environ.get("HA_NOTIFY_SERVICE", "alexa_media")
    return _ha_call(
        f"notify/{service}",
        {"message": text, "target": targets, "data": {"type": mode}},
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Speak text on an Echo device via Home Assistant.")
    parser.add_argument("text", nargs="+", help="what to say")
    parser.add_argument(
        "--mode",
        choices=["announce", "tts", "notify_entity"],
        help="announce (default, chimes first), tts, or notify_entity",
    )
    parser.add_argument("--target", action="append", help="media_player entity id (repeatable)")
    args = parser.parse_args()
    try:
        announce(" ".join(args.text), mode=args.mode, targets=args.target)
    except AnnounceError as exc:
        print(f"announce failed: {exc}", file=sys.stderr)
        return 1
    print("spoken")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Verify that an inbound HTTP request really came from Amazon Alexa.

Amazon signs every skill request. A public HTTPS endpoint that skips this check
is an open relay: anyone who finds the URL can drive the assistant, burn API
credit, and read back whatever the tools expose. Amazon also requires the check
for certification.

The checks implemented here, in order:

1. ``Signature-Cert-Chain-Url`` points at ``https://s3.amazonaws.com/echo.api/...``
2. The PEM chain at that URL builds a valid path to a system root, is currently
   valid, and carries the SAN ``echo-api.amazon.com``
3. The base64 ``Signature`` header verifies against the *raw* request body with
   the leaf certificate's public key (RSA PKCS#1 v1.5, SHA-1 - Amazon's choice)
4. ``request.timestamp`` in the body is within ``tolerance`` seconds of now
   (replay protection)
5. ``session.application.applicationId`` matches the configured skill ID

Reference: https://developer.amazon.com/en-US/docs/alexa/custom-skills/host-a-custom-skill-as-a-web-service.html
"""

from __future__ import annotations

import base64
import datetime as dt
import ssl
import urllib.parse
import urllib.request
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

SAN_HOSTNAME = "echo-api.amazon.com"
CERT_HOST = "s3.amazonaws.com"
CERT_PATH_PREFIX = "/echo.api/"
DEFAULT_TOLERANCE_SECONDS = 150

_CERT_CACHE: dict[str, list[x509.Certificate]] = {}


class AlexaVerificationError(Exception):
    """Raised when a request cannot be proven to have come from Alexa."""


def _check_cert_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise AlexaVerificationError(f"cert chain URL is not https: {url}")
    if parsed.hostname is None or parsed.hostname.lower() != CERT_HOST:
        raise AlexaVerificationError(f"cert chain URL host is not {CERT_HOST}: {url}")
    if parsed.port not in (None, 443):
        raise AlexaVerificationError(f"cert chain URL port is not 443: {url}")
    # normpath collapses "/echo.api/../evil/cert.pem" before the prefix test.
    path = urllib.parse.unquote(parsed.path)
    import posixpath

    if not posixpath.normpath(path).startswith(CERT_PATH_PREFIX):
        raise AlexaVerificationError(f"cert chain URL path is not under {CERT_PATH_PREFIX}: {url}")


def _fetch_chain(url: str) -> list[x509.Certificate]:
    if url in _CERT_CACHE:
        return _CERT_CACHE[url]
    _check_cert_url(url)
    context = ssl.create_default_context()
    with urllib.request.urlopen(url, timeout=10, context=context) as response:  # noqa: S310 - URL is validated above
        pem = response.read()
    chain = x509.load_pem_x509_certificates(pem)
    if not chain:
        raise AlexaVerificationError("empty certificate chain")
    _CERT_CACHE[url] = chain
    return chain


def _validate_chain(chain: list[x509.Certificate]) -> x509.Certificate:
    """Return the leaf certificate after validating the chain."""
    leaf, intermediates = chain[0], chain[1:]
    try:
        import certifi
        from cryptography.x509.verification import PolicyBuilder, Store

        with open(certifi.where(), "rb") as roots:
            store = Store(x509.load_pem_x509_certificates(roots.read()))
        verifier = (
            PolicyBuilder().store(store).build_server_verifier(x509.DNSName(SAN_HOSTNAME))
        )
        # Raises VerificationError on an untrusted, expired, or wrong-SAN chain.
        verifier.verify(leaf, intermediates)
        return leaf
    except ImportError:
        # Older cryptography / no certifi: fall back to validity window + SAN only.
        now = dt.datetime.now(dt.timezone.utc)
        not_before = getattr(leaf, "not_valid_before_utc", None) or leaf.not_valid_before.replace(
            tzinfo=dt.timezone.utc
        )
        not_after = getattr(leaf, "not_valid_after_utc", None) or leaf.not_valid_after.replace(
            tzinfo=dt.timezone.utc
        )
        if not not_before <= now <= not_after:
            raise AlexaVerificationError("signing certificate is not currently valid") from None
        san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if SAN_HOSTNAME not in san.get_values_for_type(x509.DNSName):
            raise AlexaVerificationError(f"certificate is missing SAN {SAN_HOSTNAME}") from None
        return leaf
    except Exception as exc:  # cryptography.x509.verification.VerificationError et al.
        raise AlexaVerificationError(f"certificate chain did not validate: {exc}") from exc


def _header(headers: Any, *names: str) -> str | None:
    """Case-insensitive header lookup across dicts and framework header objects."""
    for name in names:
        value = headers.get(name) if hasattr(headers, "get") else None
        if value:
            return value
    lowered = {str(k).lower(): v for k, v in dict(headers).items()}
    for name in names:
        value = lowered.get(name.lower())
        if value:
            return value
    return None


def check_timestamp(body: dict, tolerance: int = DEFAULT_TOLERANCE_SECONDS) -> None:
    stamp = (body.get("request") or {}).get("timestamp")
    if not stamp:
        raise AlexaVerificationError("request body has no request.timestamp")
    when = dt.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    drift = abs((dt.datetime.now(dt.timezone.utc) - when).total_seconds())
    if drift > tolerance:
        raise AlexaVerificationError(f"request timestamp is {drift:.0f}s off (replay?)")


def check_application_id(body: dict, expected: str | None) -> None:
    if not expected:
        return
    session = body.get("session") or {}
    context_system = ((body.get("context") or {}).get("System") or {})
    seen = (session.get("application") or {}).get("applicationId") or (
        (context_system.get("application") or {}).get("applicationId")
    )
    if seen != expected:
        raise AlexaVerificationError(f"unexpected skill applicationId: {seen!r}")


def verify_request(
    headers: Any,
    raw_body: bytes,
    parsed_body: dict,
    *,
    application_id: str | None = None,
    tolerance: int = DEFAULT_TOLERANCE_SECONDS,
) -> None:
    """Raise AlexaVerificationError unless this request is a genuine Alexa request."""
    cert_url = _header(headers, "SignatureCertChainUrl", "Signature-Cert-Chain-Url")
    signature_b64 = _header(headers, "Signature", "Signature-256")
    if not cert_url or not signature_b64:
        raise AlexaVerificationError("missing Alexa signature headers")

    leaf = _validate_chain(_fetch_chain(cert_url))
    try:
        leaf.public_key().verify(
            base64.b64decode(signature_b64),
            raw_body,
            padding.PKCS1v15(),
            hashes.SHA1(),  # noqa: S303 - SHA-1 is what the Alexa protocol specifies
        )
    except Exception as exc:
        raise AlexaVerificationError(f"signature did not verify: {exc}") from exc

    check_timestamp(parsed_body, tolerance)
    check_application_id(parsed_body, application_id)

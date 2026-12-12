"""Shared, conservative projection for diagnostics. Never fall back to raw text."""
import base64
import json
import re
from urllib.parse import urlsplit

MAX_BODY = 64 * 1024
REDACTED = "<redacted>"
PLATFORM = {"os", "platform", "platformtype", "platformos", "architecture",
            "platformchipset", "platformosversion", "osversion", "cpucores",
            "memorymb", "screenwidth", "screenheight"}
ENUM = {"mac", "macos", "osx", "windows", "linux", "x86", "x64", "amd64",
        "x86_64", "arm64", "intel", "apple", "pc"}


def scrub(value, key=""):
    """Keep only typed diagnostic fields. Unknown keys and their children are private."""
    if isinstance(value, dict):
        return {k.lower(): scrub(v, k.lower()) for k, v in value.items()
                if k.lower() in PLATFORM and type(v) in (str, int)}
    if key in PLATFORM:
        if type(value) is int and 0 <= value <= 1_000_000:
            return value
        if isinstance(value, str) and (value.lower() in ENUM or
                (key.endswith("version") and re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,5}){1,3}", value))):
            return value
    return REDACTED


def safe_url(url):
    """Retain the origin only. Paths, userinfo, queries and fragments may contain IDs."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if not host or parts.scheme not in ("http", "https"):
            return REDACTED
        if ":" in host:
            host = f"[{host}]"
        return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")
    except ValueError:
        return REDACTED


def body_of(raw):
    if not raw:
        return None
    if len(raw) > MAX_BODY:
        return REDACTED
    try:
        return scrub(json.loads(raw))
    except (ValueError, RecursionError):
        return REDACTED


def header(name, value):
    if name.lower() == "content-type":
        mime = value.partition(";")[0].strip().lower()
        if mime in ("application/json", "application/x-www-form-urlencoded", "text/plain",
                    "application/octet-stream", "multipart/form-data", "text/html"):
            return mime
    if name.lower() == "x-riot-clientplatform" and len(value) <= MAX_BODY:
        try:
            return {"decoded": body_of(base64.b64decode(value + "=" * (-len(value) % 4), validate=True))}
        except ValueError:
            pass
    return REDACTED


def safe_headers(headers):
    return {k.lower(): header(k, v) for k, v in headers.items()
            if k.lower() in ("content-type", "x-riot-clientplatform")}


def safe_method(method):
    return method if method in {"GET", "HEAD", "POST", "PUT", "DELETE", "OPTIONS", "PATCH"} else "OTHER"

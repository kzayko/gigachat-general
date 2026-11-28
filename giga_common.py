import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent
INPUT_DIR = PROJECT_ROOT / "input"
OUTPUT_DIR = PROJECT_ROOT / "output"

TOKEN_FILE = Path(__file__).with_name(".token")
TOKEN_SKEW_SECONDS = 30


def configure_console_utf8() -> None:
    """Configure Windows console and stdio for readable Cyrillic output."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
        except Exception:
            pass
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def get_env(name: str, fallback: str | None = None) -> str:
    value = os.getenv(name)
    if value:
        return value
    if fallback:
        alt = os.getenv(fallback)
        if alt:
            return alt
    raise ValueError(f"Missing required environment variable: {name}")


def get_host() -> str:
    # Some files use GPHost, some use GPHOST.
    return get_env("GPHost", "GPHOST").rstrip("/")


def get_chat_completions_version() -> int:
    # CHAT_COMPLETIONS_API_VERSION: 1 (default) or 2 for /v2/chat/completions
    raw = os.getenv("CHAT_COMPLETIONS_API_VERSION") or os.getenv("GP_CHAT_API_VERSION") or "1"
    normalized = raw.strip().lower()
    if normalized in {"2", "v2"}:
        return 2
    return 1


def _decode_jwt_exp(token: str) -> int | None:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        decoded = base64.urlsafe_b64decode(payload.encode("utf-8"))
        data = json.loads(decoded.decode("utf-8"))
        exp = data.get("exp")
        if isinstance(exp, int):
            return exp
    except Exception:
        return None
    return None


def _read_cached_token() -> tuple[str | None, int | None]:
    if not TOKEN_FILE.exists():
        return None, None

    try:
        payload: Any = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None, None

    if not isinstance(payload, dict):
        return None, None

    token = payload.get("tok")
    expires_at = payload.get("expires_at")
    if not isinstance(token, str) or not token:
        return None, None
    if not isinstance(expires_at, int):
        expires_at = _decode_jwt_exp(token)
    return token, expires_at


def _is_valid(token: str | None, expires_at: int | None) -> bool:
    if not token:
        return False
    if expires_at is None:
        # If we cannot determine expiration, do not trust token cache.
        return False
    now = int(time.time())
    return expires_at > now + TOKEN_SKEW_SECONDS


def _fetch_new_token() -> tuple[str, int | None]:
    host = get_host()
    user = get_env("GPUser")
    password = get_env("GPPass")

    response = requests.post(
        f"{host}/v1/token",
        auth=(user, password),
        verify=False,
        timeout=20,
    )
    response.raise_for_status()
    data = response.json()
    token = data.get("tok")
    if not token:
        raise RuntimeError("Token endpoint response does not contain 'tok'")
    expires_at = _decode_jwt_exp(token)
    return token, expires_at


def get_token() -> str:
    token, expires_at = _read_cached_token()
    if _is_valid(token, expires_at):
        return token  # type: ignore[return-value]

    token, expires_at = _fetch_new_token()
    payload = {"tok": token, "expires_at": expires_at, "updated_at": int(time.time())}
    TOKEN_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return token


def auth_headers() -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {get_token()}",
    }

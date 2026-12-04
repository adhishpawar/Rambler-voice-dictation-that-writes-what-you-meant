"""Turn Gemini / transport errors into something a person can act on.

Only fixed texts reach the user: raw error strings may carry details that do not belong in the page."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    code: str
    title: str
    hint: str
    retryable: bool

    def message(self, blocking: bool = False) -> dict:
        return {"type": "problem", "code": self.code, "title": self.title, "hint": self.hint, "blocking": blocking}


MISSING_KEY = Problem("missing_key", "No Gemini API key",
                      "Add GEMINI_API_KEY to the .env file and restart the server.", False)
INVALID_KEY = Problem("invalid_key", "Gemini rejected the API key",
                      "Check GEMINI_API_KEY in .env (keys are created in Google AI Studio), then restart the server.", False)
QUOTA = Problem("quota", "Gemini quota or credits exhausted",
                "Check usage and billing in Google AI Studio, or wait for the quota to reset.", False)
MODEL = Problem("model", "Gemini model not available",
                "Check CLEANUP_MODEL and LIVE_MODEL in .env, then restart the server.", False)
NETWORK = Problem("network", "Can't reach Gemini", "Check your internet connection and try again.", True)
TIMEOUT = Problem("timeout", "Gemini took too long to answer", "Try again; check your connection if it repeats.", True)
OTHER = Problem("other", "Gemini returned an error", "See the server log for details.", True)


def classify(error: BaseException) -> Problem:
    text = str(error).lower()
    code = getattr(error, "code", None)
    if "no api key" in text or "api key was provided" in text:
        return MISSING_KEY
    if isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        return TIMEOUT
    if code == 429 or any(w in text for w in ("quota", "resource_exhausted", "billing", "credits")):
        return QUOTA
    if code in (401, 403) or any(w in text for w in ("api key not valid", "api_key_invalid", "api key expired",
                                                     "permission_denied", "unauthenticated")):
        return INVALID_KEY
    if code == 404 or "not_found" in text:
        return MODEL
    if isinstance(error, OSError) or "connect" in type(error).__name__.lower():
        return NETWORK
    return OTHER

import re

_PUNCT_START = ",.;:!?"


def needs_space(prev: str, nxt: str) -> bool:
    """Whether a separating space belongs between accumulated text and the next segment."""
    if not prev or not nxt:
        return False
    if prev.endswith("\n") or nxt.startswith("\n") or nxt[0] in _PUNCT_START:
        return False
    return True


def join_segments(texts: list[str]) -> str:
    out = ""
    for t in texts:
        if not t:
            continue
        out += (" " if needs_space(out, t) else "") + t
    return out


def delete_last_word(text: str) -> str:
    body = text.rstrip("\n")
    tail = text[len(body):]
    body = body.rstrip(" ")
    idx = max(body.rfind(" "), body.rfind("\n"))
    if idx < 0:
        return "" + tail if body else text
    keep = body[: idx + 1] if body[idx] == "\n" else body[:idx]
    return keep + tail


def delete_last_sentence(text: str) -> str:
    body = text.rstrip()
    inner = body.rstrip(".!?")
    last = None
    for m in re.finditer(r"[.!?](?=\s)|\n", inner):
        last = m
    return inner[: last.end()] if last else ""


def delete_last_line(text: str) -> str:
    t = text.rstrip("\n")
    if "\n" in t:
        return t[: t.rfind("\n") + 1]
    return delete_last_sentence(t)

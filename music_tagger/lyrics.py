"""Lyrics text in the Genius.com layout.

    [Intro]
    Oh, oh

    [Verse 1: Artist]
    Line one
    Line two

    [Chorus]
    Hook line

Section headers sit on their own line in square brackets (with the performing
artist after a colon when credited), each section is separated by one blank line,
and there is no blank line between a header and its first lyric line.
"""

from __future__ import annotations

import re

# Control characters except newline; tabs and odd spaces become normal spaces below.
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SPACES = re.compile(r"[\t  -   　]")
_INVISIBLE = re.compile(r"[​-‍⁠﻿]")
_HEADER = re.compile(r"^\[\s*([^\[\]\n]+?)\s*\]$")


def is_section_header(line: str) -> bool:
    return bool(_HEADER.match(line))


def format_lyrics(text: str) -> str:
    """Normalize lyrics to the Genius layout. Formatting twice gives the same result."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _INVISIBLE.sub("", _SPACES.sub(" ", _CONTROL_CHARS.sub("", text)))
    out: list[str] = []
    for raw in text.split("\n"):
        line = " ".join(raw.split())
        if not line:
            # Keep at most one blank line, never at the start or right after a header.
            if out and out[-1] and not is_section_header(out[-1]):
                out.append("")
            continue
        header = _HEADER.match(line)
        if header:
            line = f"[{header.group(1)}]"
            if out and out[-1]:
                out.append("")  # every section starts after a blank line
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)

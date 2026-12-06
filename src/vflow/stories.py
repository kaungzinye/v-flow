from __future__ import annotations

import re


# A Story folder is named for the month it starts, or is the yearly home of
# one-off videos.
STORY_PATTERN = re.compile(r"^\d{4}-(0[1-9]|1[0-2])_[^\s/\\\x00][^/\\\x00]*$")
MISC_PATTERN = re.compile(r"^\d{4}_Misc$")
STORY_FORMAT = (
    "YYYY-MM_Name, the month the Story starts (such as 2026-06_Iceland), "
    "or YYYY_Misc for one-off videos"
)


def safe_story(value: str) -> str:
    """A Story folder name, refused unless it follows the Story naming format."""
    if (
        not isinstance(value, str)
        or value != value.strip()
        or not (STORY_PATTERN.match(value) or MISC_PATTERN.match(value))
    ):
        raise ValueError(f"Story '{value}' must be named {STORY_FORMAT}.")
    return value


def misc_story(year: int) -> str:
    """The yearly Story holding one-off videos."""
    return f"{year:04d}_Misc"

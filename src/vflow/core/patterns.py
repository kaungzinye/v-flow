import fnmatch
import re
from typing import Optional
from pathlib import Path


def _extract_number_from_filename(filename: str) -> Optional[int]:
    """
    Extract the first numeric sequence from a filename.
    Returns the number as an integer, or None if no number found.
    Handles zero-padding by extracting the numeric value.
    """
    match = re.search(r"(\d+)", filename)
    if match:
        return int(match.group(1))
    return None


def _parse_range_pattern(pattern: str) -> tuple[Optional[str], Optional[int], Optional[int]]:
    """
    Parse a clip range like "C3317-C3351" or "C3317-3351" into (prefix, start, end).

    A range needs a letter prefix, so hyphenated dates such as "2026-11-24" stay
    plain names. Returns (None, None, None) for anything that is not a range.
    """
    match = re.match(r"^([A-Z]+)(\d+)-([A-Z]*)(\d+)$", pattern.upper())
    if not match:
        return (None, None, None)
    prefix, start, second_prefix, end = match.groups()
    if second_prefix and second_prefix != prefix:
        return (None, None, None)
    start_num, end_num = int(start), int(end)
    if start_num > end_num:
        return (None, None, None)
    return (prefix, start_num, end_num)


GLOB_CHARACTERS = set("*?[")


def _matches_pattern(pattern: str, filename: str) -> bool:
    """
    Check if a filename matches a pattern, handling both regular patterns and ranges.
    Uses numeric comparison to handle zero-padding.
    """
    filename_lower = filename.lower()
    pattern_lower = pattern.lower()

    # Shell globs such as "*.MOV" or "2026-11-24*", matched without regard to case
    if GLOB_CHARACTERS & set(pattern):
        return fnmatch.fnmatchcase(filename_lower, pattern_lower)

    # First, check if pattern is a range
    prefix, start_num, end_num = _parse_range_pattern(pattern)
    if start_num is not None and end_num is not None:
        # It's a range - extract number from filename and check if in range
        file_num = _extract_number_from_filename(filename)
        if file_num is None:
            return False

        # If prefix specified, check that filename contains the prefix
        if prefix:
            if prefix.lower() not in filename_lower:
                return False

        # Check if number is in range
        return start_num <= file_num <= end_num

    # Exact name or plain substring match (case-insensitive)
    if pattern_lower in filename_lower:
        return True

    # Not a range - try numeric matching for single-number patterns (zero-padding handling)
    pattern_numbers = re.findall(r"\d+", pattern_lower)
    file_num = _extract_number_from_filename(filename)

    if len(pattern_numbers) == 1 and file_num is not None:
        pattern_num = int(pattern_numbers[0])
        if pattern_num == file_num:
            pattern_letters = re.sub(r"\d+", "", pattern_lower)
            if not pattern_letters or pattern_letters in filename_lower:
                return True

    return False


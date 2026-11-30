"""Errors shared by the modules that read files."""

from __future__ import annotations


class ReadError(ValueError):
    """The file could not be read as a table. The message is safe to show to the person who uploaded it."""

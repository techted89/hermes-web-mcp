"""Tests for memory consolidation: capacity enforcement & eviction."""

import os
import tempfile

import pytest

from hermes_web_mcp.memory.consolidation import enforce_memory_cap, memory_db_size_bytes


def test_enforce_memory_cap_under():
    """Cap not exceeded under limit."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    with open(path, "wb") as f:
        f.write(b"0" * 1000)
    report = enforce_memory_cap(path, max_size_mb=100)
    assert report["over_cap"] is False
    assert report["utilization"] < 1.0
    assert report["size_bytes"] == 1000
    os.remove(path)


def test_enforce_memory_cap_over():
    """Cap exceeded reports over_cap."""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    with open(path, "wb") as f:
        f.write(b"0" * 10_000_000)
    report = enforce_memory_cap(path, max_size_mb=1)
    assert report["over_cap"] is True
    os.remove(path)


def test_memory_db_size_bytes_missing():
    """Missing file reports 0."""
    assert memory_db_size_bytes("/tmp/nonexistent_hermes_test.db") == 0

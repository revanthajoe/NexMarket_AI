"""INFO events must reach the log in production (they were silently dropped before)."""
from __future__ import annotations

import logging

from app.core.config import settings
from app.core.logging import get_logger, setup_logging


def test_setup_logging_lets_info_events_through(monkeypatch, caplog):
    root = logging.getLogger()
    previous = root.level
    try:
        root.setLevel(logging.WARNING)  # what Python starts with
        monkeypatch.setattr(settings, "LOG_LEVEL", "INFO")
        setup_logging()
        assert root.level == logging.INFO
        with caplog.at_level(logging.INFO):
            get_logger("tests.logging").info("worker_started_probe")
        assert "worker_started_probe" in caplog.text
    finally:
        root.setLevel(previous)


def test_setup_logging_honours_a_stricter_level(monkeypatch):
    root = logging.getLogger()
    previous = root.level
    try:
        monkeypatch.setattr(settings, "LOG_LEVEL", "ERROR")
        setup_logging()
        assert root.level == logging.ERROR
    finally:
        root.setLevel(previous)

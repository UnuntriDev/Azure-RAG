"""structlog events have to pass through stdlib logging: Application Insights only sees that."""

import io
import json
import logging

import pytest
import structlog

from app.logging_config import configure_logging


@pytest.fixture()
def stdout(monkeypatch):
    """Runs configure_logging() as in a fresh process and puts the global state back after."""
    root, azure = logging.getLogger(), logging.getLogger("azure")
    levels = root.level, azure.level
    stream = io.StringIO()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr("sys.stdout", stream)
    configure_logging()
    yield stream
    root.setLevel(levels[0])
    azure.setLevel(levels[1])
    structlog.reset_defaults()


def test_event_is_a_log_record_and_one_json_line(stdout, caplog):
    logging.getLogger().addHandler(caplog.handler)
    with structlog.contextvars.bound_contextvars(correlation_id="abc"):
        try:
            raise RuntimeError("boom")
        except RuntimeError:
            structlog.get_logger().exception("request_failed", path="/50%")

    (record,) = caplog.records
    assert (record.levelname, record.name) == ("ERROR", __name__)

    (line,) = stdout.getvalue().splitlines()
    event = json.loads(line)
    assert record.getMessage() == line
    assert (event["event"], event["correlation_id"]) == ("request_failed", "abc")
    assert "RuntimeError: boom" in event["exception"]

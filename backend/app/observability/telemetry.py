"""Optional export of HTTP request telemetry to Application Insights. The app's structlog output
goes to stdout only, and the worker does not call this.

The timeline shown in the app does not depend on this: observability/tracer.py stores it in
Postgres.
"""

import logging

_log = logging.getLogger(__name__)


def setup_telemetry(connection_string: str) -> bool:
    """Configure the Azure Monitor OpenTelemetry distro.

    Returns True when telemetry is enabled, False when disabled (empty connection string).
    Swallows errors so a misconfigured connection string never takes the app down.
    """
    if not connection_string:
        return False
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(connection_string=connection_string)
        return True
    except Exception as exc:
        _log.warning("Azure Monitor setup failed, telemetry disabled: %s", exc)
        return False

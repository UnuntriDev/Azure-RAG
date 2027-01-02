"""Request tracing has to be in place before the server builds the middleware stack."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import main
from app.config import Settings

exporter = InMemorySpanExporter()


def _start_exporting(connection_string: str) -> bool:
    if not connection_string:
        return False
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return True


@pytest.mark.parametrize(
    ("connection_string", "expected"),
    [("InstrumentationKey=test", ["GET /api/health"]), ("", [])],
)
def test_requests_are_traced_only_with_app_insights(connection_string, expected):
    exporter.clear()
    settings = Settings(
        _env_file=None,
        applicationinsights_connection_string=connection_string,
        azure_search_endpoint="",
        redis_url="",
    )
    azure_client = MagicMock(return_value=AsyncMock())
    with (
        patch.object(main, "get_settings", lambda: settings),
        patch.object(main, "setup_telemetry", _start_exporting),
        patch.object(main, "make_blob_service_client", azure_client),
        patch.object(main, "make_search_client", azure_client),
        patch.object(main, "make_openai_client", azure_client),
        TestClient(main.create_app()) as client,
    ):
        assert client.get("/api/health").status_code == 200

    assert [span.name for span in exporter.get_finished_spans()] == expected


def test_request_matching_a_path_but_not_its_method_survives_tracing():
    """Every CORS preflight is such a request, and the tracing library once answered with a 500."""
    app = FastAPI()
    router = APIRouter()
    router.add_api_route("/thing", lambda: {}, methods=["GET"])
    app.include_router(router, prefix="/api")
    main._trace_requests(app)

    assert TestClient(app).options("/api/thing").status_code == 405

from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from open_webui.utils.telemetry import metrics as telemetry_metrics


def test_http_metrics_only_record_resolved_route_templates(monkeypatch):
    counter = Mock()
    histogram = Mock()
    meter = Mock()
    meter.create_counter.return_value = counter
    meter.create_histogram.return_value = histogram
    monkeypatch.setattr(telemetry_metrics, "_build_meter_provider", Mock())
    monkeypatch.setattr(telemetry_metrics.metrics, "set_meter_provider", Mock())
    monkeypatch.setattr(
        telemetry_metrics.metrics, "get_meter", Mock(return_value=meter)
    )
    app = FastAPI()

    @app.get("/items/{item_id}")
    def get_item(item_id: str):
        return {"id": item_id}

    telemetry_metrics.setup_metrics(app, Mock())
    client = TestClient(app)

    assert client.get("/items/user-controlled-path").status_code == 200
    assert client.get("/private/user-controlled-path").status_code == 404

    assert counter.add.call_count == 2
    attributes = [call.args[1] for call in counter.add.call_args_list]
    assert attributes[0]["http.route"] == "/items/{item_id}"
    assert attributes[1] == {"http.method": "GET", "http.status_code": 404}
    assert all("user-controlled-path" not in str(item) for item in attributes)
    assert [call.args[1] for call in histogram.record.call_args_list] == attributes

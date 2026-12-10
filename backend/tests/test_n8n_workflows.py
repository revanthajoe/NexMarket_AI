"""Static checks for the n8n workflow templates and the provisioning script.

These run in CI without n8n installed. The live behaviour (import, publish, webhook auth, a full pipeline
run) is covered by the end-to-end procedure in docs/n8n-workflow.md.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / "n8n" / "workflows"
PROVISION = REPO / "n8n" / "provision" / "provision.mjs"

CREDENTIAL_ID = "nexmarket-backend-key"
ERROR_WORKFLOW_ID = "nexmarket-error-handler"
KNOWN_PLACEHOLDERS = {"__BACKEND_URL__", "__NOTIFY_WEBHOOK_URL__", "__TIMEZONE__"}
EXPECTED = {
    "campaign_pipeline.json": "nexmarket-campaign-pipeline",
    "automatic_posting.json": "nexmarket-automatic-posting",
    "analytics_processing.json": "nexmarket-analytics-processing",
    "reporting.json": "nexmarket-reporting",
    "error_handler.json": ERROR_WORKFLOW_ID,
}
TRIGGERS = {
    "n8n-nodes-base.webhook",
    "n8n-nodes-base.scheduleTrigger",
    "n8n-nodes-base.errorTrigger",
}


def _load(name: str) -> dict:
    return json.loads((WORKFLOWS / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module", params=sorted(EXPECTED))
def workflow(request):
    return request.param, _load(request.param)


def test_exactly_the_expected_workflow_templates_exist():
    assert {p.name for p in WORKFLOWS.glob("*.json")} == set(EXPECTED)


def test_ids_are_stable_and_match_the_expected_set(workflow):
    name, wf = workflow
    assert wf["id"] == EXPECTED[name]
    assert wf.get("active") is True


def test_node_ids_and_names_are_unique(workflow):
    _, wf = workflow
    ids = [n["id"] for n in wf["nodes"]]
    names = [n["name"] for n in wf["nodes"]]
    assert len(ids) == len(set(ids))
    assert len(names) == len(set(names))


def test_every_node_declares_a_type_version(workflow):
    _, wf = workflow
    assert [n["name"] for n in wf["nodes"] if "typeVersion" not in n] == []


def test_connections_only_reference_existing_nodes(workflow):
    _, wf = workflow
    names = {n["name"] for n in wf["nodes"]}
    for source, outputs in wf["connections"].items():
        assert source in names, f"connection from unknown node {source!r}"
        for branch in outputs["main"]:
            for target in branch:
                assert target["node"] in names, f"{source!r} -> unknown node {target['node']!r}"


def test_every_workflow_has_a_trigger_and_nothing_is_unreachable(workflow):
    _, wf = workflow
    triggers = [n["name"] for n in wf["nodes"] if n["type"] in TRIGGERS]
    assert triggers, "workflow has no trigger"
    reachable, frontier = set(triggers), list(triggers)
    while frontier:
        for branch in wf["connections"].get(frontier.pop(), {}).get("main", []):
            for target in branch:
                if target["node"] not in reachable:
                    reachable.add(target["node"])
                    frontier.append(target["node"])
    assert {n["name"] for n in wf["nodes"]} - reachable == set()


def test_backend_calls_use_the_shared_credential_not_a_raw_key(workflow):
    _, wf = workflow
    for node in wf["nodes"]:
        if node["type"] != "n8n-nodes-base.httpRequest":
            continue
        url = node["parameters"]["url"]
        if "__BACKEND_URL__" in url:
            params = node["parameters"]
            assert params["authentication"] == "genericCredentialType"
            assert params["genericAuthType"] == "httpHeaderAuth"
            assert node["credentials"]["httpHeaderAuth"]["id"] == CREDENTIAL_ID
            assert "headerParameters" not in params and "sendHeaders" not in params, node["name"]


def test_webhook_triggers_require_the_header_credential(workflow):
    _, wf = workflow
    for node in wf["nodes"]:
        if node["type"] == "n8n-nodes-base.webhook":
            assert node["parameters"]["authentication"] == "headerAuth", node["name"]
            assert node["credentials"]["httpHeaderAuth"]["id"] == CREDENTIAL_ID


def test_no_environment_access_secrets_or_randomness_in_any_workflow(workflow):
    _, wf = workflow
    text = json.dumps(wf)
    assert "$env" not in text, "n8n 2.x blocks $env in expressions; values are rendered at import time"
    assert "Math.random" not in text
    assert "N8N_API_KEY" not in text and "test-n8n-key" not in text
    assert not re.search(r"https?://(?!__)[^\"']*(hooks\.slack|discord(app)?\.com/api/webhooks)", text)


def test_only_known_placeholders_are_used(workflow):
    _, wf = workflow
    found = set(re.findall(r"__[A-Z][A-Z0-9_]*__", json.dumps(wf)))
    assert found <= KNOWN_PLACEHOLDERS, found - KNOWN_PLACEHOLDERS


def test_every_workflow_except_the_handler_reports_failures_to_it(workflow):
    name, wf = workflow
    if EXPECTED[name] == ERROR_WORKFLOW_ID:
        assert "errorWorkflow" not in wf["settings"]
        assert any(n["type"] == "n8n-nodes-base.errorTrigger" for n in wf["nodes"])
    else:
        assert wf["settings"]["errorWorkflow"] == ERROR_WORKFLOW_ID


def test_campaign_pipeline_keeps_the_nodes_other_checks_rely_on_and_answers_immediately():
    wf = _load("campaign_pipeline.json")
    nodes = {node["name"]: node for node in wf["nodes"]}
    backend_calls = [node for node in nodes.values() if node["type"] == "n8n-nodes-base.httpRequest"]
    assert {node["name"] for node in backend_calls} == {"Trigger Creation", "Poll Creation Status"}
    assert "...$('Webhook Trigger').first().json.body" in nodes["Trigger Creation"]["parameters"]["jsonBody"]
    assert "run_id=" in nodes["Poll Creation Status"]["parameters"]["url"]
    assert nodes["Check Creation Complete"]["parameters"]["conditions"]["conditions"][0]["leftValue"] == "={{ $json.pipeline_state }}"
    webhook = next(n for n in wf["nodes"] if n["type"] == "n8n-nodes-base.webhook")
    # The backend's hand-off call times out after 5s; a webhook that answers only at the end of the
    # pipeline made it time out and ALSO start a local run.
    assert webhook["parameters"]["responseMode"] == "onReceived"
    assert not any(n["type"] == "n8n-nodes-base.respondToWebhook" for n in wf["nodes"])


def test_recurring_analytics_job_never_runs_the_optimize_step():
    """'optimize' moves a campaign to "generating" while it runs; a recurring job must not do that."""
    text = (WORKFLOWS / "analytics_processing.json").read_text(encoding="utf-8")
    steps = re.search(r"steps: (\[[^\]]*\])", text).group(1)
    assert "optimize" not in steps
    assert "reward_sync" in steps and "analytics" in steps


def test_scheduled_and_on_demand_entry_points_exist():
    paths = {}
    for name in ("automatic_posting.json", "analytics_processing.json", "reporting.json"):
        wf = _load(name)
        assert any(n["type"] == "n8n-nodes-base.scheduleTrigger" for n in wf["nodes"]), name
        paths[name] = next(n["parameters"]["path"] for n in wf["nodes"] if n["type"] == "n8n-nodes-base.webhook")
    assert paths == {
        "automatic_posting.json": "nexmarket-posting-run",
        "analytics_processing.json": "nexmarket-analytics-run",
        "reporting.json": "nexmarket-report-run",
    }


def _probe_path(url: str) -> str | None:
    """Turn a workflow URL (possibly an n8n expression) into a concrete backend path, ids as 'x'."""
    if "__BACKEND_URL__" not in url:
        return None
    text = url.strip()
    if text.startswith("={{") and text.endswith("}}"):
        text = text[3:-2].strip()
    text = re.sub(r"'\s*\+\s*[^']*?\s*\+\s*'", "x", text)   # 'a' + expr + 'b'  ->  axb
    text = re.sub(r"'\s*\+\s*\S.*$", "x", text)                # 'a' + expr        ->  ax
    text = text.strip("'")
    path = text.split("__BACKEND_URL__", 1)[1]
    return path.split("?")[0]


def test_backend_urls_target_endpoints_that_exist():
    """Every backend path a workflow calls must be a real route with that HTTP method."""
    from app.main import app

    # The OpenAPI document lists every real route regardless of how the FastAPI version nests included routers.
    routes = [(m.upper(), path) for path, ops in app.openapi()["paths"].items() for m in ops]

    def matches(path: str, route: str) -> bool:
        pattern = "^" + re.sub(r"\\{[^}]+\\}", "[^/]+", re.escape(route)) + "/?$"
        return re.match(pattern, path) is not None

    checked = 0
    for name in EXPECTED:
        for node in _load(name)["nodes"]:
            if node["type"] != "n8n-nodes-base.httpRequest":
                continue
            path = _probe_path(node["parameters"]["url"])
            if path is None:
                continue
            method = node["parameters"]["method"]
            assert any(m == method and matches(path, r) for m, r in routes), (
                f"{name}: {method} {path} is not a backend route"
            )
            checked += 1
    assert checked >= 8


# ── Provisioning script ──────────────────────────────────────────────────────

node = shutil.which("node")


@pytest.mark.skipif(node is None, reason="node is not installed")
def test_provisioning_renders_every_template_and_builds_the_credential(tmp_path):
    out = tmp_path / "rendered"
    env = {
        **os.environ,  # node needs SYSTEMROOT etc. on Windows
        "N8N_API_KEY": "k" * 40,
        "NEXMARKET_BACKEND_URL": "http://backend:8000/",
        "NEXMARKET_NOTIFY_WEBHOOK_URL": 'https://hooks.example/a"b',
    }
    result = subprocess.run(
        [node, str(PROVISION), "--render-only", str(out)], env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "k" * 40 not in result.stdout + result.stderr, "the key must never be printed"

    rendered = sorted((out / "workflows").glob("*.json"))
    assert {p.name for p in rendered} == set(EXPECTED)
    for path in rendered:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"__[A-Z][A-Z0-9_]*__", text), path.name
        assert "http://backend:8000/api/v1/" in text or path.name == "error_handler.json"
        assert "backend:8000//" not in text, "trailing slash of the backend URL must be trimmed"
        json.loads(text)  # the quote in the notification URL had to be escaped, not break the JSON
    assert 'https://hooks.example/a\\"b' in (out / "workflows" / "reporting.json").read_text(encoding="utf-8")

    credentials = json.loads((out / "credentials.json").read_text(encoding="utf-8"))
    assert credentials == [
        {
            "id": CREDENTIAL_ID,
            "name": "NexMarket Backend Key",
            "type": "httpHeaderAuth",
            "data": {"name": "X-N8N-API-Key", "value": "k" * 40},
        }
    ]
    # No workflow carries the key; only the credentials file does.
    assert all("k" * 40 not in p.read_text(encoding="utf-8") for p in rendered)


@pytest.mark.skipif(node is None, reason="node is not installed")
def test_provisioning_refuses_to_run_without_the_api_key(tmp_path):
    result = subprocess.run(
        [node, str(PROVISION), "--render-only", str(tmp_path / "x")],
        env={k: v for k, v in os.environ.items() if not k.startswith(("N8N_", "NEXMARKET_"))},
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "N8N_API_KEY" in result.stderr


def test_creation_polling_outlasts_a_real_gpu_pipeline_run():
    """Creation (SDXL + rescoring) takes about 12 minutes; a 2-minute window failed every real run."""
    wf = _load("campaign_pipeline.json")
    nodes = {n["name"]: n["parameters"] for n in wf["nodes"]}
    wait = nodes["Wait Creation"]
    seconds = wait["amount"] * {"seconds": 1, "minutes": 60}[wait["unit"]]
    polls = nodes["Check Creation Timeout"]["conditions"]["conditions"][0]["rightValue"]
    assert seconds * polls >= 20 * 60


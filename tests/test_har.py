import base64
import hashlib
import json
from pathlib import Path

from xray.fetchers import FixtureFetcher
from xray.har import HarFetcher
from xray.pipeline import build_report

ROOT = "https://duru.example/"
EVENTS = ROOT + "events"


def entry(url, *, kind=None, ref=None, referer=None, mime="application/json",
          text=None, headers=(), status=200, encoding=None):
    fields = list(headers)
    if referer:
        fields.append({"name": "Referer", "value": referer})
    content = {"mimeType": mime}
    if text is not None:
        content["text"] = text
    if encoding is not None:
        content["encoding"] = encoding
    result = {
        "request": {"url": url, "headers": fields, "method": "GET"},
        "response": {"status": status, "content": content},
    }
    if kind:
        result["_resourceType"] = kind
    if ref:
        result["pageref"] = ref
    return result


def har_file(tmp_path, entries):
    path = tmp_path / "capture.har"
    path.write_text(json.dumps({"log": {"version": "1.2", "entries": entries}}))
    return path


def test_har_pipeline_keeps_evidence_without_query_values_or_credentials(tmp_path):
    target = "https://api.duru.example/api/tickets?pass%20code=secret_query_value#secret_fragment"
    body = base64.b64encode('{"left": 9, "note": "secret_body_value"}'.encode()).decode()
    path = har_file(tmp_path, [
        entry(ROOT, kind="document", ref="page1", mime="text/html"),
        entry(target, kind="fetch", ref="page1", mime="application/vnd.tickets+json",
              text=body, encoding="base64", status=206,
              headers=[{"name": "Authorization", "value": "Bearer secret_bearer_value"}]),
        entry("https://user:secret_password@api.duru.example/private", kind="fetch", ref="page1"),
    ])
    base = FixtureFetcher(Path(__file__).parent / "fixtures")
    wrapped = HarFetcher(base, path)
    assert wrapped.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert wrapped.recorded_resource(ROOT + "images/studio.png").body.startswith(b"\x89PNG")
    report = build_report([ROOT], wrapped, depth=0)
    backend = report["sites"][0]["pages"][0]["backend"]
    schema, = backend["response_schemas"]["value"]
    assert schema["endpoint"] == "https://api.duru.example/api/tickets?pass%20code={value}"
    assert schema["status"] == 206
    assert schema["schema"]["properties"]["left"] == {"type": "integer"}
    assert backend["auth_headers"]["value"] == ["Authorization"]
    assert "secret_" not in json.dumps(report)


def test_ambiguous_document_or_referer_is_not_misattributed(tmp_path):
    path = har_file(tmp_path, [
        entry(EVENTS, kind="document", ref="p", mime="text/html"),
        entry(ROOT + "visit", kind="document", ref="p", mime="text/html"),
        entry(ROOT + "ambiguous", kind="xhr", ref="p"),
        entry(ROOT + "conflicts", kind="xhr", ref="p", referer=ROOT + "other"),
        entry(ROOT + "origin", kind="xhr", ref="p", referer=ROOT),
        entry(ROOT + "clear", kind="fetch", ref="p", referer=EVENTS),
        entry(ROOT + "nocontext", kind="xhr"),
        entry(ROOT + "script.js", kind="script", referer=EVENTS),
        entry("https://elsewhere.example/unsure", kind="xhr", referer=ROOT),
    ])
    observed = HarFetcher(object(), path)
    assert [i["url"] for i, _ in observed.observations(EVENTS)] == [ROOT + "clear"]
    assert not observed.observations(ROOT + "visit")
    assert not observed.observations(ROOT)


def test_plain_har_headers_and_uncaptured_bodies(tmp_path):
    # Standard HAR headers still identify an AJAX call without Chrome's
    # _resourceType extension. Missing or unreadable bodies retain call evidence.
    xhr = [{"name": "X-Requested-With", "value": "XMLHttpRequest"}]
    path = har_file(tmp_path, [
        entry(ROOT + "no-body", headers=xhr, referer=EVENTS),
        entry(ROOT + "invalid-body", headers=xhr, referer=EVENTS, encoding="base64", text="!"),
        entry(ROOT + "image", headers=xhr, referer=EVENTS, mime="image/png", text="secret_body"),
        entry(ROOT + "invalid-status", headers=xhr, referer=EVENTS, status="invalid"),
        {}, {"request": None, "response": {}},
    ])
    observed = HarFetcher(object(), path).observations(EVENTS)
    assert [i["url"] for i, _ in observed] == [ROOT + s for s in ("no-body", "invalid-body", "image")]
    assert all(r.body == b"" for _, r in observed)


def test_cli_har_adds_to_existing_fixture_and_preserves_provenance(tmp_path):
    from xray.cli import main

    root = "https://moru.example/"
    path = har_file(tmp_path, [
        entry(root, kind="document", ref="library", mime="text/html"),
        entry(root + "api/hours", ref="library", kind="xhr", text='{"open": true}'),
    ])
    out = tmp_path / "out"
    assert main(["run", root, "--depth", "0", "--har", str(path), "-o", str(out)]) == 0
    report = json.loads((out / "report.json").read_text())
    assert report["settings"]["har_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    schemas = report["sites"][0]["pages"][0]["backend"]["response_schemas"]["value"]
    assert {schema["endpoint"] for schema in schemas} == {root + "api/books", root + "api/hours"}

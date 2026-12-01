import json

import httpx
import pytest

from app.services.ai_editorial_preview import (
    MODEL, MAX_SOURCE_CHARS, MAX_OUTPUT_TOKENS, PreviewError, request_preview,
)

SOURCE = "The director said the library will extend its opening hours to 9 p.m."

def angle(evidence=SOURCE):
    return {
        "title": "Library plans longer hours", "rationale": "The change affects visitors.",
        "evidence": evidence, "review_notes": ["Confirm schedule before publication."],
        "balanced": {"headline": "Director announces longer library hours", "hook": "A change to the schedule."},
        "news_desk": {"headline": "Library plans to stay open until 9 p.m.", "hook": "The director announces the plan."},
        "explainer": {"headline": "What the longer library hours mean", "hook": "Visitors could have more time."},
        "social": {"headline": "More time at the library?", "hook": "The director says hours will extend."},
    }

def completed(angles):
    return {"status": "completed", "model": MODEL, "output": [
        {"type": "message", "content": [
            {"type": "output_text", "text": json.dumps({"angles": angles})}
        ]}
    ], "usage": {"input_tokens": 100, "output_tokens": 200, "total_tokens": 300}}

def test_preview_request_and_exact_quote():
    calls = []
    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        assert str(request.url) == "https://api.openai.com/v1/responses"
        assert request.headers["Authorization"] == "Bearer fake-key"
        assert body["input"] == SOURCE
        assert body["model"] == MODEL
        assert body["store"] is False
        assert body["max_output_tokens"] == MAX_OUTPUT_TOKENS
        assert body["text"]["format"]["strict"] is True
        assert "tools" not in body
        return httpx.Response(200, json=completed([angle()]))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = request_preview(SOURCE, "fake-key", client=client)
    assert len(calls) == 1
    item = result["angles"][0]
    assert SOURCE[item["source_start_char"]:item["source_end_char"]] == item["evidence"]
    assert item["status"] == "needs_human_review"
    assert item["verification"] == "exact_quote_located_not_claim_verified"
    assert result["status"] == "draft_only"
    assert result["usage"]["total_tokens"] == 300

@pytest.mark.parametrize("source,key", [("", "fake-key"), ("x" * (MAX_SOURCE_CHARS + 1), "fake-key"), (SOURCE, "")])
def test_invalid_input_never_calls_provider(source, key):
    def handler(request):
        pytest.fail("Unexpected provider call")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PreviewError):
            request_preview(source, key, client=client)

@pytest.mark.parametrize("source,body", [
    (SOURCE, completed([angle("fabricated quotation")])),
    (SOURCE + " " + SOURCE, completed([angle()])),
    (SOURCE, completed([angle(), angle()])),
    (SOURCE, completed([angle()] * 4)),
    (SOURCE, {"status": "incomplete"}),
    (SOURCE, {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}),
    (SOURCE, {"status": "completed", "output": []}),
    (SOURCE, completed([{"title": "missing fields"}])),
])
def test_invalid_evidence_or_response_rejected(source, body):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body))) as client:
        with pytest.raises(PreviewError):
            request_preview(source, "fake-key", client=client)

def test_provider_failure_no_retry_or_secret_leak():
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(429, text="fake-key")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PreviewError, match="HTTP 429") as error:
            request_preview(SOURCE, "fake-key", client=client)
    assert "fake-key" not in str(error.value)
    assert len(calls) == 1

def test_empty_angles_allowed():
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=completed([])))) as client:
        assert request_preview(SOURCE, "fake-key", client=client)["angles"] == []

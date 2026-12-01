import json

import httpx
import pytest

from app.services.ai_editorial_preview import (
    MODEL, MAX_SOURCE_CHARS, MAX_OUTPUT_TOKENS, MAX_PASSAGES,
    PreviewError, request_preview, source_passages,
)

SOURCE = "The director said the library will extend its opening hours to 9 p.m."

def angle(first=1, last=1):
    return {
        "title": "Library plans longer hours", "rationale": "The change affects visitors.",
        "evidence_range_id": f"{first}-{last}", "review_notes": ["Confirm schedule before publication."],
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
        assert json.loads(body["input"]) == [{"id": 1, "text": SOURCE}]
        assert body["model"] == MODEL
        assert body["store"] is False
        assert body["max_output_tokens"] == MAX_OUTPUT_TOKENS
        assert body["text"]["format"]["strict"] is True
        assert body["text"]["format"]["schema"]["$defs"]["Angle"]["properties"]["evidence_range_id"]["enum"] == ["1-1"]
        assert "tools" not in body
        return httpx.Response(200, json=completed([angle()]))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = request_preview(SOURCE, "fake-key", client=client)
    assert len(calls) == 1
    item = result["angles"][0]
    assert SOURCE[item["source_start_char"]:item["source_end_char"]] == item["evidence"]
    assert item["evidence_start_id"] == item["evidence_end_id"] == 1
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
    (SOURCE, completed([angle(999, 999)])),
    (SOURCE, completed([angle(0, 1)])),
    (SOURCE, completed([angle(2, 1)])),
    (SOURCE, completed([{**angle(), "evidence_range_id": 1}])),
    ("One. Two. Three. Four. Five.", completed([angle(1, 5)])),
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


def test_repeated_text_is_disambiguated_by_passage_id():
    source = "The library opens late.\nThe library opens late."
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=completed([angle(2, 2)])))) as client:
        item = request_preview(source, "fake-key", client=client)["angles"][0]
    assert item["source_start_char"] == source.rindex("The library")
    assert item["evidence"] == "The library opens late."


def test_range_preserves_exact_original_spacing_and_unicode():
    source = "  The director said 9 p.m. on weekdays.\n\n  Students said “thank you”.  "
    passages = source_passages(source)
    assert [p["text"] for p in passages] == [
        "The director said 9 p.m. on weekdays.",
        "Students said “thank you”.",
    ]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=completed([angle(1, 2)])))) as client:
        item = request_preview(source, "fake-key", client=client)["angles"][0]
    assert item["evidence"] == source.strip()
    assert source[item["source_start_char"]:item["source_end_char"]] == source.strip()


def test_long_passages_preserve_every_non_whitespace_character():
    source = "x" * 701 + "  " + "word " * 350
    passages = source_passages(source)
    assert all(0 < len(p["text"]) <= 650 for p in passages)
    assert "".join("".join(p["text"].split()) for p in passages) == "".join(source.split())
    assert all(source[p["start"]:p["end"]] == p["text"] for p in passages)


def test_model_cannot_supply_its_own_evidence_text():
    item = {**angle(), "evidence": "invented evidence"}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=completed([item])))) as client:
        with pytest.raises(PreviewError):
            request_preview(SOURCE, "fake-key", client=client)


def test_schema_only_offers_contiguous_valid_ranges():
    source = "One. Two. Three. Four. Five."
    def handler(request):
        body = json.loads(request.content)
        ids = body["text"]["format"]["schema"]["$defs"]["Angle"]["properties"]["evidence_range_id"]["enum"]
        expected = {f"{a}-{b}" for a in range(1, 6) for b in range(a, min(a + 4, 6))}
        assert set(ids) == expected
        assert "1-5" not in ids
        assert "5-2" not in ids
        return httpx.Response(200, json=completed([angle(2, 5)]))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        item = request_preview(source, "fake-key", client=client)["angles"][0]
    assert item["evidence"] == "Two. Three. Four. Five."
    assert item["evidence_start_id"] == 2
    assert item["evidence_end_id"] == 5


def test_maximum_passage_count_keeps_schema_within_enum_limits():
    source = "Sentence. " * MAX_PASSAGES
    def handler(request):
        body = json.loads(request.content)
        ids = body["text"]["format"]["schema"]["$defs"]["Angle"]["properties"]["evidence_range_id"]["enum"]
        assert len(ids) == 4 * MAX_PASSAGES - 6
        assert len(ids) <= 1000
        assert sum(map(len, ids)) <= 15000
        return httpx.Response(200, json=completed([]))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert request_preview(source, "fake-key", client=client)["angles"] == []


def test_excessive_passage_count_rejected_before_provider_call():
    source = "Sentence. " * (MAX_PASSAGES + 1)
    def handler(request):
        pytest.fail("Unexpected paid provider call")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PreviewError, match="passage-count"):
            request_preview(source, "fake-key", client=client)

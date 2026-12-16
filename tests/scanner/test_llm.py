import json

import httpx

from apimon.scanner.llm import LLMConfig, llm_extract
from apimon.scanner.models import SourceFile


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_llm_fallback_returns_only_valid_low_confidence_candidates():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "endpoints": [
                                        {"method": "GET", "path": "/widgets", "description": "List widgets"},
                                        {"method": "BOGUS", "path": "/bad"},
                                        "not-an-object",
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    files = [SourceFile(rel_path="routes.xyz", abs_path="routes.xyz", size=10, text="route GET /widgets")]
    result = llm_extract(files, LLMConfig(api_key="test-key", model="test-model", base_url="https://llm.test/v1"), client=_client(handler))
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert (candidate.method, candidate.path) == ("GET", "/widgets")
    assert candidate.confidence == "low"
    assert candidate.source_origin == "llm"


def test_llm_fallback_bad_json_is_reported_not_raised():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    files = [SourceFile(rel_path="a.xyz", abs_path="a.xyz", size=5, text="hello")]
    result = llm_extract(files, LLMConfig(api_key="k", model="m", base_url="https://llm.test/v1"), client=_client(handler))
    assert result.candidates == []
    assert result.warnings


def test_llm_fallback_requires_api_key():
    files = [SourceFile(rel_path="a.xyz", abs_path="a.xyz", size=5, text="hello")]
    result = llm_extract(files, LLMConfig(api_key="", model="m", base_url="https://llm.test/v1"))
    assert result.candidates == []
    assert any("API key" in w for w in result.warnings)

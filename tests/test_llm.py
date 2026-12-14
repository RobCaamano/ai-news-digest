from types import SimpleNamespace

import pytest
from google.genai import errors

from digest.llm import LLM, LLMUnavailable, retry_delay_s
from digest.models import TriageResult


def api_error(code, delay=None):
    details = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}] if delay else []
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "S", "details": details}})


class FakeModels:
    def __init__(self, script):
        self.script, self.calls = script, []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        r = self.script[model].pop(0)
        if isinstance(r, Exception):
            raise r
        return SimpleNamespace(text=r, usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=5, thoughts_token_count=0))


def make(script):
    sleeps = []
    fm = FakeModels(script)
    llm = LLM("k", pace_s=0, client=SimpleNamespace(models=fm), sleep=sleeps.append)
    return llm, fm, sleeps


def test_retry_delay_parsing():
    assert retry_delay_s(api_error(429, "23s")) == 23
    assert retry_delay_s(api_error(503)) is None


def test_retry_honors_server_delay_then_succeeds():
    llm, fm, sleeps = make({"a": [api_error(429, "5s"), '{"items": []}']})
    out, _ = llm.generate(["a"], "p", schema=TriageResult)
    assert out.items == [] and fm.calls == ["a", "a"] and sleeps == [6]
    assert llm.usage["a"]["calls"] == 2 and llm.usage["a"]["errors"] == 1


def test_falls_through_chain():
    llm, fm, sleeps = make({"a": [api_error(503)] * 4, "b": [api_error(404)], "c": ["not json", ], "d": ["hi"]})
    with pytest.raises(LLMUnavailable):
        llm.generate(["a", "b", "c"], "p", schema=TriageResult)
    assert fm.calls == ["a"] * 4 + ["b", "c"]
    assert sleeps == [8, 16, 32]
    text, _ = llm.generate(["d"], "p")
    assert text == "hi"


def test_long_quota_delay_skips_model():
    llm, fm, _ = make({"a": [api_error(429, "3600s")], "b": ['{"items": []}']})
    llm.generate(["a", "b"], "p", schema=TriageResult)
    assert fm.calls == ["a", "b"]


def test_budget_exhausted_fails_fast():
    fm = FakeModels({"a": ["hi"]})
    llm = LLM("k", pace_s=0, client=SimpleNamespace(models=fm), budget_s=-1)
    with pytest.raises(LLMUnavailable):
        llm.generate(["a"], "p")
    assert fm.calls == []


def test_transport_timeout_falls_through():
    import httpx
    llm, fm, _ = make({"a": [httpx.ReadTimeout("slow")], "b": ["ok"]})
    assert llm.generate(["a", "b"], "p")[0] == "ok"

"""/param keys 1bcoder reads itself (an agent file's autoexit, ask_limit…) never reach a
provider: Groq via LiteLLM answered 400 "property 'autoexit' is unsupported"."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


def test_local_params_are_not_sent():
    c = object.__new__(chat.CoderCLI)
    c.params = {"autoexit": True, "ask_limit": 4000, "ask_show": 2000, "retry_cap": 3,
                "run_timeout": 60, "temperature": 0.4, "num_predict": 3000}
    assert c._request_params() == {"temperature": 0.4, "num_predict": 3000}


# the 400 Groq gave through LiteLLM when gpt-oss called its built-in container.exec
GROQ_400 = ('{"error":{"message":"litellm.BadRequestError: GroqException - {\\"error\\":{\\"message\\":'
            '\\"Tool choice is none, but model called a tool\\",\\"type\\":\\"invalid_request_error\\",'
            '\\"code\\":\\"tool_use_failed\\",\\"failed_generation\\":\\"{\\\\\\"name\\\\\\": '
            '\\\\\\"container.exec\\\\\\", \\\\\\"arguments\\\\\\": {\\\\\\"cmd\\\\\\":[\\\\\\"bash\\\\\\",'
            '\\\\\\"-lc\\\\\\",\\\\\\"ls -R\\\\\\"]}}\\"}}\\n. Received Model Group=openai/gpt-oss-20b",'
            '"type":null,"param":null,"code":"400"}}')


def test_a_refused_native_tool_call_becomes_an_action():
    acts = chat._failed_tool_call_actions(GROQ_400)
    assert len(acts) == 1 and acts[0].startswith("ACTION: /") and "ls" in acts[0]


def test_a_refusal_mid_stream_is_asked_again_without_streaming(monkeypatch):
    """Streamed, LiteLLM sends the refusal as an error event without the call; the
    request again, not streamed, gets the 400 that has it."""
    sent = {}

    class Resp:
        status_code, text = 400, GROQ_400

    def post(url, json=None, timeout=None):
        sent.update(json)
        return Resp()

    monkeypatch.setattr(chat.requests, "post", post)
    c = object.__new__(chat.CoderCLI)
    c.base_url, c.timeout = "http://x", 10
    acts = c._refused_tool_call_retry({"model": "m", "messages": [], "stream": True})
    assert sent["stream"] is False and acts == ["ACTION: /run ls -R"]


class _R:
    def __init__(self, code, text, headers=None):
        self.status_code, self.text, self.headers = code, text, headers or {}


def test_rate_limit_wait_reads_the_provider():
    assert chat._rate_limit_wait(_R(429, "", {"retry-after": "7"})) == 8
    assert chat._rate_limit_wait(_R(429, "Please try again in 7.5s. Need more")) == 8.5
    assert chat._rate_limit_wait(_R(429, "Please try again in 1m2s")) == 63
    assert chat._rate_limit_wait(_R(429, "Please try again in 461.999ms")) == 1.461999
    assert chat._rate_limit_wait(_R(429, "Rate limit reached for model")) == 20.0
    assert chat._rate_limit_wait(_R(429, "slow down")) is None


def test_a_429_waits_and_asks_again(monkeypatch):
    answers = iter([_R(429, "Please try again in 2s"), _R(400, GROQ_400)])
    monkeypatch.setattr(chat.requests, "post", lambda url, json=None, timeout=None: next(answers))
    slept = []
    monkeypatch.setattr(chat.time, "sleep", slept.append)
    c = object.__new__(chat.CoderCLI)
    c.base_url, c.timeout = "http://x", 10
    assert c._refused_tool_call_retry({"stream": True}) == ["ACTION: /run ls -R"]
    assert slept == [3]


def test_an_unparsable_generation_is_asked_again(monkeypatch):
    answers = iter([_R(400, '{"error":{"message":"Parsing failed. The model generated output that could not'
                            ' be parsed."}}'), _R(400, GROQ_400)])
    monkeypatch.setattr(chat.requests, "post", lambda url, json=None, timeout=None: next(answers))
    c = object.__new__(chat.CoderCLI)
    c.base_url, c.timeout = "http://x", 10
    assert c._refused_tool_call_retry({"stream": True}) == ["ACTION: /run ls -R"]


def test_other_errors_give_nothing():
    assert chat._failed_tool_call_actions('{"error":{"message":"rate limit"}}') == []
    assert chat._failed_tool_call_actions("") == []

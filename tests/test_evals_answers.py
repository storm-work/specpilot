import httpx

from specpilot.evals.answers import (
    Claim,
    facts_found,
    judge,
    judge_prompt,
    normalize,
    parse_verdicts,
    percentile,
    split_claims,
)
from specpilot.providers.chat import ChatReply, OpenAICompatChat, ScriptedChat


def test_normalize_units_separators_and_dashes() -> None:
    assert normalize("1,800 lb, 42‑in. and 6 ft") == "1800 pounds, 42-in. and 6 feet"  # noqa: RUF001
    assert normalize("**42 inches** (1.1 m)") == "42 inches (1.1 m)"
    assert facts_found("limit to 1,800 lbs and 900 pounds", ["1,800 pounds", "5,000 pounds"]) == [
        True,
        False,
    ]


def test_split_claims_keeps_citations_with_their_sentence() -> None:
    answer = (
        "**Answer** – the top rail must be 42 in. high, e.g. on decks.[S1][S3] "
        "Deceleration is limited to 3.5 feet [S4, S5].\n"
        "- Nets go at most 30 feet below 【ignored】 the surface [S2].\n"
        "The scaffold trigger (10 ft) is higher than for edges (6 ft).\n"
        "Short [S9]."
    )
    claims, uncited = split_claims(answer)

    assert [(c.labels, c.text[-12:]) for c in claims] == [
        (["S1", "S3"], "g. on decks."),
        (["S4", "S5"], "to 3.5 feet."),
        (["S2"], "the surface."),
    ]
    assert uncited == ["The scaffold trigger (10 ft) is higher than for edges (6 ft)."]


def test_parse_verdicts_is_lenient_and_conservative() -> None:
    claims = [Claim(1, "a", ["S1"]), Claim(2, "b", ["S1"]), Claim(3, "c", ["S2"])]
    content = (
        'Sure: {"verdicts": [{"n": 1, "verdict": "Supported"}, {"n": "2", "verdict": "partial"}]}'
    )

    v = parse_verdicts(content, claims)
    assert [x.verdict for x in v] == ["supported", "unsupported", "unsupported"]
    assert v[2].reason == "no verdict returned"


def test_judge_sends_only_cited_sources() -> None:
    claims = [Claim(1, "Rails are 42 inches.", ["S2"])]
    prompt = judge_prompt(claims, {"S1": "unused", "S2": "42 inches plus or minus 3"})
    assert '<source id="S2">' in prompt and "unused" not in prompt

    chat = ScriptedChat(
        [ChatReply('{"verdicts":[{"n":1,"verdict":"supported"}]}', [], "j", 1, 1, None)]
    )
    assert judge(chat, claims, {"S2": "42 inches"})[0].verdict == "supported"


def test_percentile() -> None:
    assert percentile([5, 1, 3, 2, 4], 50) == 3
    assert percentile([], 95) == 0.0


def test_chat_waits_out_rate_limits_when_allowed() -> None:
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, headers={"retry-after": "4"}, text="tokens per minute")
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}, "model": "m"}
        )

    chat = OpenAICompatChat(
        api_key="k", models=["m"], max_wait=60, sleep=sleeps.append,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )  # fmt: skip
    assert chat.complete([], max_tokens=5).content == "ok"
    assert sleeps == [5.0, 5.0]

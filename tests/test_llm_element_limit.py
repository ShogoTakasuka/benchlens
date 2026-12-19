"""Exercise the streamed LLM body element limit on both routes."""

import asyncio
import base64
import json

import pytest

from request_limits import MIB
from test_ask_body_budget import assert_counts, body_chunk
from test_llm import IMAGE, PNG, answer
from test_llm_cli import ANSWER, cli, kind, mark_logged_in
from test_llm_slots import streamed_request


ASK = "/api/llm/ask"
EXTRACT = "/api/llm/extract"


@pytest.mark.parametrize("path", [ASK, EXTRACT])
@pytest.mark.parametrize("excess", [0, 1], ids=["at-limit", "over-limit"])
def test_streamed_element_limit(logged_in, configure_llm, path, excess):
    def opener(*args, **kwargs):
        assert excess == 0, "An oversized body reached the LLM"
        return answer("{}")

    configure_llm(openers={"ollama": opener})
    # Six counted bytes outside the text: two opening objects, two opening
    # arrays, and two field separators. Put the counted bytes across chunks.
    chunks = [
        b'{"images":["' + IMAGE.encode("ascii") + b'"]',
        b',"question":"q","extra":',
        b'[',
        b'{"text":"' + b',' * 150_000,
        b',' * (149_994 + excess) + b'"}]}',
    ]
    received = 0
    messages = iter(enumerate(chunks))

    async def receive():
        nonlocal received
        message = next(messages, None)
        if message is None:
            # For rejection, leave the upload open to check that the server
            # responds as soon as it sees the extra byte.
            await asyncio.Future()
        index, chunk = message
        assert_counts(users=1, received=received)
        received += len(chunk)
        return body_chunk(chunk, more=bool(excess) or index < len(chunks) - 1)

    status, payload = asyncio.run(asyncio.wait_for(streamed_request(logged_in, path, receive), 5))
    assert received == sum(map(len, chunks))
    assert_counts()
    if excess:
        assert status == 413
        assert json.loads(payload) == {
            "detail": "LLM input is too large",
            "code": "context_too_large",
            "args": {},
        }
    else:
        assert status == 200, payload


def test_large_question_and_photos_reach_fake_cli(logged_in, cli, kind):
    make, users = cli
    root, _, *_ = make(kind)
    mark_logged_in(root, users[0], kind)

    photo_size, remainder = divmod(16 * MIB, 20)
    images = [
        base64.b64encode(PNG.ljust(photo_size + (index < remainder), b"\0")).decode("ascii")
        for index in range(20)
    ]
    # Escaped quotes make the body exceed the limit if quotes are counted.
    question = "," * 150_000 + '"' * 150_000 + "q" * 700_000
    reply = logged_in.post(ASK, json={"question": question, "images": images})
    assert reply.status_code == 200, reply.text
    assert reply.json()["answer"] == ANSWER
    assert reply.json()["mouth_id"] == kind
    assert_counts()

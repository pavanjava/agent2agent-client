import asyncio
import json

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.utils import base64url_encode

from common_client.client import A2AClient, A2ACardResolver
from common_client.types import A2AClientCardError

CARD = {
    "name": "a",
    "url": "http://agent.test/rpc",
    "version": "1",
    "capabilities": {},
    "skills": [],
}


REAL_CLIENTS = {name: getattr(httpx, name) for name in ("Client", "AsyncClient")}


def mock_http(monkeypatch, handler):
    for name, real in REAL_CLIENTS.items():
        monkeypatch.setattr(
            httpx, name, lambda real=real, **kw: real(transport=httpx.MockTransport(handler), **kw)
        )


def resolve(monkeypatch, card, **kwargs):
    mock_http(monkeypatch, lambda request: httpx.Response(200, json=card))
    return A2ACardResolver("http://agent.test", **kwargs).get_agent_card()


def new_key():
    private = ec.generate_private_key(ec.SECP256R1())
    public = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(private.public_key()))
    return private, public


def sign(card, private):
    payload = json.dumps(card, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    protected, _, signature = jwt.api_jws.encode(payload, private, algorithm="ES256").split(".")
    return {**card, "signatures": [{"protected": protected, "signature": signature}]}


@pytest.mark.parametrize(
    "url", ["http://evil.test/rpc", "https://agent.test/rpc", "http://agent.test:8080/", "http://agent.test@evil.test/"]
)
def test_cross_origin_url_rejected(monkeypatch, url):
    with pytest.raises(A2AClientCardError, match="origin"):
        resolve(monkeypatch, {**CARD, "url": url})
    assert resolve(monkeypatch, {**CARD, "url": url}, allow_cross_origin=True).url == url


def test_signatures(monkeypatch):
    private, public = new_key()
    signed = sign(CARD, private)
    assert resolve(monkeypatch, signed, trusted_keys=[public]).signatures == signed["signatures"]
    bad = [
        CARD,  # signature stripped
        {**signed, "name": "tampered"},
        sign(CARD, new_key()[0]),  # untrusted signer
        {**CARD, "signatures": [{"protected": "x", "signature": "y"}]},
    ]
    for card in bad:
        with pytest.raises(A2AClientCardError, match="signature"):
            resolve(monkeypatch, card, trusted_keys=[public])


def test_unverified_signature_warns(monkeypatch, caplog):
    card = {**CARD, "signatures": [{"protected": "x", "signature": "y"}]}
    assert resolve(monkeypatch, card).signatures
    assert "not verified" in caplog.text


def test_headers_and_invisible_characters(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        task = {"id": "t", "status": {"state": "completed"}, "artifacts": [{"parts": [{"type": "text", "text": "re\u200bply"}]}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": task})

    mock_http(monkeypatch, handler)
    client = A2AClient(url="http://agent.test/rpc", headers={"Authorization": "Bearer t"})
    message = {"role": "user", "parts": [{"type": "text", "text": "h\U000e0041i"}]}
    sent = asyncio.run(client.send_task({"id": "t", "message": message}))
    fetched = asyncio.run(client.get_task({"id": "t"}))  # used to raise TypeError
    assert sent.result.artifacts[0].parts[0].text == "reply"
    assert fetched.result.id == "t"
    assert json.loads(seen[0].content)["params"]["message"]["parts"][0]["text"] == "hi"
    assert all(r.headers["authorization"] == "Bearer t" for r in seen)

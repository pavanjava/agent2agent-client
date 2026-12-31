import json
import logging
from typing import Any

import httpx
import jwt
from jwt.utils import base64url_encode

from common_client.types import (
    AgentCard,
    A2AClientCardError,
    A2AClientJSONError,
)
from common_client.utils.sanitize import strip_invisible

logger = logging.getLogger(__name__)

# Asymmetric only, so a public key can never be used as an HMAC secret.
_ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]


def _origin(url: str) -> tuple:
    parsed = httpx.URL(url)
    return parsed.scheme, parsed.host, parsed.port


def _has_valid_signature(card: dict[str, Any], trusted_keys: list[dict]) -> bool:
    unsigned = {k: v for k, v in card.items() if k != "signatures"}
    # shortcut: sorted compact JSON equals RFC 8785 for strings, booleans and integers only; use a JCS library if cards carry floats.
    payload = base64url_encode(
        json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).decode()
    for entry in card.get("signatures") or []:
        for key in trusted_keys:
            try:
                token = f"{entry['protected']}.{payload}.{entry['signature']}"
                jwt.api_jws.decode(token, jwt.PyJWK(key).key, algorithms=_ALGORITHMS)
                return True
            except Exception as e:
                logger.debug(f"Agent card signature did not verify: {e}")
    return False


class A2ACardResolver:
    def __init__(
        self,
        base_url,
        agent_card_path="/.well-known/agent.json",
        trusted_keys: list[dict] | None = None,
        allow_cross_origin: bool = False,
    ):
        """`trusted_keys` are public JWKs; if given, the card must be signed by one of them.
        `allow_cross_origin` accepts a card whose url is not on the same origin as `base_url`.
        """
        self.base_url = base_url.rstrip("/")
        self.agent_card_path = agent_card_path.lstrip("/")
        self.trusted_keys = trusted_keys
        self.allow_cross_origin = allow_cross_origin

    def get_agent_card(self) -> AgentCard:
        with httpx.Client() as client:
            response = client.get(self.base_url + "/" + self.agent_card_path)
            response.raise_for_status()
            try:
                data = response.json()
            except json.JSONDecodeError as e:
                raise A2AClientJSONError(str(e)) from e

        # Verify what was served, before anything is stripped from it.
        if self.trusted_keys is not None:
            if not _has_valid_signature(data, self.trusted_keys):
                raise A2AClientCardError("Agent card has no valid signature from a trusted key")
        elif data.get("signatures"):
            logger.warning("Agent card signatures were not verified: no trusted_keys configured")

        card = AgentCard(**strip_invisible(data))
        if not self.allow_cross_origin and _origin(card.url) != _origin(self.base_url):
            raise A2AClientCardError(
                f"Agent card url {card.url!r} is not on the same origin as {self.base_url!r}; "
                "pass allow_cross_origin=True if you trust it"
            )
        return card

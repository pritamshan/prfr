"""Wrapper around Groq's OpenAI-compatible chat completions API.

The rest of prfr was written against Anthropic's Messages API: the agent loop,
the advise_next_step skill and LLM-call logging send conversations as
Anthropic-style messages (including `tool_result` blocks) and read
`stop_reason`, `content` blocks (`type` "text" / "tool_use"), `usage` and
`model` from each response. This module translates both directions, so those
callers did not have to change when the provider moved to Groq.

The previous Gemini implementation is kept, commented out, at the end of the file.
"""

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import config_values

_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"

# Retry temporary failures (overloaded, rate-limited, server errors) with
# exponential backoff before giving up.
_ATTEMPTS = 4
_RETRY_CODES = {408, 429, 500, 502, 503, 504}

# Used for a request when the main model is still overloaded or rate-limited
# after the retries above.
_BACKUP_ENGINE = "openai/gpt-oss-20b"
_BACKUP_TRIGGER_CODES = {429, 500, 502, 503, 504}

# gpt-oss models reason before answering; leave room for that on top of the
# caller's cap so short replies are not cut off.
_REASONING_HEADROOM = 1024


@dataclass
class WordChunk:
    """A text block of a model response."""

    text: str
    type: str = "text"


@dataclass
class OperationCall:
    """A tool call requested by the model."""

    id: str
    name: str
    input: dict[str, Any]
    type: str = "tool_use"


@dataclass
class TokenTally:
    """Token counts for one call, in the fields llm-call logging reads."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


@dataclass
class EngineReply:
    """One model response, shaped like an Anthropic `Message`."""

    model: str
    stop_reason: str
    content: list
    usage: TokenTally


class EngineGateway:
    """Small wrapper around the Groq API.

    Keeps the model name and request setup in one place, so the agent loop and
    the skills never call Groq themselves.
    """

    # TODO: move the model name and default max_tokens into app/config.py settings.
    # TODO: try tuning the model temperature.
    def __init__(self):
        """Set the model name. The API key is only needed when a request is
        made, so the app still starts when no key is set."""
        self.model = "openai/gpt-oss-120b"

    async def generate(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        system: str | None = None,
        max_tokens: int = 4096,
    ) -> EngineReply:
        """Send one chat completion request and return the translated response.

        Args:
            messages: Conversation in Anthropic message format.
            tools: Tool schemas (`name`, `description`, `input_schema`), if any.
            system: System prompt, if any.
            max_tokens: Cap on the reply (reasoning headroom is added on top).

        Returns:
            A `EngineReply` with Anthropic-style `stop_reason`, `content`,
            `usage` and `model`.
        """
        payload: dict[str, Any] = {
            "messages": _encode_conversation(messages, system),
            "max_completion_tokens": max_tokens + _REASONING_HEADROOM,
            "reasoning_effort": "low",
            "include_reasoning": False,
        }
        if tools:
            payload["tools"] = [_encode_tool_spec(spec) for spec in tools]
        try:
            return _decode_reply(await self._post(self.model, payload), self.model)
        except httpx.HTTPStatusError as err:
            if err.response.status_code not in _BACKUP_TRIGGER_CODES:
                raise
        # Main model still busy after retries: answer this request with the fallback model.
        return _decode_reply(await self._post(_BACKUP_ENGINE, payload), _BACKUP_ENGINE)

    async def _post(self, model: str, payload: dict) -> dict:
        """POST to Groq, retrying temporary failures, and return the JSON body."""
        headers = {"Authorization": f"Bearer {config_values.groq_api_key}"}
        async with httpx.AsyncClient(timeout=60) as client:
            for attempt in range(_ATTEMPTS):
                reply = await client.post(_ENDPOINT, headers=headers, json={"model": model, **payload})
                if reply.status_code not in _RETRY_CODES or attempt == _ATTEMPTS - 1:
                    break
                await asyncio.sleep(min(2 ** attempt, 8))
        if reply.is_error:
            # Groq's error body says what was wrong; keep it in the error log.
            raise httpx.HTTPStatusError(
                f"Groq {reply.status_code}: {reply.text[:500]}", request=reply.request, response=reply,
            )
        return reply.json()


def _read_attr(chunk: Any, ident: str) -> Any:
    """Read `name` from a block that may be a dict or an object."""
    return chunk.get(ident) if isinstance(chunk, dict) else getattr(chunk, ident, None)


def _encode_tool_spec(operation: dict) -> dict:
    """Turn one `{name, description, input_schema}` tool into a function tool."""
    return {
        "type": "function",
        "function": {
            "name": operation["name"],
            "description": operation.get("description") or "",
            "parameters": operation.get("input_schema") or {"type": "object", "properties": {}},
        },
    }


def _encode_conversation(dialogue: list[dict], system: str | None) -> list[dict]:
    """Translate Anthropic-style messages into chat completion messages.

    - `tool_use` blocks become `tool_calls` on the assistant message.
    - Each `tool_result` block becomes its own `tool` message.
    """
    turns: list[dict] = [{"role": "system", "content": system}] if system else []
    for note in dialogue:
        role, body = note["role"], note["content"]
        if isinstance(body, str):
            if body:
                turns.append({"role": role, "content": body})
            continue

        words: list[str] = []
        calls: list[dict] = []
        for chunk in body:
            variety = _read_attr(chunk, "type")
            if variety == "text" and _read_attr(chunk, "text"):
                words.append(_read_attr(chunk, "text"))
            elif variety == "tool_use":
                calls.append({
                    "id": _read_attr(chunk, "id"),
                    "type": "function",
                    "function": {
                        "name": _read_attr(chunk, "name"),
                        "arguments": json.dumps(dict(_read_attr(chunk, "input") or {})),
                    },
                })
            elif variety == "tool_result":
                result = _read_attr(chunk, "content")
                turns.append({
                    "role": "tool",
                    "tool_call_id": _read_attr(chunk, "tool_use_id"),
                    "content": result if isinstance(result, str) else json.dumps(result, default=str),
                })
        if words or calls:
            turn: dict[str, Any] = {"role": role, "content": "\n".join(words)}
            if calls:
                turn["tool_calls"] = calls
            turns.append(turn)
    return turns

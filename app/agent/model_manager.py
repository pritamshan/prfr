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


def _decode_reply(reply: dict, engine: str) -> EngineReply:
    """Translate a chat completion into an Anthropic-shaped `EngineReply`.

    `stop_reason` is "tool_use" when the model asked for tools, "end_turn" for
    a normal finish, "max_tokens" when cut off, otherwise Groq's finish reason.
    """
    pick = reply["choices"][0]
    message = pick.get("message") or {}

    chunks: list = [WordChunk(text=message["content"])] if message.get("content") else []
    calls = message.get("tool_calls") or []
    for call in calls:
        chunks.append(OperationCall(
            id=call["id"],
            name=call["function"]["name"],
            input=json.loads(call["function"].get("arguments") or "{}"),
        ))

    if calls:
        halt_cause = "tool_use"
    else:
        cause = pick.get("finish_reason") or "stop"
        halt_cause = {"stop": "end_turn", "length": "max_tokens"}.get(cause, cause)

    header = reply.get("usage") or {}
    stashed = (header.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    consumption = TokenTally(
        input_tokens=max((header.get("prompt_tokens") or 0) - stashed, 0),
        output_tokens=header.get("completion_tokens") or 0,
        cache_read_input_tokens=stashed,
    )
    return EngineReply(model=engine, stop_reason=halt_cause, content=chunks, usage=consumption)


# ===========================================================================
# GEMINI IMPLEMENTATION (commented out; replaced by Groq above)
# ===========================================================================
# """Wrapper around Google's Gemini API (generateContent).
#
# The rest of prfr was written against Anthropic's Messages API: the agent loop,
# the advise_next_step skill and LLM-call logging send conversations as
# Anthropic-style messages (including `tool_result` blocks) and read
# `stop_reason`, `content` blocks (`type` "text" / "tool_use"), `usage` and
# `model` from each response. This module translates both directions, so those
# callers did not have to change when the provider moved to Gemini.
# """
#
# import json
# import uuid
# from dataclasses import dataclass
# from typing import Any
#
# from google import genai
# from google.genai import errors, types
#
# from app.config import config_values
#
# # Retry temporary failures (overloaded, rate-limited, server errors) with
# # exponential backoff before giving up, like the Anthropic SDK did by default.
# _BACKOFF_POLICY = types.HttpRetryOptions(
#     attempts=4,
#     initial_delay=1.0,
#     max_delay=8.0,
#     http_status_codes=[408, 429, 500, 502, 503, 504],
# )
#
# # Used for a request when the main model is still overloaded or rate-limited
# # after the retries above.
# _BACKUP_ENGINE = "gemini-3.6-flash"
# _BACKUP_TRIGGER_CODES = {429, 500, 502, 503, 504}
#
#
# @dataclass
# class WordChunk:
#     """A text block of a model response."""
#
#     text: str
#     type: str = "text"
#
#
# @dataclass
# class OperationCall:
#     """A tool call requested by the model.
#
#     `id` is what the agent echoes back in its `tool_result`; `wire_id` is the
#     ID Gemini sent (None if it sent none, in which case `id` was generated).
#     """
#
#     id: str
#     name: str
#     input: dict[str, Any]
#     wire_id: str | None = None
#     type: str = "tool_use"
#
#
# @dataclass
# class TokenTally:
#     """Token counts for one call, in the fields llm-call logging reads."""
#
#     input_tokens: int = 0
#     output_tokens: int = 0
#     cache_creation_input_tokens: int = 0
#     cache_read_input_tokens: int = 0
#
#
# class ReplyChunks(list):
#     """The content blocks of one response.
#
#     Also keeps the model's original Gemini turn: Gemini 3 models require that
#     turn, with its thought signatures, to be sent back unchanged when the
#     conversation continues after a tool call.
#     """
#
#     def __init__(self, blocks=(), gemini_content: types.Content | None = None):
#         super().__init__(blocks)
#         self.gemini_content = gemini_content
#
#
# @dataclass
# class EngineReply:
#     """One model response, shaped like an Anthropic `Message`."""
#
#     model: str
#     stop_reason: str
#     content: ReplyChunks
#     usage: TokenTally
#
#
# class EngineGateway:
#     """Small wrapper around the Gemini API.
#
#     Keeps the model name and client setup in one place, so the agent loop and
#     the skills never create a `genai.Client` themselves.
#     """
#
#     # TODO: move the model name and default max_tokens into app/config.py settings.
#     # TODO: try tuning the model temperature.
#     def __init__(self):
#         """Set the model name. The Gemini client is created on first use: the
#         SDK refuses to build one without an API key, and the app must still
#         start (and serve login, admin and session routes) when no key is set."""
#         self._sdk: genai.Client | None = None
#         self.model = "gemini-3.8-flash"
#
#     def _ensure_sdk(self) -> genai.Client:
#         """Return the Gemini client, creating it from the app settings once."""
#         if self._sdk is None:
#             self._sdk = genai.Client(
#                 api_key=config_values.gemini_api_key,
#                 http_options=types.HttpOptions(retry_options=_BACKOFF_POLICY),
#             )
#         return self._sdk
#
#     async def generate(
#         self,
#         messages: list[dict],
#         tools: list[dict] | None = None,
#         system: str | None = None,
#         max_tokens: int = 4096,
#     ) -> EngineReply:
#         """Send one generateContent request and return the translated response.
#
#         Args:
#             messages: Conversation in Anthropic message format.
#             tools: Tool schemas (`name`, `description`, `input_schema`), if any.
#             system: System prompt, if any.
#             max_tokens: Cap on generated tokens.
#
#         Returns:
#             A `EngineReply` with Anthropic-style `stop_reason`, `content`,
#             `usage` and `model`.
#         """
#         options = types.GenerateContentConfig(
#             max_output_tokens=max_tokens,
#             system_instruction=system or None,
#             tools=[types.Tool(function_declarations=[_encode_tool_spec(spec) for spec in tools])] if tools else None,
#             # The agent runs tools itself (after its RBAC check), never the SDK.
#             automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
#         )
#         turns = _encode_conversation(messages)
#         try:
#             reply = await self._ensure_sdk().aio.models.generate_content(
#                 model=self.model, contents=turns, config=options,
#             )
#             return _decode_gemini_reply(reply, self.model)
#         except errors.APIError as err:
#             if err.code not in _BACKUP_TRIGGER_CODES:
#                 raise
#         # Main model still busy after retries: answer this request with the fallback model.
#         reply = await self._ensure_sdk().aio.models.generate_content(
#             model=_BACKUP_ENGINE, contents=turns, config=options,
#         )
#         return _decode_gemini_reply(reply, _BACKUP_ENGINE)
#
#
# def _read_attr(chunk: Any, ident: str) -> Any:
#     """Read `name` from a block that may be a dict or an object."""
#     return chunk.get(ident) if isinstance(chunk, dict) else getattr(chunk, ident, None)
#
#
# def _encode_tool_spec(operation: dict) -> types.FunctionDeclaration:
#     """Turn one `{name, description, input_schema}` tool into a Gemini declaration."""
#     return types.FunctionDeclaration(
#         name=operation["name"],
#         description=operation.get("description"),
#         parameters_json_schema=operation.get("input_schema") or {"type": "object", "properties": {}},
#     )
#
#
# def _wrap_as_object(body_part: Any) -> dict:
#     """Gemini function responses must be JSON objects; tool results arrive as JSON text."""
#     if isinstance(body_part, str):
#         try:
#             body_part = json.loads(body_part)
#         except ValueError:
#             pass
#     return body_part if isinstance(body_part, dict) else {"result": body_part}
#
#
# def _encode_conversation(dialogue: list[dict]) -> list[types.Content]:
#     """Translate Anthropic-style messages into Gemini contents.
#
#     - A model turn returned by `generate` is replayed exactly as Gemini
#       sent it (thought signatures included).
#     - `tool_result` blocks become function responses carrying the call's ID
#       and tool name, both of which Gemini 3 requires.
#     - Consecutive user messages are merged into one user turn.
#     """
#     operation_names: dict[str, str] = {}
#     transport_ids: dict[str, str | None] = {}
#     turns: list[types.Content] = []
#
#     for note in dialogue:
#         duty = "model" if note["role"] == "assistant" else "user"
#         body_part = note["content"]
#
#         source_turn = getattr(body_part, "gemini_content", None)
#         if source_turn is not None:
#             for chunk in body_part:
#                 if _read_attr(chunk, "type") == "tool_use":
#                     operation_names[chunk.id] = chunk.name
#                     transport_ids[chunk.id] = chunk.wire_id
#             turns.append(source_turn)
#             continue
#
#         pieces: list[types.Part] = []
#         if isinstance(body_part, str):
#             if body_part:
#                 pieces.append(types.Part(text=body_part))
#         else:
#             for chunk in body_part:
#                 variety = _read_attr(chunk, "type")
#                 if variety == "text" and _read_attr(chunk, "text"):
#                     pieces.append(types.Part(text=_read_attr(chunk, "text")))
#                 elif variety == "tool_use":
#                     invocation_ref, ident = _read_attr(chunk, "id"), _read_attr(chunk, "name")
#                     operation_names[invocation_ref] = ident
#                     transport_ids.setdefault(invocation_ref, invocation_ref)
#                     pieces.append(types.Part(function_call=types.FunctionCall(
#                         id=invocation_ref, name=ident, args=dict(_read_attr(chunk, "input") or {}),
#                     )))
#                 elif variety == "tool_result":
#                     invocation_ref = _read_attr(chunk, "tool_use_id")
#                     pieces.append(types.Part(function_response=types.FunctionResponse(
#                         id=transport_ids.get(invocation_ref, invocation_ref),
#                         name=operation_names.get(invocation_ref, ""),
#                         response=_wrap_as_object(_read_attr(chunk, "content")),
#                     )))
#         if not pieces:
#             continue
#         if duty == "user" and turns and turns[-1].role == "user":
#             turns[-1].parts.extend(pieces)
#         else:
#             turns.append(types.Content(role=duty, parts=pieces))
#     return turns
#
#
# def _decode_gemini_reply(reply: types.GenerateContentResponse, engine: str) -> EngineReply:
#     """Translate a Gemini response into an Anthropic-shaped `EngineReply`.
#
#     Thought parts are dropped from the visible content (they stay in the kept
#     original turn). The text parts are joined into one text block; each
#     function call becomes a `tool_use` block. `stop_reason` is "tool_use" when
#     the model asked for tools, "end_turn" for a normal finish, "max_tokens"
#     when cut off, otherwise Gemini's finish reason in lower case.
#     """
#     pick = reply.candidates[0] if reply.candidates else None
#     source_turn = pick.content if pick is not None and pick.content else None
#
#     wordings: list[str] = []
#     operation_chunks: list[OperationCall] = []
#     for piece in (source_turn.parts or []) if source_turn is not None else []:
#         if piece.thought:
#             continue
#         if piece.function_call:
#             invocation = piece.function_call
#             operation_chunks.append(OperationCall(
#                 id=invocation.id or f"call_{uuid.uuid4().hex}",
#                 name=invocation.name,
#                 input=dict(invocation.args or {}),
#                 wire_id=invocation.id,
#             ))
#         elif piece.text:
#             wordings.append(piece.text)
#
#     chunks: list = [WordChunk(text="".join(wordings))] if wordings else []
#     chunks.extend(operation_chunks)
#
#     if operation_chunks:
#         halt_cause = "tool_use"
#     elif pick is None:
#         halt_cause = "blocked"
#     else:
#         cause = pick.finish_reason
#         ident = getattr(cause, "name", None) or (str(cause) if cause else "STOP")
#         halt_cause = {"STOP": "end_turn", "MAX_TOKENS": "max_tokens"}.get(ident, ident.lower())
#
#     header = reply.usage_metadata
#     instructions = (header.prompt_token_count or 0) + (header.tool_use_prompt_token_count or 0) if header else 0
#     stashed = (header.cached_content_token_count or 0) if header else 0
#     produced = ((header.candidates_token_count or 0) + (header.thoughts_token_count or 0)) if header else 0
#     consumption = TokenTally(
#         input_tokens=max(instructions - stashed, 0),
#         output_tokens=produced,
#         cache_read_input_tokens=stashed,
#     )
#     return EngineReply(
#         model=engine,
#         stop_reason=halt_cause,
#         content=ReplyChunks(chunks, source_turn),
#         usage=consumption,
#     )

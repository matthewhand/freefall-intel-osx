"""OpenAI-compatible LiteLLM via a private, per-request SSH forward."""

import asyncio
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path

import httpx

from ._http import LOCAL_TIMEOUT, sse_json
from .base import Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider


def destination() -> str:
    path = Path.home() / ".config/freefall/litellm-ssh"
    try:
        host = path.read_text().strip()
    except OSError as exc:
        raise ProviderError(f"Set the LiteLLM SSH destination in {path}") from exc
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", host):
        raise ProviderError(f"Expected one SSH host or user@host in {path}")
    return host


class LiteLLMProvider(OpenAICompatibleProvider):
    def payload(self, messages, images, max_tokens):
        # Glimmer's native parser can interpret Freefall's command grammar as
        # tool calls in the system role. Keep the whole planner turn together.
        if self.model == "muse-glimmer" and [m.role for m in messages] == ["system", "user"]:
            messages = [Message("user", messages[0].content + "\nTask: " + messages[1].content)]
        return super().payload(messages, images, max_tokens)

    async def events(self, **kwargs):
        # A Unix socket avoids opening a TCP listener and cannot accidentally
        # deliver a screenshot to a different service occupying a local port.
        host = destination()
        # Keep Unix socket paths short on macOS. Windows has no /tmp.
        with tempfile.TemporaryDirectory(prefix="ff-", dir="/tmp" if os.name == "posix" else None) as folder:
            sock = Path(folder) / "api"
            proc = await asyncio.create_subprocess_exec(
                "/usr/bin/ssh",
                "-NT",
                "-S",
                "none",
                "-oBatchMode=yes",
                "-oStrictHostKeyChecking=yes",
                "-oExitOnForwardFailure=yes",
                "-oConnectTimeout=8",
                "-oServerAliveInterval=15",
                "-L",
                f"{sock}:127.0.0.1:8000",
                host,
                stdin=asyncio.subprocess.DEVNULL,
            )
            try:
                for _ in range(200):
                    if proc.returncode is not None:
                        raise ProviderError("LiteLLM SSH failed. Check the SSH host and key access.")
                    if sock.is_socket():
                        break
                    await asyncio.sleep(0.05)
                else:
                    raise ProviderError("LiteLLM SSH connection timed out.")
                transport = httpx.AsyncHTTPTransport(uds=str(sock), trust_env=False)
                async with httpx.AsyncClient(transport=transport, trust_env=False, timeout=LOCAL_TIMEOUT) as client:
                    async for event in sse_json(http_client=client, **kwargs):
                        yield event
            finally:
                with suppress(ProcessLookupError):
                    proc.terminate()
                await proc.wait()


def create(model: str, config) -> LiteLLMProvider:
    effort = "low" if model == "muse-glimmer" else "none"
    return LiteLLMProvider(model, None, "http://127.0.0.1:8000/v1", vendor="litellm", reasoning_effort=effort)

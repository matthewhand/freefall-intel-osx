import asyncio
from pathlib import Path

import pytest

from freefall.config import Config
from freefall.providers import Message, ProviderError, get_provider
from freefall.providers.litellm_ssh import destination
from freefall.safety.egress import is_local


def test_litellm_is_remote_and_does_not_inherit_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "not-for-the-proxy")
    provider = get_provider("litellm:muse-glimmer")
    assert "authorization" not in provider.headers()
    assert not is_local("provider", provider.name, Config())
    assert provider.payload([Message("user", "test")], [], 100)["model"] == "muse-glimmer"


def test_litellm_requires_an_explicit_ssh_destination(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    with pytest.raises(ProviderError):
        destination()
    path = tmp_path / ".config/freefall/litellm-ssh"
    path.parent.mkdir(parents=True)
    path.write_text("-oProxyCommand=bad")
    with pytest.raises(ProviderError):
        destination()
    path.write_text("user@server\n")
    assert destination() == "user@server"


def test_failed_ssh_never_uses_http_fallback(monkeypatch):
    from freefall.providers import litellm_ssh

    class Failed:
        returncode = 255

        def terminate(self):
            pass

        async def wait(self):
            return self.returncode

    async def fail(*args, **kwargs):
        assert "-oStrictHostKeyChecking=yes" in args
        assert args[-1] == "server"
        return Failed()

    monkeypatch.setattr(litellm_ssh, "destination", lambda: "server")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail)

    async def run():
        provider = get_provider("litellm:test")
        await anext(provider.stream([Message("user", "test")]))

    with pytest.raises(ProviderError, match="SSH failed"):
        asyncio.run(run())


def test_glimmer_planner_turn_keeps_instructions_and_task():
    messages = [Message("system", "Planner instructions"), Message("user", "User task")]
    payload = get_provider("litellm:muse-glimmer").payload(messages, [], 600)
    assert payload["reasoning_effort"] == "low"
    assert payload["messages"] == [{"role": "user", "content": "Planner instructions\nTask: User task"}]
    other = get_provider("litellm:other").payload(messages, [], 600)
    assert [m["role"] for m in other["messages"]] == ["system", "user"]

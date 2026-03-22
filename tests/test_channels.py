from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent.main_agent import MainAgent
from channels.base import Channel
from channels.feishu import FeishuChannel
from channels.feishu import FeishuChannelConfig
from channels.message import ChannelMessage


class DummyChannel(Channel):
    def __init__(self, name: str = "dummy") -> None:
        self._name = name
        self.connected = False
        self.sent: list[ChannelMessage] = []

    @property
    def name(self) -> str:
        return self._name

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def send_message(self, message: ChannelMessage) -> dict[str, Any]:
        self.sent.append(message)
        return {"ok": True}

    def on_message(self, raw_message: dict[str, Any]) -> ChannelMessage:
        return ChannelMessage(channel=self.name, message_type="text", content=raw_message.get("content", ""))


class FakeFeishuBot:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def send_webhook_text(self, text: str) -> dict[str, Any]:
        self.calls.append(("webhook", (text,), {}))
        return {"code": 0}

    def send_app_text(self, receive_id: str, text: str, *, receive_id_type: str) -> dict[str, Any]:
        self.calls.append(("text", (receive_id, text), {"receive_id_type": receive_id_type}))
        return {"code": 0}

    def send_app_post(self, receive_id: str, post_content: dict[str, Any], *, receive_id_type: str) -> dict[str, Any]:
        self.calls.append(("post", (receive_id, post_content), {"receive_id_type": receive_id_type}))
        return {"code": 0}

    def send_app_card(self, receive_id: str, card_content: dict[str, Any], *, receive_id_type: str) -> dict[str, Any]:
        self.calls.append(("card", (receive_id, card_content), {"receive_id_type": receive_id_type}))
        return {"code": 0}


def test_channel_abstract_class_enforced() -> None:
    with pytest.raises(TypeError):
        Channel()  # type: ignore[abstract]


def test_feishu_channel_webhook_send_and_parse() -> None:
    config = FeishuChannelConfig(mode="webhook", webhook_url="https://example.com/hook")
    bot = FakeFeishuBot()
    channel = FeishuChannel(config=config, bot=bot)  # type: ignore[arg-type]

    channel.connect()
    result = channel.send_message(ChannelMessage(channel="feishu", content="hello"))

    assert result["code"] == 0
    assert bot.calls[0][0] == "webhook"
    assert bot.calls[0][1] == ("hello",)

    incoming = {
        "event": {
            "sender": {"sender_id": {"open_id": "ou_sender"}},
            "message": {
                "message_id": "om_1",
                "chat_id": "oc_1",
                "message_type": "text",
                "content": json.dumps({"text": "from feishu"}),
            },
        }
    }
    parsed = channel.on_message(incoming)
    assert parsed.sender_id == "ou_sender"
    assert parsed.content == "from feishu"
    assert parsed.metadata["message_id"] == "om_1"


def test_feishu_channel_app_send_types() -> None:
    config = FeishuChannelConfig(
        mode="app",
        app_id="cli_xxx",
        app_secret="sec",
        default_receive_id="ou_default",
    )
    bot = FakeFeishuBot()
    channel = FeishuChannel(config=config, bot=bot)  # type: ignore[arg-type]
    channel.connect()

    channel.send_message(ChannelMessage(channel="feishu", content="text", message_type="text"))
    channel.send_message(ChannelMessage(channel="feishu", content={"zh_cn": {}}, message_type="post"))
    channel.send_message(ChannelMessage(channel="feishu", content={"elements": []}, message_type="card"))

    assert [name for name, _, _ in bot.calls] == ["text", "post", "card"]


def test_main_agent_channel_hotplug_and_handlers() -> None:
    agent = MainAgent()
    channel = DummyChannel(name="ch1")
    seen: list[ChannelMessage] = []

    agent.add_channel(channel)
    agent.register_message_handler(lambda msg: seen.append(msg))

    agent.connect_channel("ch1")
    response = agent.send_message("ch1", ChannelMessage(channel="ch1", content="outgoing"))
    incoming = agent.receive_message("ch1", {"content": "incoming"})
    removed = agent.remove_channel("ch1")

    assert channel.connected is False
    assert response == {"ok": True}
    assert incoming.content == "incoming"
    assert len(seen) == 1
    assert removed is channel


def test_main_agent_loads_from_config_file(tmp_path: Path) -> None:
    payload = {
        "channels": [
            {
                "type": "feishu",
                "name": "my_feishu",
                "enabled": True,
                "mode": "webhook",
                "webhook_url": "https://example.com/hook",
            }
        ]
    }
    path = tmp_path / "channels.yaml"
    path.write_text(json.dumps(payload), encoding="utf-8")

    agent = MainAgent.from_config_file(path)

    assert "my_feishu" in agent.channels
    assert isinstance(agent.channels["my_feishu"], FeishuChannel)


def test_main_agent_loads_from_json5_object_channels_config(tmp_path: Path) -> None:
    config_text = """
    {
      channels: {
        feishu: {
          enabled: true,
          bot: {
            app_id: 'cli_xxx',
            app_secret: 'sec_xxx',
            verification_token: 'token_xxx',
          },
          webhook: {
            url: 'https://example.com/hook',
          },
        },
      },
    }
    """
    path = tmp_path / "config.json"
    path.write_text(config_text, encoding="utf-8")

    agent = MainAgent.from_config_file(path)

    assert "feishu" in agent.channels
    assert isinstance(agent.channels["feishu"], FeishuChannel)

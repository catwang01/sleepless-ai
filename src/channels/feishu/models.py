from __future__ import annotations

import json
from typing import Any
from typing import Literal

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field


class WebhookTextContent(BaseModel):
    text: str


class WebhookTextMessage(BaseModel):
    msg_type: Literal["text"] = "text"
    content: WebhookTextContent


class AppTextContent(BaseModel):
    text: str


class AppPostContent(BaseModel):
    zh_cn: dict[str, Any] | None = None
    en_us: dict[str, Any] | None = None


class AppCardContent(BaseModel):
    model_config = ConfigDict(extra="allow")


class AppMessage(BaseModel):
    receive_id: str
    msg_type: Literal["text", "post", "interactive"]
    content: dict[str, Any]

    def to_payload(self) -> dict[str, str]:
        return {
            "receive_id": self.receive_id,
            "msg_type": self.msg_type,
            "content": json.dumps(self.content, ensure_ascii=False),
        }


class TokenResponse(BaseModel):
    code: int = Field(default=0)
    msg: str = Field(default="")
    tenant_access_token: str
    expire: int


from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlparse

import requests

from channels.feishu.models import TokenResponse


class FeishuClientError(RuntimeError):
    pass


RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
HTTP_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})


class FeishuClient:
    def __init__(
        self,
        *,
        base_url: str = "https://open.feishu.cn",
        timeout: float = 10.0,
        max_retries: int = 3,
        retry_backoff: float = 0.5,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.session = session or requests.Session()

        self._tenant_access_token: str | None = None
        self._token_expires_at: float = 0.0

    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        normalized_method = (method or "").strip().upper()
        if normalized_method not in HTTP_METHODS:
            raise FeishuClientError(f"unsupported HTTP method: {method}")
        request_url = (url or "").strip()
        parsed = urlparse(request_url)
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            raise FeishuClientError("url must be an absolute http(s) URL")

        attempt = 0
        last_error: Exception | None = None

        while attempt < self.max_retries:
            attempt += 1
            try:
                response = self.session.request(
                    method=normalized_method,
                    url=request_url,
                    headers=headers,
                    json=json_body,
                    params=params,
                    timeout=self.timeout,
                )

                if response.status_code in RETRYABLE_STATUS_CODES:
                    if attempt >= self.max_retries:
                        raise FeishuClientError(
                            f"request failed after retries: HTTP {response.status_code}, body={response.text}"
                        )
                    self._sleep_before_retry(attempt)
                    continue

                response.raise_for_status()
                data = response.json()
                if isinstance(data, dict) and data.get("code", 0) not in {0, None}:
                    raise FeishuClientError(f"feishu api error: code={data.get('code')} msg={data.get('msg', '')}")
                return data
            except requests.RequestException as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    raise FeishuClientError(f"request failed after retries: {exc}") from exc
                self._sleep_before_retry(attempt)

        raise FeishuClientError(f"request failed after retries: {last_error}")

    def get_tenant_access_token(self, app_id: str, app_secret: str) -> str:
        now = time.time()
        if self._tenant_access_token and now < self._token_expires_at:
            return self._tenant_access_token

        token_url = f"{self.base_url}/open-apis/auth/v3/tenant_access_token/internal"
        payload = {"app_id": app_id, "app_secret": app_secret}
        data = self.request_json("POST", token_url, json_body=payload)
        response = TokenResponse.model_validate(data)

        if response.code != 0:
            raise FeishuClientError(f"failed to get tenant_access_token: {response.code} {response.msg}")

        self._tenant_access_token = response.tenant_access_token
        self._token_expires_at = now + max(response.expire - 30, 1)
        return response.tenant_access_token

    def _sleep_before_retry(self, attempt: int) -> None:
        time.sleep(self.retry_backoff * attempt)

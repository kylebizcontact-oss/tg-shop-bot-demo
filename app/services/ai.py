"""AI 客服：Anthropic / OpenAI 兩種 provider，依 .env 決定。沒有金鑰就不啟用，絕不用假回答代替。"""
from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)

HANDOFF = "[HANDOFF]"


class AIError(Exception):
    pass


class AIProvider:
    def __init__(self, provider: str, api_key: str, model: str, timeout: float = 30.0):
        self.provider = provider
        self.model = model
        self._key = api_key
        self._client = httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        await self._client.aclose()

    async def answer(self, system: str, question: str) -> str:
        try:
            if self.provider == "anthropic":
                r = await self._client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": self._key, "anthropic-version": "2023-06-01",
                             "content-type": "application/json"},
                    json={"model": self.model, "max_tokens": 500, "system": system,
                          "messages": [{"role": "user", "content": question}]},
                )
                r.raise_for_status()
                data = r.json()
                return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
            r = await self._client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self._key}"},
                json={"model": self.model, "max_completion_tokens": 500,
                      "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}]},
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()
        except httpx.HTTPStatusError as e:
            log.warning("AI API 錯誤：HTTP %s", e.response.status_code)
            raise AIError(f"HTTP {e.response.status_code}") from e
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            log.warning("AI API 失敗：%s", type(e).__name__)
            raise AIError(type(e).__name__) from e


def build_system_prompt(persona: str, shop_name: str, intro: str, hours: str, products: list[tuple[str, str, str]],
                        faqs: list[tuple[str, str]], how_to_order: str, shipping: str) -> str:
    prod = "\n".join(f"- {n}：NT${p}（{d}）" for n, p, d in products)
    faq = "\n".join(f"- 問：{q}\n  答：{a}" for q, a in faqs)
    return (
        f"{persona}\n\n"
        f"店名：{shop_name}\n簡介：{intro}\n營業時間：{hours}\n運費：{shipping}\n"
        f"怎麼下單：\n{how_to_order}\n商品與價格：\n{prod}\n常見問題：\n{faq}\n\n"
        "規則：\n"
        "1. 只能根據上面的店家資料回答，不要編造資料裡沒有的價格、庫存、優惠或承諾。\n"
        "2. 回答控制在 3 句以內，親切、直接。\n"
        f"3. 如果資料裡找不到答案、客人要客訴、要退款、或要求找真人，只回覆 {HANDOFF} 這個字串，不要加任何其他字。\n"
        "4. 不要提到你是哪一家公司的 AI 模型。"
    )

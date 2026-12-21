from openai import OpenAI

from ..ports import LanguageModel


class GatewayLanguageModel(LanguageModel):
    """LanguageModel sobre o AI Gateway, no formato Chat Completions.

    Sem retries no cliente: retry e fallback são do gateway, e retries em dois
    lugares se multiplicam.
    """

    def __init__(self, base_url: str, api_key: str, timeout_s: float, max_output_tokens: int):
        self._client = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout_s, max_retries=0)
        self._max_output_tokens = max_output_tokens

    def complete(self, capability: str, task: str, content: str) -> str:
        response = self._client.chat.completions.create(
            model=capability,
            max_tokens=self._max_output_tokens,
            messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
        )
        return response.choices[0].message.content

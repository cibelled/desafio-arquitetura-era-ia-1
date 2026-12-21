from collections.abc import Mapping

import openai
from openai import OpenAI

from ..ports import LanguageModel, ModelUnavailableError


class GatewayLanguageModel(LanguageModel):
    """LanguageModel sobre o AI Gateway, no formato Chat Completions.

    Sem retries no cliente: retry e fallback são do gateway, e retries em dois
    lugares se multiplicam. O timeout é por capacidade e precisa ser maior que o
    pior caso do gateway para ela (tentativas e fallbacks), senão a aplicação
    desiste enquanto o gateway ainda está trabalhando.
    """

    def __init__(self, base_url: str, api_key: str, timeouts_s: Mapping[str, float], max_output_tokens: int):
        self._client = OpenAI(base_url=base_url, api_key=api_key, max_retries=0)
        self._timeouts_s = dict(timeouts_s)
        self._max_output_tokens = max_output_tokens

    def complete(self, capability: str, task: str, content: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=capability,
                max_tokens=self._max_output_tokens,
                messages=[{"role": "user", "content": f"TASK: {task}\n{content}"}],
                timeout=self._timeouts_s[capability],
            )
        except openai.APITimeoutError as error:
            raise ModelUnavailableError("O serviço de IA não respondeu a tempo") from error
        except openai.APIStatusError as error:
            raise ModelUnavailableError(_detail(error)) from error
        except openai.APIConnectionError as error:
            raise ModelUnavailableError("Serviço de IA indisponível no momento") from error
        return response.choices[0].message.content


def _detail(error: openai.APIStatusError) -> str:
    # O LiteLLM recusa orçamento estourado com 429 e type "budget_exceeded"
    # (não 400), então o tipo vem antes do status.
    body = error.body if isinstance(error.body, dict) else {}
    if body.get("type") == "budget_exceeded":
        return "Orçamento do serviço de IA esgotado"
    if error.status_code == 429:
        return "Limite de requisições ao serviço de IA atingido; tente novamente em instantes"
    return "Serviço de IA indisponível no momento"

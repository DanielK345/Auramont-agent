from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from backend.core.llm_router import llm_status

router = APIRouter(prefix="/llm", tags=["LLM"])


class LLMProviderStatus(BaseModel):
    provider: Literal["openai", "gemini", "deepseek"]
    model: str
    state: Literal["closed", "open", "half_open"]
    available: bool


class LLMActiveModel(BaseModel):
    provider: Literal["openai", "gemini", "deepseek"]
    model: str


class LLMStatusResponse(BaseModel):
    available: bool
    active: LLMActiveModel | None
    providers: list[LLMProviderStatus]


@router.get("/status", response_model=LLMStatusResponse)
def get_llm_status() -> LLMStatusResponse:
    """Which LLM would answer the next request, and whether any can.

    Public on purpose: the status light is shown to every visitor, and the response carries
    only provider and model names plus breaker state - no keys, URLs or error text. It reads
    in-process breaker state and never calls a provider, so polling it costs nothing.
    """
    return LLMStatusResponse(**llm_status())

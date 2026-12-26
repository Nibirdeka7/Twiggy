"""AWS Bedrock ChatBedrockConverse LLM factory."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from botocore.config import Config
from langchain_aws import ChatBedrockConverse

from app.core.config import get_settings


@lru_cache(maxsize=1)
def create_llm() -> ChatBedrockConverse:
    """Return a singleton ChatBedrockConverse instance (reuses botocore client & models)."""
    settings = get_settings()
    if not settings.bedrock_model_id or not settings.aws_region:
        raise RuntimeError(
            "BEDROCK_MODEL_ID and AWS_REGION must be configured in .env."
        )

    boto_config = Config(
        connect_timeout=5,
        read_timeout=45,
        retries={"max_attempts": 8, "mode": "adaptive"},
    )
    kwargs: dict[str, Any] = {
        "model": settings.bedrock_model_id,
        "region_name": settings.aws_region,
        "temperature": 0.2,
        "max_tokens": 1024,
        "config": boto_config,
    }
    if settings.aws_access_key_id and settings.aws_secret_access_key:
        kwargs["aws_access_key_id"] = settings.aws_access_key_id
        kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
        if settings.aws_session_token:
            kwargs["aws_session_token"] = settings.aws_session_token
    elif settings.aws_profile:
        kwargs["credentials_profile_name"] = settings.aws_profile

    return ChatBedrockConverse(**kwargs)


def clear_llm_cache() -> None:
    """Clear cached Bedrock LLM singleton (useful for tests or credential rotation)."""
    create_llm.cache_clear()

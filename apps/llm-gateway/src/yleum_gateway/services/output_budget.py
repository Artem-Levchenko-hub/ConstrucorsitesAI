"""Omission delegates output policy; it does not claim an unlimited response."""

SOL_MODEL = "gpt-6.2-sol"
SOL_LATEST_MODEL = "openai/gpt-sol-latest"
ASTRA_MODEL = "openai/gpt-6.3-astra"


def is_openai_reasoning_model(model: str) -> bool:
    return model == SOL_LATEST_MODEL or model.removeprefix("openai/") in {
        SOL_MODEL, ASTRA_MODEL.removeprefix("openai/"),
    }


def uses_response_budget(model: str, max_tokens: int | None) -> bool:
    """Bound long designer calls by the caller's deadline even with an explicit token cap."""
    return model in {SOL_LATEST_MODEL, ASTRA_MODEL} or uses_provider_output_default(model, max_tokens)


def same_model_selection(requested: str, actual: str) -> bool:
    return requested == actual or (requested == SOL_LATEST_MODEL and actual == SOL_MODEL)


def disallowed_model_change(requested: str, actual: str) -> bool:
    return not same_model_selection(requested, actual) and (
        is_openai_reasoning_model(requested) or is_openai_reasoning_model(actual)
    )


def uses_provider_output_default(model: str, max_tokens: int | None) -> bool:
    return max_tokens is None and (
        is_openai_reasoning_model(model) or model in {"claude-sonnet-5.5", "anthropic/claude-sonnet-5.5"}
    )


def output_tokens(model: str, max_tokens: int | None, *, fallback: int) -> int | None:
    if uses_provider_output_default(model, max_tokens):
        return None
    return fallback if max_tokens is None else max_tokens

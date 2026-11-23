# agent/errors/exceptions.py

"""Custom exception definitions."""


class AgentError(Exception):
    """Base exception for Agent Layer."""
    pass


class LLMError(AgentError):
    """Raised when LLM invocation fails."""
    pass


class LLMRequestTooLarge(LLMError):
    """The provider rejected the request size before generation."""


class LLMRateLimitError(LLMError):
    """The provider rejected the request before generation."""

    def __init__(self, retry_after: float | None):
        super().__init__("LLM API returned status 429")
        self.retry_after = retry_after


class LLMToolCallValidationError(LLMError):
    """The provider rejected a generated tool call before executing any tool."""


class BudgetExceeded(RuntimeError):
    """The request has no allowance for another operation or release."""


from dataclasses import dataclass


class ProviderError(Exception):
    def __init__(self, message, code="provider_error"):
        super().__init__(message)
        self.code = code


class ProviderTimeout(ProviderError):
    def __init__(self, message="Music provider timed out."):
        super().__init__(message, code="provider_timeout")


@dataclass
class ProviderResult:
    audio: bytes
    format: str
    duration_sec: float
    model: str


class Provider:
    name = "base"
    model = "unknown"
    licenses = set()

    def generate(
        self,
        prompt,
        duration_sec,
        instrumental=False,
        timeout=120
    ):
        raise NotImplementedError

class ProviderSubmissionUnknown(ProviderError):
    def __init__(self, message="Provider submission outcome is unknown."):
        super().__init__(message, code="provider_submission_unknown")

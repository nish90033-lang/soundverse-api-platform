
import wave
import io

from app.providers.mock import MockProvider
from app.providers.base import ProviderError, ProviderTimeout


def check_generation():
    provider = MockProvider(latency=0)

    result = provider.generate(
        "A relaxing instrumental track",
        3,
        instrumental=True
    )

    assert isinstance(result.audio, bytes)
    assert result.format == "wav"
    assert result.duration_sec == 3
    assert result.model == "mock-sine-v1"

    with wave.open(io.BytesIO(result.audio), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 22050

    print("Mock audio generation: PASSED")


def check_failure():
    provider = MockProvider(latency=0)

    try:
        provider.generate("[mock:fail]", 3)
    except ProviderError:
        print("Mock failure simulation: PASSED")
    else:
        raise AssertionError("Expected provider failure")


def check_timeout():
    provider = MockProvider(latency=0)

    try:
        provider.generate("[mock:hang_primary]", 3, timeout=0.1)
    except ProviderTimeout:
        print("Mock timeout simulation: PASSED")
    else:
        raise AssertionError("Expected provider timeout")


if __name__ == "__main__":
    check_generation()
    check_failure()
    check_timeout()


import io
import math
import os
import re
import time
import wave
from array import array

from app.providers.base import (
    Provider,
    ProviderResult,
    ProviderError,
    ProviderTimeout
)


class MockProvider(Provider):
    name = "mock"
    model = "mock-sine-v1"
    licenses = {"royalty_free", "sync", "full_ownership"}

    def __init__(self, name="mock", latency=None):
        self.name = name
        self.latency = (
            float(os.getenv("MOCK_LATENCY_SECONDS", "0.2"))
            if latency is None
            else float(latency)
        )

    def generate(
        self,
        prompt,
        duration_sec,
        instrumental=False,
        timeout=120
    ):
        sleep_match = re.search(r"\[mock:sleep=(\d+(?:\.\d+)?)\]", prompt)
        delay = float(sleep_match.group(1)) if sleep_match else self.latency

        if "[mock:fail]" in prompt:
            raise ProviderError("Simulated mock provider failure.")

        if "[mock:fail_primary]" in prompt and self.name == "mock":
            raise ProviderError("Simulated primary provider failure.")

        if "[mock:hang_primary]" in prompt and self.name == "mock":
            delay = timeout + 1

        if delay > timeout:
            time.sleep(timeout)
            raise ProviderTimeout()

        time.sleep(delay)

        sample_rate = 22050
        output_duration = min(duration_sec, 3)
        sample_count = int(sample_rate * output_duration)

        samples = array("h")

        for i in range(sample_count):
            t = i / sample_rate
            envelope = min(1.0, t * 4, (output_duration - t) * 4)
            value = int(
                10000
                * envelope
                * math.sin(2 * math.pi * 440 * t)
            )
            samples.append(value)

        if samples.itemsize != 2:
            raise RuntimeError("Unsupported audio sample size.")

        audio_buffer = io.BytesIO()

        with wave.open(audio_buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(samples.tobytes())

        return ProviderResult(
            audio=audio_buffer.getvalue(),
            format="wav",
            duration_sec=output_duration,
            model=self.model
        )

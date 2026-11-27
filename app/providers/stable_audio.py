
import time

import requests

from app.config import settings
from app.providers.base import (
    Provider,
    ProviderError,
    ProviderTimeout,
    ProviderSubmissionUnknown,
    ProviderResult,
)


class StableAudioProvider(Provider):
    name = "stable_audio"
    model = "stable-audio-3"
    licenses = {"royalty_free"}

    BASE_URL = "https://api.stability.ai"
    SUBMIT_URL = f"{BASE_URL}/v2beta/audio/stable-audio/text-to-audio"

    def __init__(self):
        self.api_key = settings.stable_audio_api_key

        if not self.api_key:
            raise ProviderError(
                "Stable Audio API key is not configured.",
                code="provider_not_configured",
            )

    def generate(
        self,
        prompt,
        duration_sec,
        instrumental=False,
        timeout=120,
    ):
        if not instrumental:
            raise ProviderError(
                "Stable Audio 3 currently supports instrumental generation only.",
                code="unsupported_generation_mode",
            )

        if not 1 <= duration_sec <= 380:
            raise ProviderError(
                "Stable Audio duration must be between 1 and 380 seconds.",
                code="invalid_duration",
            )

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }

        data = {
            "model": self.model,
            "prompt": prompt,
            "duration": duration_sec,
            "output_format": "mp3",
        }

        start_time = time.monotonic()

        # Submit exactly once. If the response is lost, we cannot safely
        # assume that the provider did not accept and start the generation.
        try:
            response = requests.post(
                self.SUBMIT_URL,
                headers=headers,
                data=data,
                files={"none": ""},
                timeout=min(timeout, 60),
            )
        except requests.RequestException as exc:
            raise ProviderSubmissionUnknown(
                "Stable Audio submission outcome is unknown. "
                "The request may have been accepted; automatic provider "
                "failover is unsafe."
            ) from exc

        if response.status_code >= 500:
            raise ProviderSubmissionUnknown(
                f"Stable Audio returned HTTP {response.status_code} "
                "during submission. The generation outcome is unknown."
            )

        if response.status_code not in (200, 202):
            self._raise_api_error(response)

        try:
            generation_id = response.json().get("id")
        except (ValueError, AttributeError) as exc:
            raise ProviderSubmissionUnknown(
                "Stable Audio may have accepted the request, but its "
                "generation ID could not be read."
            ) from exc

        if not generation_id:
            raise ProviderSubmissionUnknown(
                "Stable Audio may have accepted the request but did not "
                "return a generation ID."
            )

        result_url = (
            f"{self.BASE_URL}/v2beta/audio/results/{generation_id}"
        )

        # From this point onward, the provider has acknowledged the job.
        # Never submit it to another provider if polling fails.
        while True:
            elapsed = time.monotonic() - start_time
            remaining = timeout - elapsed

            if remaining <= 0:
                raise ProviderSubmissionUnknown(
                    "Stable Audio accepted the generation, but its result "
                    "was not retrieved before the timeout."
                )

            time.sleep(min(10, remaining))

            try:
                result = requests.get(
                    result_url,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Accept": "audio/*",
                    },
                    timeout=min(30, max(1, remaining)),
                )
            except requests.RequestException as exc:
                raise ProviderSubmissionUnknown(
                    "Stable Audio accepted the generation, but polling "
                    "failed. The generation outcome is unknown."
                ) from exc

            if result.status_code == 202:
                continue

            if result.status_code == 200:
                content_type = result.headers.get(
                    "Content-Type", "audio/mpeg"
                )

                if not result.content:
                    raise ProviderSubmissionUnknown(
                        "Stable Audio completed the request but returned "
                        "an empty audio response."
                    )

                audio_format = (
                    "wav" if "wav" in content_type.lower() else "mp3"
                )

                return ProviderResult(
                    audio=result.content,
                    format=audio_format,
                    duration_sec=float(duration_sec),
                    model=self.model,
                )

            raise ProviderSubmissionUnknown(
                f"Stable Audio accepted the generation, but result "
                f"polling returned HTTP {result.status_code}. "
                "The generation outcome is unknown."
            )

    @staticmethod
    def _raise_api_error(response):
        status = response.status_code

        try:
            body = response.json()
            message = str(
                body.get("errors", body.get("message", "Unknown error"))
            )
        except ValueError:
            message = response.text[:500]

        if status == 401:
            code = "provider_authentication_failed"
        elif status == 402:
            code = "provider_insufficient_credits"
        elif status == 403:
            code = "provider_content_filtered"
        elif status == 429:
            code = "provider_rate_limited"
        elif status >= 500:
            code = "provider_server_error"
        else:
            code = "provider_request_failed"

        raise ProviderError(
            f"Stable Audio API error ({status}): {message}",
            code=code,
        )

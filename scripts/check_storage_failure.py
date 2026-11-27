
from unittest.mock import patch, MagicMock

from app.providers.base import ProviderResult
from app.services.worker import process_job


job = {
    "id": "test-storage-failure",
    "worker_id": "test-worker",
    "mode": "live",
    "license": "royalty_free",
    "prompt": "Test instrumental",
    "duration_sec": 30,
    "instrumental": True,
}

provider = MagicMock()
provider.generate.return_value = ProviderResult(
    audio=b"fake-audio",
    format="mp3",
    duration_sec=30,
    model="stable-audio-3",
)

storage = MagicMock()
storage.save.side_effect = OSError("Simulated storage failure")

with (
    patch("app.services.worker.providers_for", return_value=[provider]),
    patch("app.services.worker.get_storage", return_value=storage),
    patch("app.services.worker.mark_manual_review") as mark_review,
    patch("app.services.worker.refund_generation") as refund,
    patch("app.services.worker.lease_heartbeat"),
):
    process_job(job)

    provider.generate.assert_called_once()
    mark_review.assert_called_once()
    refund.assert_not_called()

print("PASS: storage failure does not trigger provider retry")
print("PASS: storage failure does not trigger automatic refund")

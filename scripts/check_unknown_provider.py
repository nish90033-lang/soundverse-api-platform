
from unittest.mock import patch, MagicMock

from app.providers.base import ProviderSubmissionUnknown
from app.services.worker import process_job


job = {
    "id": "test-unknown-provider",
    "worker_id": "test-worker",
    "mode": "live",
    "license": "royalty_free",
    "prompt": "Test instrumental",
    "duration_sec": 30,
    "instrumental": True,
}

mock_provider = MagicMock()
mock_provider.generate.side_effect = ProviderSubmissionUnknown(
    "Simulated unknown submission outcome"
)

with (
    patch("app.services.worker.providers_for", return_value=[mock_provider]),
    patch("app.services.worker.mark_manual_review") as mark_review,
    patch("app.services.worker.refund_generation") as refund,
    patch("app.services.worker.lease_heartbeat"),
):
    process_job(job)

    mock_provider.generate.assert_called_once()
    mark_review.assert_called_once()
    refund.assert_not_called()

print("PASS: uncertain submission does not trigger provider retry")
print("PASS: uncertain submission does not trigger automatic refund")

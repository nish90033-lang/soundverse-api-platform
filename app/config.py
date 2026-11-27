
import os


class Settings:
    def __init__(self):
        self.database_url = os.environ.get(
            "DATABASE_URL",
            "postgresql://postgres:NiKh4life!@localhost:5432/soundverse"
        )

        self.storage_backend = os.environ.get("STORAGE_BACKEND", "local")
        self.storage_dir = os.environ.get("STORAGE_DIR", "storage")

        # S3-compatible storage configuration
        self.s3_endpoint_url = os.environ.get("S3_ENDPOINT_URL", "")
        self.s3_bucket = os.environ.get("S3_BUCKET", "soundverse-audio")
        self.s3_access_key = os.environ.get("S3_ACCESS_KEY", "")
        self.s3_secret_key = os.environ.get("S3_SECRET_KEY", "")
        self.s3_region = os.environ.get("S3_REGION", "us-east-1")

        self.url_signing_secret = os.environ.get(
            "URL_SIGNING_SECRET", "local-development-secret"
        )
        self.public_base_url = os.environ.get(
            "PUBLIC_BASE_URL", "http://localhost:8000"
        )
        self.provider_chain = [
            p.strip()
            for p in os.environ.get(
                "PROVIDER_CHAIN", "mock,mock_backup"
            ).split(",")
            if p.strip()
        ]
        self.allow_mock_live = (
            os.environ.get("ALLOW_MOCK_LIVE", "false").lower() == "true"
        )
        self.stable_audio_api_key = os.environ.get(
            "STABLE_AUDIO_API_KEY", ""
        )
        self.elevenlabs_api_key = os.environ.get("ELEVENLABS_API_KEY", "")
        self.elevenlabs_licenses = [
            p.strip()
            for p in os.environ.get("ELEVENLABS_LICENSES", "royalty_free").split(",")
            if p.strip()
        ]
        self.admin_token = os.environ.get("ADMIN_TOKEN", "dev")
        self.dev_mode = os.environ.get("DEV_MODE", "true").lower() == "true"
        self.encryption_key = os.environ.get("ENCRYPTION_KEY", "")
        self.lease_seconds = int(os.environ.get("LEASE_SECONDS", "30"))
        self.worker_threads = int(os.environ.get("WORKER_THREADS", "4"))
        self.provider_timeout = int(os.environ.get("PROVIDER_TIMEOUT", "60"))
        self.max_attempts = int(os.environ.get("MAX_ATTEMPTS", "3"))
        self.webhook_allow_loopback = (
            os.environ.get("WEBHOOK_ALLOW_LOOPBACK", "false").lower() == "true"
        )
        self.webhook_allow_http = (
            os.environ.get("WEBHOOK_ALLOW_HTTP", "false").lower() == "true"
        )
        self.webhook_backoff_scale = float(
            os.environ.get("WEBHOOK_BACKOFF_SCALE", "1")
        )


settings = Settings()

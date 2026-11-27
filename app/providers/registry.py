
from app.config import settings
from app.providers.mock import MockProvider


class BackupMockProvider(MockProvider):
    name = "mock_backup"
    model = "mock-backup-sine-v1"
    licenses = {"royalty_free", "sync"}

    def __init__(self):
        super().__init__(name="mock_backup")


def build_provider(name):
    if name == "mock":
        return MockProvider(name="mock")

    if name == "mock_backup":
        return BackupMockProvider()

    if name == "elevenlabs":
        from app.providers.elevenlabs import ElevenLabsProvider
        return ElevenLabsProvider()

    if name == "stable_audio":
        from app.providers.stable_audio import StableAudioProvider
        return StableAudioProvider()

    raise ValueError(f"Unknown provider: {name}")


def providers_for(mode, license):
    if mode == "test":
        names = ["mock", "mock_backup"]
    elif mode == "live":
        names = settings.provider_chain

        if not settings.allow_mock_live:
            names = [name for name in names if not name.startswith("mock")]
    else:
        raise ValueError("Invalid generation mode")

    providers = []

    for name in names:
        provider = build_provider(name)

        if license not in provider.licenses:
            continue

        if name == "elevenlabs" and license not in settings.elevenlabs_licenses:
            continue

        providers.append(provider)

    return providers

import time

from app.services.storage import LocalStorage


def main():
    storage = LocalStorage()

    content = b"soundverse-storage-test"
    key = storage.save(content, "wav")

    url = storage.signed_url(key)
    assert "/files/" in url

    expires = int(time.time()) + 60
    signature = storage.sign(key, expires)

    downloaded = storage.read(key, expires, signature)
    assert downloaded == content

    assert not storage.verify(key, expires, "invalid")
    assert not storage.verify(key, int(time.time()) - 10, signature)

    print("Local file storage: PASSED")
    print("Signed URL verification: PASSED")
    print("Expired URL rejection: PASSED")


if __name__ == "__main__":
    main()
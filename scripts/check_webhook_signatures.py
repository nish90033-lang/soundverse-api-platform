
import time

from app.security import sign_webhook, verify_webhook


secret = "whsec_test_secret_123"
body = b'{"id":"evt_test","type":"generation.succeeded"}'

timestamp = int(time.time())
signature = sign_webhook(secret, body, timestamp)

assert verify_webhook(secret, body, signature)
print("Valid signature verification: PASSED")

assert not verify_webhook(
    "whsec_wrong_secret",
    body,
    signature
)
print("Wrong secret rejection: PASSED")

assert not verify_webhook(
    secret,
    b'{"id":"evt_modified"}',
    signature
)
print("Modified payload rejection: PASSED")

expired_signature = sign_webhook(
    secret,
    body,
    timestamp - 600
)

assert not verify_webhook(
    secret,
    body,
    expired_signature,
    tolerance=300
)
print("Expired timestamp rejection: PASSED")

assert not verify_webhook(
    secret,
    body,
    "invalid-signature"
)
print("Malformed signature rejection: PASSED")

print("Webhook signature tests: PASSED")


import os
import json
import hashlib
import secrets
from cryptography.fernet import Fernet

KEY_FILE = os.path.join(
    os.path.dirname(__file__),
    "ballot_encryption.key"
)


def get_encryption_key():
    if not os.path.exists(KEY_FILE):
        key = Fernet.generate_key()

        with open(KEY_FILE, "wb") as file:
            file.write(key)

    with open(KEY_FILE, "rb") as file:
        return file.read()


FERNET = Fernet(get_encryption_key())


def encrypt_ballot(election_id, candidate_id):
    ballot = {
        "election_id": int(election_id),
        "candidate_id": int(candidate_id),
        "nonce": secrets.token_hex(32)
    }

    ballot_json = json.dumps(
        ballot,
        sort_keys=True
    ).encode()

    encrypted_ballot = FERNET.encrypt(ballot_json)

    commitment = hashlib.sha256(
        encrypted_ballot
    ).hexdigest()

    return encrypted_ballot, commitment

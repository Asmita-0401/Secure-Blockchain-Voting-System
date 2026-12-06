
import os
import hmac
import hashlib
from pathlib import Path

from blockchain import w3, contract, ADMIN_ACCOUNT
from blockchain.encryption import encrypt_ballot


BASE_DIR = Path(__file__).resolve().parent
NULLIFIER_KEY_FILE = BASE_DIR / "voter_nullifier.key"


def get_nullifier_key():
    """Load or generate the persistent nullifier secret."""

    if not NULLIFIER_KEY_FILE.exists():
        key = os.urandom(32)

        with open(NULLIFIER_KEY_FILE, "xb") as file:
            file.write(key)

    return NULLIFIER_KEY_FILE.read_bytes()


def generate_voter_nullifier(election_id, voter_id):
    """Generate a deterministic, election-specific nullifier."""

    key = get_nullifier_key()

    message = f"{int(election_id)}:{int(voter_id)}".encode()

    return hmac.new(
        key,
        message,
        hashlib.sha256
    ).digest()


def submit_vote(election_id, candidate_id, voter_id):

    election_id = int(election_id)
    candidate_id = int(candidate_id)
    voter_id = int(voter_id)

    if not w3.is_connected():
        raise ConnectionError("Ganache is not connected.")

    # Verify the blockchain election.
    election = contract.functions.elections(
        election_id
    ).call()

    if not election[1]:
        raise ValueError("Election is not active on blockchain.")

    # Verify the candidate exists.
    candidates = contract.functions.getCandidates(
        election_id
    ).call()

    valid_ids = [int(candidate[0]) for candidate in candidates]

    if candidate_id not in valid_ids:
        raise ValueError("Invalid blockchain candidate ID.")

    # Generate persistent voter nullifier.
    nullifier = generate_voter_nullifier(
        election_id,
        voter_id
    )

    # Check duplicate submission on blockchain.
    already_voted = contract.functions.hasSubmitted(
        election_id,
        nullifier
    ).call()

    if already_voted:
        raise ValueError("Voter has already voted in this election.")

    # Encrypt ballot using existing encryption module.
    encrypted_ballot, commitment = encrypt_ballot(
        election_id,
        candidate_id
    )

    commitment_bytes = bytes.fromhex(commitment)

    # Submit encrypted ballot commitment.
    transaction = contract.functions.submitEncryptedBallot(
        election_id,
        nullifier,
        commitment_bytes
    ).transact({
        "from": ADMIN_ACCOUNT,
        "gas": 500000
    })

    # Wait for blockchain confirmation.
    receipt = w3.eth.wait_for_transaction_receipt(
        transaction,
        timeout=120
    )

    if receipt.status != 1:
        raise RuntimeError("Blockchain transaction failed.")

    return {
        "commitment": commitment,
        "encrypted_ballot": encrypted_ballot.decode("utf-8"),
        "transaction_hash": receipt.transactionHash.hex(),
        "block_number": receipt.blockNumber
    }

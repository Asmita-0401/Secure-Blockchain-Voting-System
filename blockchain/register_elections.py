
from blockchain import w3, contract, ADMIN_ACCOUNT


def send_transaction(function):

    tx_hash = function.transact({
        "from": ADMIN_ACCOUNT,
        "gas": 3000000
    })

    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)

    if receipt.status != 1:
        raise Exception("Transaction failed!")

    print("Transaction successful!")
    print("Hash:", tx_hash.hex())

    return receipt


def register_election(name, candidate_names):

    print("\nCreating election:", name)

    send_transaction(
        contract.functions.createElection(name)
    )

    election_id = contract.functions.electionCount().call()

    print("Election ID:", election_id)

    for candidate in candidate_names:

        send_transaction(
            contract.functions.addCandidate(
                election_id,
                candidate
            )
        )

        print("Registered:", candidate)

    return election_id


if __name__ == "__main__":

    # Prevent accidental duplicate registration.
    existing_count = contract.functions.electionCount().call()

    if existing_count != 0:
        raise RuntimeError(
            f"Registration stopped. Found {existing_count} "
            "existing elections. Do not register again."
        )

    candidates = [
        "Aditya Patil",
        "Shreya Hande",
        "Asmita Chavan",
        "Mayuri Karpe"
    ]

    register_election(
        "Student Council Election 2026",
        candidates
    )

    register_election(
        "Department Representative 2026",
        candidates
    )

    print("\nAll elections registered successfully!")

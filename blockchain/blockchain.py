
import json
from pathlib import Path
from web3 import Web3

# =========================
# BLOCKCHAIN CONFIGURATION
# =========================

RPC_URL = "http://127.0.0.1:8545"

BASE_DIR = Path(__file__).resolve().parent
ARTIFACT_DIR = BASE_DIR / "artifacts"

ABI_PATH = ARTIFACT_DIR / "contracts_Voting_sol_AetherVote.abi"
ADDRESS_PATH = ARTIFACT_DIR / "contract_address.txt"

# =========================
# CONNECT TO GANACHE
# =========================

w3 = Web3(
    Web3.HTTPProvider(
        RPC_URL,
        request_kwargs={"timeout": 10}
    )
)

if not w3.is_connected():
    raise ConnectionError("Ganache connection failed")

print("Connected to Ganache!")

# =========================
# LOAD CONTRACT ABI
# =========================

with open(ABI_PATH, "r") as file:
    contract_abi = json.load(file)

# =========================
# LOAD CONTRACT ADDRESS
# =========================

with open(ADDRESS_PATH, "r") as file:
    contract_address = file.read().strip()

contract_address = Web3.to_checksum_address(
    contract_address
)

print("Contract address:", contract_address)

# =========================
# CONNECT TO CONTRACT
# =========================

contract = w3.eth.contract(
    address=contract_address,
    abi=contract_abi
)

if not w3.eth.get_code(contract_address):
    raise RuntimeError("Smart contract not found!")

# =========================
# ADMIN ACCOUNT
# =========================

ADMIN_ACCOUNT = w3.eth.accounts[0]

# =========================
# STATUS FUNCTION
# =========================

def blockchain_status():

    return {
        "connected": w3.is_connected(),
        "chain_id": w3.eth.chain_id,
        "latest_block": w3.eth.block_number,
        "contract_address": contract_address,
        "admin_account": ADMIN_ACCOUNT
    }


# =========================
# TEST
# =========================

if __name__ == "__main__":

    print("\nAetherVote Blockchain Status")

    for key, value in blockchain_status().items():
        print(f"{key}: {value}")

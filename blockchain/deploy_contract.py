
import json
from pathlib import Path
from web3 import Web3

# Connect to Ganache
RPC_URL = "http://127.0.0.1:8545"

w3 = Web3(Web3.HTTPProvider(RPC_URL))

if not w3.is_connected():
    raise Exception("Cannot connect to Ganache")

print("Connected to Ganache!")
print("Chain ID:", w3.eth.chain_id)

# First Ganache account
account = w3.eth.accounts[0]

print("Deploying from:", account)

# Load compiled contract files
BASE_DIR = Path(__file__).resolve().parent
ARTIFACT_DIR = BASE_DIR / "artifacts"

abi_path = ARTIFACT_DIR / "contracts_Voting_sol_AetherVote.abi"
bin_path = ARTIFACT_DIR / "contracts_Voting_sol_AetherVote.bin"

with open(abi_path, "r") as file:
    abi = json.load(file)

with open(bin_path, "r") as file:
    bytecode = file.read().strip()

# Create contract
Voting = w3.eth.contract(
    abi=abi,
    bytecode=bytecode
)

print("\nDeploying AetherVote...")

# Deploy contract
transaction_hash = Voting.constructor().transact({
    "from": account,
    "gas": 5000000
})

print("Transaction hash:", transaction_hash.hex())

# Wait for transaction
receipt = w3.eth.wait_for_transaction_receipt(
    transaction_hash
)

if receipt.status != 1:
    raise Exception("Contract deployment failed")

contract_address = receipt.contractAddress

print("\nAetherVote deployed successfully!")
print("Contract address:", contract_address)
print("Deployment block:", receipt.blockNumber)

# Save deployed address
address_path = ARTIFACT_DIR / "contract_address.txt"

with open(address_path, "w") as file:
    file.write(contract_address)

print("\nContract address saved successfully!")

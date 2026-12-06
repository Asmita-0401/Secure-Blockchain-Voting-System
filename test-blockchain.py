from web3 import Web3

RPC_URL = "http://127.0.0.1:8545"

web3 = Web3(
    Web3.HTTPProvider(
        RPC_URL,
        request_kwargs={"timeout": 10}
    )
)

print("Connected:", web3.is_connected())

if web3.is_connected():
    print("Chain ID:", web3.eth.chain_id)
    print("Latest Block:", web3.eth.block_number)

    accounts = web3.eth.accounts

    print("\nGanache Accounts:")

    for account in accounts:
        print(account)
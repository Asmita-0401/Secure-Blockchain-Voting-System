from blockchain import w3, contract

print("Ganache connected:", w3.is_connected())
print("Contract address:", contract.address)

count = contract.functions.electionCount().call()

print("Blockchain election count:", count)

for i in range(1, count + 1):
    election = contract.functions.elections(i).call()
    print("Election", i, ":", election)
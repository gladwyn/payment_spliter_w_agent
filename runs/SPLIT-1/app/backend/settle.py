"""Works out who owes whom. All amounts are whole cents."""


def balances(people: list[int], expenses: list[dict]) -> dict[int, int]:
    """What each person paid minus their share. The values always add up to zero."""
    balance = dict.fromkeys(people, 0)
    for expense in expenses:
        balance[expense["paid_by"]] += expense["amount_cents"]
        share, leftover = divmod(expense["amount_cents"], len(expense["shared_by"]))
        for position, person in enumerate(sorted(expense["shared_by"])):
            balance[person] -= share + (1 if position < leftover else 0)
    return balance


def payments(balance: dict[int, int]) -> list[dict]:
    """The biggest debtor pays the biggest creditor until everyone is settled."""
    left = dict(balance)
    result = []
    while left:
        debtor = min(left, key=left.get)
        creditor = max(left, key=left.get)
        amount = min(-left[debtor], left[creditor])
        if amount <= 0:
            break
        left[debtor] += amount
        left[creditor] -= amount
        result.append({"from": debtor, "to": creditor, "amount_cents": amount})
    return result

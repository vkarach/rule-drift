"""A rule written as a method with guard clauses and reused by other methods."""


class Account:
    def __init__(self, balance, frozen, verified):
        self.balance = balance
        self.frozen = frozen
        self.verified = verified

    def can_withdraw(self, amount):
        if self.frozen:
            return False
        if not self.verified:
            return False
        return self.balance >= amount

    def withdraw(self, amount):
        if not self.can_withdraw(amount):
            raise ValueError("withdrawal refused")
        self.balance -= amount

    def transfer(self, other, amount):
        self.withdraw(amount)
        other.balance += amount

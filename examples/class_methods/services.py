"""Two services each keep their own copy of the subscription rule as a method."""


class BillingService:
    def can_charge(self, subscription):
        return subscription.active and not subscription.trial and subscription.card_valid


class ReportService:
    def is_billable(self, sub):
        return sub.card_valid and sub.active and not sub.trial

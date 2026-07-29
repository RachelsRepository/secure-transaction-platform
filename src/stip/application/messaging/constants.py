"""Consumer group, topic, and messaging identity constants.

Transport routing belongs here (application/messaging), not in the domain model.
"""

NOTIFICATIONS_GROUP = "stip-notifications"
ANALYTICS_GROUP = "stip-analytics"
RECONCILIATION_GROUP = "stip-reconciliation"
OUTBOX_PUBLISHER_GROUP = "outbox-publisher"

TRANSACTIONS_TOPIC = "stip.transactions"
TRANSACTIONS_DLQ_TOPIC = "stip.transactions.dlq"

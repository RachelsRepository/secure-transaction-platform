# Documentation

## Architecture & decisions

- [`adr/`](adr/) — Architecture Decision Records
- [`architecture/overview.md`](architecture/overview.md) — system diagram and contexts
- [`architecture/diagrams.md`](architecture/diagrams.md) — context, containers, outbox, DLQ, states
- [`architecture/end-to-end-walkthrough.md`](architecture/end-to-end-walkthrough.md) — traced flows
- [`architecture/provider-integration.md`](architecture/provider-integration.md) — EIP patterns
- [`architecture/future-abstractions.md`](architecture/future-abstractions.md) — planned refinements
- [`architecture/security-and-operability.md`](architecture/security-and-operability.md) — gaps inventory
- [`architecture/release-0.2.0-review.md`](architecture/release-0.2.0-review.md) — verification report

## Sequences & data

- [`sequences/transactions.md`](sequences/transactions.md) — credit/debit/refund/reversal
- [`sequences/outbox-kafka.md`](sequences/outbox-kafka.md) — outbox, consumers, DLQ
- [`database/ledger.md`](database/ledger.md) — ER notes for ledger posting

## Planned

- `threat-model/` — STRIDE-oriented threat model
- `deployment/` — Docker, Kubernetes, Terraform runbooks
- `development.md` — expanded local developer guide (root README covers the basics)

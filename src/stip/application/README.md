# Application Layer

Use cases (application services), inbound/outbound ports, and transport-agnostic DTOs.

## Rules

- Orchestrate domain objects; do not embed infrastructure details
- Depend on ports (interfaces); adapters live in infrastructure
- One public use-case class/function per application operation where practical

# Docker image build and runtime notes for STIP.
#
# Build (from repository root):
#   docker compose build api
#
# Run the full local stack (migrations run via the `migrate` service before API/workers):
#   docker compose down -v --remove-orphans
#   docker compose up -d --build
#
# The API image uses Python 3.13 and uv for deterministic installs.
# Alembic scripts are copied into the image for `python -m stip.workers.migrate`.

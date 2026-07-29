"""ASGI / CLI entrypoint: ``python -m stip``."""

import uvicorn

from stip.infrastructure.config import get_settings


def main() -> None:
    """Run the API with uvicorn using process settings."""
    settings = get_settings()
    uvicorn.run(
        "stip.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug and settings.environment == "local",
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()

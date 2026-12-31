"""Entry point: `python -m cap_business`."""

import logging
import sys

import uvicorn

from cap_business.config import VERSION, Settings, open_data_dir
from cap_business.domain.errors import StartupError
from cap_business.web.app import create_app


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s"
    )
    log = logging.getLogger("cap_business")
    try:
        settings = Settings.from_env()
        lock = open_data_dir(settings.data_dir)
    except StartupError as error:
        log.error("%s", error)
        return 1
    with lock:
        log.info("Cap Business %s (%s)", VERSION, settings.commit)
        uvicorn.run(
            create_app(settings),
            host=settings.host,
            port=settings.port,
            log_config=None,
            access_log=False,
            server_header=False,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

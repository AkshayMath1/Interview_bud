"""Start the reader: python -m reader (in its container, deploy/reader/Dockerfile)."""

import os

import uvicorn

from reader.server import build_app

PORT = 8400


def main() -> None:
    app = build_app(os.environ.get("READER_KEY", ""))
    # 0.0.0.0 inside the container; Compose publishes the port to this computer only.
    uvicorn.run(app, host="0.0.0.0", port=PORT)  # noqa: S104


if __name__ == "__main__":
    main()

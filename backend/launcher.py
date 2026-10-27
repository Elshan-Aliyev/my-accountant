"""Entry point for the frozen Windows API sidecar."""

from __future__ import annotations

import asyncio
import os
import sys

import uvicorn

from accounting.main import app


def self_check() -> None:
    """Load the native extensions a frozen build must carry, so packaging gaps fail at build time."""
    import ctypes  # noqa: F401
    import sqlite3  # noqa: F401
    import ssl  # noqa: F401

    import openpyxl  # noqa: F401
    import pypdfium2
    import xlrd  # noqa: F401
    from PIL import Image  # noqa: F401

    pypdfium2.PdfDocument.new().close()


def main(argv: list[str] | None = None) -> None:
    if "--self-check" in (sys.argv[1:] if argv is None else argv):
        self_check()
        return
    host = os.environ.get("ACCOUNTING_BIND_HOST", "")
    port_text = os.environ.get("ACCOUNTING_BIND_PORT", "")
    if host != "127.0.0.1" or not port_text.isdecimal():
        raise SystemExit("Local backend was not given a valid loopback endpoint")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise SystemExit("Local backend was not given a valid loopback port")

    config = uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False, workers=1)
    server = uvicorn.Server(config)
    app.state.uvicorn_server = server
    asyncio.run(server.serve())


if __name__ == "__main__":
    main()

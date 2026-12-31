"""CLI entry point for the read-only local dashboard server.

Usage::

    python3 -B -m dashboard.server --port 8787
    python3 -B -m dashboard.server --port 8787 --host ::1

Defaults are the repository root (``dashboard.config.DEFAULT_DATA_ROOT``) and
``dashboard/static``.  Only loopback bind addresses (``127.0.0.1``/``::1``)
are accepted; arbitrary path flags are intentionally not exposed.  Startup
prints the loopback URL, busy-port and non-loopback errors are reported as
sanitized stderr lines, and SIGINT/SIGTERM trigger a clean shutdown of the
listener, workers and SSE broker.  No files are written by the CLI.
"""
from __future__ import annotations

import argparse
import errno
import signal
import sys
import threading
from typing import Any, Callable, TextIO

from . import logging as request_logging
from .config import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    LOOPBACK_BIND_HOSTS,
    DashboardConfig,
)
from .errors import DashboardError
from .http import create_server
from .routes import RouteRegistryError


class ServerCliError(Exception):
    """Base class for sanitized CLI/startup failures."""


class PortInUseError(ServerCliError):
    """Raised when the configured loopback port is already bound."""


class ServerStartError(ServerCliError):
    """Raised when the listener cannot bind for a non-busy-port reason."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -B -m dashboard.server",
        description="Read-only local dashboard server (loopback only).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"loopback TCP port (default: {DEFAULT_PORT}; 0 selects an ephemeral port)",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help="loopback bind address: 127.0.0.1 (default) or ::1",
    )
    return parser


def build_config(port: Any = DEFAULT_PORT, host: Any = DEFAULT_HOST) -> DashboardConfig:
    """Validate CLI/API values and build the production-default config."""
    if not isinstance(host, str) or host not in LOOPBACK_BIND_HOSTS:
        raise ValueError("host must be loopback (127.0.0.1 or ::1)")
    if isinstance(port, bool) or not isinstance(port, int) or not (0 <= port <= 65535):
        raise ValueError("port must be an integer between 0 and 65535")
    return DashboardConfig(port=port, host=host)


def start_server(config: DashboardConfig) -> Any:
    """Create a bound server; translate bind failures into sanitized errors."""
    try:
        return create_server(config)
    except OSError as exc:
        if getattr(exc, "errno", None) == errno.EADDRINUSE:
            raise PortInUseError(
                f"port {config.port} is already in use on {config.host}"
            ) from None
        detail = getattr(exc, "strerror", None) or "socket bind failed"
        raise ServerStartError(
            f"failed to bind {config.host}:{config.port}: {detail}"
        ) from None


def install_signal_handlers(
    stop_event: threading.Event,
    *,
    err: TextIO | None = None,
) -> Callable[[], None] | None:
    """Install SIGINT/SIGTERM handlers that set ``stop_event``.

    Returns a restore callback, or ``None`` when not called from the main
    thread (signal handlers can only be installed there).
    """
    del err
    if threading.current_thread() is not threading.main_thread():
        return None
    previous: dict[int, Any] = {}

    def _handler(signum: int, frame: Any) -> None:
        del signum, frame
        stop_event.set()

    installed = False
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            previous[sig] = signal.getsignal(sig)
            signal.signal(sig, _handler)
            installed = True
        except (ValueError, OSError):
            continue
    if not installed:
        return None

    def _restore() -> None:
        for sig, prev in previous.items():
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError):
                pass

    return _restore


def run_server(
    config: DashboardConfig,
    *,
    ready_callback: Callable[..., Any] | None = None,
    stop_event: threading.Event | None = None,
    install_signals: bool = True,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Run until ``stop_event`` (or SIGINT/SIGTERM), then shut down cleanly."""
    del err
    out_stream = out if out is not None else sys.stdout
    server = start_server(config)
    stop = stop_event if stop_event is not None else threading.Event()
    restore = install_signal_handlers(stop) if install_signals else None
    serve_thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="dashboard-serve-loop",
        daemon=True,
    )
    serve_thread.start()
    url = server.loopback_url
    print(f"dashboard listening on {url} (read-only, loopback only)", file=out_stream, flush=True)
    try:
        if ready_callback is not None:
            try:
                ready_callback(url, server)
            except TypeError:
                # Convenience for one-argument callbacks/tests.
                ready_callback(url)
        while not stop.wait(0.1):
            if not serve_thread.is_alive():
                break
    except KeyboardInterrupt:
        stop.set()
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            serve_thread.join(timeout=5.0)
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
        if restore is not None:
            restore()
    return 0


def main(
    argv: list[str] | None = None,
    *,
    stop_event: threading.Event | None = None,
    ready_callback: Callable[..., Any] | None = None,
    install_signals: bool = True,
) -> int:
    """CLI entry point; returns a process exit code and never prints tracebacks."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return code if isinstance(code, int) else 2
    if not isinstance(args.host, str) or args.host not in LOOPBACK_BIND_HOSTS:
        print(
            "dashboard: refusing non-loopback host; use 127.0.0.1 or ::1",
            file=sys.stderr,
            flush=True,
        )
        return 2
    try:
        config = build_config(port=args.port, host=args.host)
    except ValueError as exc:
        message = request_logging.scrub_sensitive_text(str(exc), max_length=200)
        print(f"dashboard: {message or 'invalid arguments'}", file=sys.stderr, flush=True)
        return 2
    try:
        return run_server(
            config,
            ready_callback=ready_callback,
            stop_event=stop_event,
            install_signals=install_signals,
        )
    except PortInUseError as exc:
        print(f"dashboard: {exc}", file=sys.stderr, flush=True)
        return 1
    except RouteRegistryError as exc:
        message = request_logging.scrub_sensitive_text(
            exc.message or str(exc), max_length=300
        )
        print(
            f"dashboard: route registry error: {message or 'invalid route registry'}",
            file=sys.stderr,
            flush=True,
        )
        return 1
    except ServerCliError as exc:
        message = request_logging.scrub_sensitive_text(str(exc), max_length=300)
        print(f"dashboard: {message or 'startup failed'}", file=sys.stderr, flush=True)
        return 1
    except DashboardError as exc:
        message = request_logging.scrub_sensitive_text(
            exc.message or str(exc), max_length=300
        )
        print(f"dashboard: startup failed: {message or 'startup failed'}", file=sys.stderr, flush=True)
        return 1
    except OSError as exc:
        message = request_logging.scrub_sensitive_text(
            getattr(exc, "strerror", None) or str(exc), max_length=300
        )
        print(f"dashboard: {message or 'startup failed'}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":  # pragma: no cover - exercised by CLI smoke
    raise SystemExit(main())


__all__ = [
    "PortInUseError",
    "ServerCliError",
    "ServerStartError",
    "build_config",
    "build_parser",
    "create_server",
    "install_signal_handlers",
    "main",
    "run_server",
    "start_server",
]

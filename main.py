import os
import signal
import sys
import webbrowser
from threading import Timer

# Load .env file if present (optional — all settings have sensible defaults)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv is optional; defaults still apply

import discord_rpc
import shutdown
from web_app import app


def _close_waitress_server(server) -> None:
    """Stop accepting new connections, drain worker threads cleanly, then close trigger & channels."""
    if server is None:
        return

    server_map = getattr(server, "_map", None)

    # 1. Close ONLY the listening socket(s) first so the port stops accepting new traffic
    # immediately — keep server.trigger open until worker threads finish calling pull_trigger(),
    # preventing Waitress WinError 10038 tracebacks during teardown.
    servers_to_close = [server]
    if isinstance(server_map, dict):
        for dispatcher in list(server_map.values()):
            if dispatcher is not server and dispatcher.__class__.__name__ in ("TcpWSGIServer", "UnixWSGIServer"):
                servers_to_close.append(dispatcher)

    for srv in servers_to_close:
        sock = getattr(srv, "socket", None)
        if sock is not None:
            try:
                srv.del_channel()
            except (OSError, KeyError, AttributeError):
                pass
            try:
                sock.close()
            except OSError:
                pass

    # 2. Drain active request/SSE threads (already signaled via SHUTDOWN_EVENT).
    task_dispatcher = getattr(server, "task_dispatcher", None)
    if task_dispatcher is not None:
        try:
            task_dispatcher.shutdown(cancel_pending=True, timeout=3)
        except Exception:  # noqa: BLE001
            pass

    # 3. Now that all worker threads have exited, close triggers and remaining channel sockets.
    for srv in servers_to_close:
        try:
            srv.close()
        except (OSError, KeyError, AttributeError):
            pass

    if isinstance(server_map, dict):
        for dispatcher in list(server_map.values()):
            try:
                dispatcher.close()
            except (OSError, KeyError, AttributeError):
                pass
        server_map.clear()


def _run_server() -> int:
    # Default to 127.0.0.1 for local security; allow --lan flag or LINUS_HOST for network access
    host = os.environ.get("LINUS_HOST", "0.0.0.0" if "--lan" in sys.argv else "127.0.0.1")
    port = int(os.environ.get("LINUS_PORT", 5000))
    headless = (
        "--no-browser" in sys.argv
        or os.environ.get("LINUS_NO_BROWSER", "").strip() in ("1", "true", "yes")
        or os.environ.get("DOCKER", "").strip() in ("1", "true", "yes")
    )

    browser_timer = None
    if not headless:
        browser_timer = Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{port}"))
        browser_timer.daemon = True
        browser_timer.start()

    server = None
    cleaned_up = False
    stopping = False

    def _cleanup() -> None:
        nonlocal cleaned_up
        if cleaned_up:
            return
        cleaned_up = True

        # Ignore repeated Ctrl+C / SIGTERM while finishing teardown so no traceback prints.
        for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, signal.SIG_IGN)
                except (OSError, ValueError):
                    pass

        shutdown.request_shutdown()
        if browser_timer is not None:
            browser_timer.cancel()

        try:
            discord_rpc.rpc.stop()
        except Exception:  # noqa: BLE001
            pass

        _close_waitress_server(server)
        print("\n[Linus] Server stopped cleanly.", flush=True)

    def _handle_signal(_signum, _frame) -> None:
        nonlocal stopping
        shutdown.request_shutdown()
        if stopping:
            return
        stopping = True
        raise SystemExit(0)

    for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except (OSError, ValueError):
                pass

    try:
        if "--dev" not in sys.argv:
            try:
                from waitress import create_server

                server = create_server(
                    app,
                    host=host,
                    port=port,
                    threads=16,
                    channel_timeout=30,
                    asyncore_loop_timeout=0.5,
                )
                print(f"Serving Linus Music Player via Waitress on http://{host}:{port}", flush=True)
                server.asyncore.loop(
                    timeout=0.5,
                    map=server._map,
                    use_poll=server.adj.asyncore_use_poll,
                )
                return 0
            except ImportError:
                pass

        print(f"Serving Linus Music Player via Flask on http://{host}:{port}", flush=True)
        app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)
        return 0
    except (KeyboardInterrupt, SystemExit):
        return 0
    finally:
        _cleanup()


if __name__ == "__main__":
    raise SystemExit(_run_server())

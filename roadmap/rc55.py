"""One operator invocation per approved RC54 block; workers remain unchanged."""
import argparse
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import sys
import select
import signal
import struct
import time

_SCRIPTS = Path(__file__).resolve().parents[1] / "project-control" / "scripts"


def _stock():
    scripts = str(_SCRIPTS)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import flow54
    return flow54


@contextmanager
def _driver_lock(state):
    path = state / ".rc55-driver.lock"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise ValueError(
            "RC55 driver lock exists; do not remove it until the owner is confirmed stopped"
        ) from exc
    try:
        with os.fdopen(fd, "w") as lock:
            lock.write(f"{os.getpid()}\n")
        yield
    finally:
        path.unlink(missing_ok=True)


_EVENT = struct.Struct("iIII")
_CREATE, _MOVE_IN, _OVERFLOW, _IGNORED = 0x100, 0x80, 0x4000, 0x8000
_SELF_LOST = 0x400 | 0x800 | 0x2000 | _IGNORED


def _watch(path):
    if sys.platform != "linux":
        return None
    fd = None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd < 0:
            return None
        wd = libc.inotify_add_watch(fd, os.fsencode(path), _CREATE | _MOVE_IN | _SELF_LOST)
        if wd < 0:
            os.close(fd)
            return None
        return fd
    except (OSError, AttributeError):
        if fd is not None and fd >= 0:
            os.close(fd)
        return None


class ReceiptWait:
    def __init__(self, state, mode):
        self.fd = _watch(state) if mode == "auto" else None
        self.stats = dict(backend="inotify" if self.fd is not None else "poll",
                          idle_wakeups=0, notifications=0, scans=0, receipt_wait_seconds=0.0)

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def next(self, deadline, names):
        started = time.monotonic()
        try:
            while (left := deadline - time.monotonic()) > 0:
                if self.fd is None:
                    time.sleep(min(0.25, left))
                    self.stats["idle_wakeups"] += 1
                    return
                try:
                    # poll() does not impose select()'s platform fd number limit.
                    wait = select.poll()
                    wait.register(self.fd, select.POLLIN)
                    ready = wait.poll(max(1, int(left * 1000 + 0.999)))
                    if not ready:
                        return
                    data = os.read(self.fd, 65536)
                    self.stats["notifications"] += 1
                    relevant = False
                    index = 0
                    while index < len(data):
                        _, mask, _, count = _EVENT.unpack_from(data, index)
                        index += _EVENT.size
                        name = data[index:index+count].split(b"\0", 1)[0]
                        index += count
                        if mask & _SELF_LOST:
                            raise OSError("receipt watch lost")
                        relevant |= bool(mask & _OVERFLOW or name in names)
                    if relevant:
                        return
                except (OSError, struct.error):
                    self.close()
                    self.stats["backend"] = "poll-fallback"
                    # Re-scan immediately: a receipt could arrive during watch loss.
                    return
        finally:
            self.stats["receipt_wait_seconds"] += time.monotonic() - started


def _receipt_driver(flow, state, waiter):
    class ReceiptDriver(flow.Driver):
        def collect(self, cards, limit):
            # Stock Coordinator's per-receipt validation, render, barrier; only
            # the wake mechanism differs (watch is installed before the scan).
            deadline = time.monotonic() + limit
            pending = {lane: (ticket, self.ack(ticket)) for lane, ticket in cards.items()}
            last = None
            while pending:
                flow.check(time.monotonic() < deadline, "missing receipt")
                waiter.stats["scans"] += 1
                for lane, (ticket, path) in list(pending.items()):
                    if not path.exists():
                        continue
                    r = flow.read(path)
                    flow.check(r["lane"] == lane and r["ticket"] == ticket, "invalid receipt")
                    last = self.service.submit(lane, ticket, r["note"])
                    del pending[lane]
                    self.service.render()
                if pending:
                    waiter.next(deadline, {os.fsencode(path.name) for _, path in pending.values()})
            flow.check(last and last["status"] in ("pass", "retry", "blocked"), "barrier mismatch")
            self.checkpoint()
            return last

    return ReceiptDriver(state)


def run_block(state, action, epoch=None, lead=None, *, route_notice=None, wait="auto"):
    """Drive one block, releasing control at explicit handoff/close boundaries."""
    if action not in ("start", "resume", "handoff"):
        raise ValueError("unknown block action")
    if action == "handoff":
        if type(epoch) is not int or epoch < 1 or not lead:
            raise ValueError("handoff requires the current epoch and new lead")
    elif epoch is not None or lead is not None:
        raise ValueError("epoch and lead apply only to handoff")
    if wait not in ("auto", "poll"):
        raise ValueError("invalid wait mode")
    state = Path(state).resolve(strict=True)
    flow = _stock()
    with _driver_lock(state), contextmanager_wait(state, wait) as waiter:
        driver = _receipt_driver(flow, state, waiter)
        service = driver.service
        if action == "start":
            service.start()
            service.render()
        elif action == "handoff":
            service.handoff(epoch, lead)
            service.render()

        with service.transaction() as (rows, _):
            i, leases, _, owner, _ = service.context(rows)
            if leases or rows[-1]["kind"] not in ("start", "handoff", "reset"):
                raise ValueError("not an available start/handoff/recovered boundary")
            route = flow.route(driver.plan, i)
            if route["mode"] not in ("single", "parallel"):
                raise ValueError("requires review or split")
        if route_notice is not None:
            route_notice(dict(route, epoch=owner["epoch"], lead=owner["lead"]))
        return dict(driver.execute(), epoch=owner["epoch"], route=route, waiting=waiter.stats)


@contextmanager
def contextmanager_wait(state, mode):
    waiter = ReceiptWait(state, mode)
    try:
        yield waiter
    finally:
        waiter.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("action", choices=("start", "resume", "handoff"))
    parser.add_argument("epoch", nargs="?", type=int)
    parser.add_argument("lead", nargs="?")
    parser.add_argument("--wait", choices=("auto", "poll"), default="auto")
    args = parser.parse_args(argv)
    try:
        result = run_block(
            args.state, args.action, args.epoch, args.lead, wait=args.wait,
            route_notice=lambda route: print(json.dumps(route), file=sys.stderr, flush=True),
        )
    except (ValueError, OSError) as exc:
        parser.exit(1, f"RC55: {exc}\n")
    print(json.dumps(result, sort_keys=True))
    return 0


def _stop_on_term(signum, _frame):
    # Unwind the CLI's wait and owned driver lock. Do not remove another
    # process's file, silently acquire a stale lock, or mark a wave accepted.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    if sys.platform == "linux":
        signal.signal(signal.SIGTERM, _stop_on_term)
    raise SystemExit(main())

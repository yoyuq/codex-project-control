"""Minimal, no-network setup and capability reporting for CPC file exchange."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def capabilities():
    from .requirement_intake import local_git_executable
    try:
        git = bool(local_git_executable())
    except ValueError:
        git = False
    guard = {"supported_platform": "linux", "backend": "bubblewrap",
             "profile": "python-ast-exact-projection-v1", "fallback_allowed": False,
             "state": "platform_unsupported"}
    if sys.platform == "linux":
        guard["state"] = "required_bubblewrap_missing"
        if Path("/usr/bin/bwrap").is_file():
            guard["state"] = "sandbox_probe_rejected"
            from .runtime_guard import run_private
            try:
                with tempfile.TemporaryDirectory(prefix="cpc-capability-") as tmp:
                    f = Path(tmp) / "probe"
                    f.write_bytes(b"unwritten")
                    p = run_private(tmp, ["probe"],
                                    ["/usr/bin/python3", "-I", "-c",
                                     "from pathlib import Path;Path('probe').write_bytes(b'probe')"],
                                    timeout=5)
                    if p.returncode == 0 and f.read_bytes() == b"probe":
                        guard["state"] = "sandbox_probe_passed"
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
    return dict(schema="cpc.portable-capabilities.v1", runtime=sys.platform, python=sys.version.split()[0],
                git_available=git, intake_static_enabled=git,
                local_file_exchange_enabled=git, guarded_projection=guard,
                native_dispatch={"dot": False, "codex": False, "claude_code": False},
                local_supervisor_trust_only=True, automatic_apply_to_user_checkout=False,
                durable_host_observation_ledger=True, adaptive_task_entry=True,
                adaptive_candidate_preparation=True,
                native_business_guard=("linux_probe_required" if sys.platform=="linux" else "windows_appcontainer_probe_required" if sys.platform=="win32" else "unavailable_fail_closed"))


def main(argv=None):
    # CPC machine-facing stdout is UTF-8, even on Windows redirected pipes.
    # Keep caller-owned redirected streams unchanged for in-process use.
    if argv is None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    args = sys.argv[1:] if argv is None else list(argv)
    if not args or args in (["--help"], ["-h"]):
        print("CPC portable workflow\n"
              "  run                             route a brief, resume or verify its delivery\n"
                "  run --framework-profile FILE    supervised package repair with pinned unittest suites\n"
              "  project                         manage reviewed Python requests and integration\n"
              "  auto / pause / cancel          persistent single Python repair and checked delivery\n"
              "  start / status / resume        supervised host coordination\n"
              "  deliver                        export a verified scoped patch without applying it\n"
              "  task preflight                 read-only route and scope diagnostics\n"
              "  task                           adaptive task entry with scoped capability selection\n"
              "  capabilities                  inspect prerequisites and real Linux guard probe\n"
              "  intake / intake-check / intake-gate / wide-scan\n"
              "  implementation-*               reviewed admission, guarded apply, and settlement\n"
              "  exchange-issue / exchange-result / exchange-receive\n"
              "  autonomy-start                  create a blind intake from repository + requirement\n"
              "  autonomy-run / autonomy-tick    drive a pre-hosted actor pool and verify exact receipts\n"
              "  autonomy-interrupt              retire the current job and continue in a new epoch\n"
              "  autonomy-project                coordinate a pinned project requirement ledger\n"
              "  autonomy-host                   inspect/bind/report trusted host session metadata\n"
              "  paradigm                        inspect task bindings or format portable receipts\n"
              "  Other Stage10D commands are retained; append --help to a command.")
        return 0
    if args == ["capabilities"]:
        print(json.dumps(capabilities(), sort_keys=True))
        return 0
    if args[0]=='run':
        from .supervisor import main as supervise
        return supervise(args[1:])
    if args[0]=='project':
        from .project_flow import main as managed
        return managed(args[1:])
    if args[0] in ('auto','pause','cancel'):
        from .single import main as single
        return single(args)
    if args[0] in ('start','status','resume','deliver'):
        from .coordinator import main as coordinate
        return coordinate(args)
    if args[0] == 'task':
        from .task import main as task
        return task(args[1:])
    if args[0] == 'paradigm':
        from .portable_paradigm import main as paradigm
        return paradigm(args[1:])
    if args[0] == 'autonomy-host':
        from .autonomy_host import main as host
        return host(args[1:])
    if args[0] == 'autonomy-project':
        from .autonomy_project import main as project
        return project(args[1:])
    if args[0] == 'autonomy-run':
        from .autonomy_run import main as run
        return run(args[1:])
    if args[0] == 'autonomy-interrupt':
        from .autonomy_interrupt import main as interrupt
        return interrupt(args[1:])
    if args[0] == 'autonomy-tick':
        from .autonomy_tick import main as tick
        return tick(args[1:])
    if args[0] == 'autonomy-start':
        from .autonomy_start import main as start
        return start(args[1:])
    if args[0] in ("exchange-issue", "exchange-result", "exchange-receive"):
        from .portable_exchange import main as exchange_main
        return exchange_main(args)
    if args[0] in ("implementation-apply-provider", "implementation-consumer-apply") and not (
        "--help" in args or "-h" in args
    ):
        if capabilities()["guarded_projection"]["state"] != "sandbox_probe_passed":
            print("CPC guarded projection unavailable: working Linux Bubblewrap required; no fallback.",
                  file=sys.stderr)
            return 69
    from .cpc_run import main as core_main
    before = sys.argv
    try:
        sys.argv = [before[0], *args]
        return core_main()
    finally:
        sys.argv = before

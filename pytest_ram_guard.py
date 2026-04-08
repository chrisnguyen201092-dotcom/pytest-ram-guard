"""pytest-ram-guard — automatic RAM protection for any pytest project.

Install once, protects every test run automatically:
    pip install -e ~/tools/pytest-ram-guard

Layers:
1. Zombie sweep    — kills stale pytest processes at session start
2. Event loop fix  — SelectorEventLoop on Windows (no IOCP handle leaks)
3. RAM guard       — aborts session before OOM (checks before + after each test)
4. Async cleanup   — cancels orphan asyncio tasks after each test
5. Module-level GC — forces garbage collection at module boundaries

Environment variables:
    PYTEST_RAM_LIMIT_MB       — max RSS before abort (default: 4096)
    PYTEST_ZOMBIE_THRESHOLD_MB — min RSS to consider a process a zombie (default: 1024)
    PYTEST_RAM_GUARD_DISABLE  — set to "1" to disable all protections
"""

import asyncio
import gc
import os
import sys

import psutil
import pytest

# ---------------------------------------------------------------------------
# Kill switch — set PYTEST_RAM_GUARD_DISABLE=1 to turn off
# ---------------------------------------------------------------------------

_DISABLED = os.environ.get("PYTEST_RAM_GUARD_DISABLE", "") == "1"

# ---------------------------------------------------------------------------
# Configurable thresholds
# ---------------------------------------------------------------------------

_RAM_LIMIT_MB = int(os.environ.get("PYTEST_RAM_LIMIT_MB", "4096"))
_ZOMBIE_THRESHOLD_MB = int(os.environ.get("PYTEST_ZOMBIE_THRESHOLD_MB", "1024"))


# ---------------------------------------------------------------------------
# 1. Zombie sweep — runs once at session start
# ---------------------------------------------------------------------------


def pytest_configure(config: pytest.Config) -> None:
    """Kill zombie pytest processes before the session starts."""
    if _DISABLED:
        return

    current_pid = os.getpid()
    killed: list[str] = []

    for proc in psutil.process_iter(["pid", "name", "cmdline", "memory_info"]):
        try:
            if proc.pid == current_pid:
                continue
            name = (proc.info["name"] or "").lower()
            if "python" not in name:
                continue
            cmdline = " ".join(proc.info["cmdline"] or [])
            if "pytest" not in cmdline and "run-test" not in cmdline:
                continue
            rss_mb = proc.memory_info().rss / (1024 * 1024)
            if rss_mb < _ZOMBIE_THRESHOLD_MB:
                continue
            for child in proc.children(recursive=True):
                try:
                    child.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            proc.kill()
            killed.append(f"PID {proc.pid} ({rss_mb:.0f}MB)")
        except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
            pass

    if killed:
        print(
            f"\n[ram-guard] Zombie sweep: killed {len(killed)} stale process(es): "
            f"{', '.join(killed)}",
            flush=True,
        )


# ---------------------------------------------------------------------------
# 2. Windows event loop fix — set once at import time
# ---------------------------------------------------------------------------

if sys.platform == "win32":
    asyncio.set_event_loop_policy(
        asyncio.WindowsSelectorEventLoopPolicy()  # type: ignore[attr-defined]
    )


# ---------------------------------------------------------------------------
# 3. RAM guard — autouse fixture, checks before + after each test
# ---------------------------------------------------------------------------


def _check_ram(phase: str) -> None:
    rss_mb = psutil.Process().memory_info().rss / (1024 * 1024)
    if rss_mb > _RAM_LIMIT_MB:
        pytest.exit(
            f"[ram-guard] {phase}: RSS={rss_mb:.0f}MB > limit={_RAM_LIMIT_MB}MB. "
            f"Aborting to prevent OOM. Set PYTEST_RAM_LIMIT_MB to adjust.",
            returncode=99,
        )


@pytest.fixture(autouse=True)
def _ram_guard_check():
    """Abort session if RAM exceeds limit — checked before and after each test."""
    if _DISABLED:
        yield
        return
    _check_ram("pre-test")
    yield
    _check_ram("post-test")


# ---------------------------------------------------------------------------
# 4. Async task cleanup — cancel orphan tasks after each test
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _async_task_cleanup():
    """Cancel all pending asyncio tasks after each test.

    Without this, create_task() calls in production code leave orphan
    tasks that pin mock objects in memory indefinitely.
    """
    if _DISABLED:
        yield
        return
    yield
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    try:
        if loop.is_closed():
            return
        pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(
                asyncio.gather(*pending, return_exceptions=True)
            )
    except RuntimeError:
        pass


# ---------------------------------------------------------------------------
# 5. Module-level GC — force garbage collection at module boundaries
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True, scope="module")
def _gc_collect_after_module():
    """Force gc.collect() after each test module."""
    if _DISABLED:
        yield
        return
    yield
    gc.collect()

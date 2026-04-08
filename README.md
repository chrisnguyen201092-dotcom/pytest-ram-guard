# pytest-ram-guard

Auto-protect pytest from RAM overflow. Install once, protects every test run.

## Install

```bash
pip install git+https://github.com/chrisnguyen201092-dotcom/pytest-ram-guard.git
```

Or for development:
```bash
git clone https://github.com/chrisnguyen201092-dotcom/pytest-ram-guard.git ~/tools/pytest-ram-guard
pip install -e ~/tools/pytest-ram-guard
```

## What it does (zero config)

| Layer | What | When |
|-------|------|------|
| Zombie sweep | Kills stale pytest processes (>1GB RSS) | Session start |
| SelectorEventLoop | Prevents IOCP handle leaks on Windows | Import time |
| RAM guard | Aborts if RSS > 4GB | Before + after each test |
| Async cleanup | Cancels orphan asyncio tasks | After each test |
| Module GC | Forces `gc.collect()` | After each test module |

## Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `PYTEST_RAM_LIMIT_MB` | `4096` | Max RSS before abort |
| `PYTEST_ZOMBIE_THRESHOLD_MB` | `1024` | Min RSS to consider a process a zombie |
| `PYTEST_RAM_GUARD_DISABLE` | `""` | Set to `1` to disable all protections |

## Why

Async test suites (500+ tests) accumulate event loop references — tasks, transports, mock objects — that survive until GC. On Windows, ProactorEventLoop IOCP handles leak on task cancel. Without protection, a 2600-test suite can consume 33GB+ RAM.

This plugin prevents that across any project, zero config.

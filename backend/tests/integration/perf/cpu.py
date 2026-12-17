"""Where the CPU of a load test went (Linux ``/proc``).

A load test that misses its latency target must report the bottleneck it
found (contract 15.12). :func:`sample` takes, at one moment, the CPU time
used so far by the server's process group, by every process of the given
names (PostgreSQL, Redis: all of their processes on the machine), by the
load generator (this process) and by the whole machine; :func:`cores_used`
turns two samples into the average number of cores each part kept busy in
between. Exited processes still count: their time is read from the
"children" fields of the parent that reaped them (the postmaster for
PostgreSQL backends).

Without ``/proc`` (not Linux) :data:`AVAILABLE` is false and the tests
report no CPU figures.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

PROC: Final = Path("/proc")
AVAILABLE: Final = (PROC / "stat").is_file()
# The services the server uses: report name -> command name of their processes.
SERVICE_PROCESSES: Final[Mapping[str, str]] = {"postgresql": "postgres", "redis": "redis-server"}


@dataclass(frozen=True, slots=True)
class CpuSample:
    """CPU seconds used up to ``at`` (``time.monotonic``)."""

    at: float
    machine: float
    server: float
    load_generator: float
    services: Mapping[str, float]


def _clock_ticks() -> int:
    return os.sysconf("SC_CLK_TCK")


def _process_times() -> Iterator[tuple[int, str, float]]:
    """(process group, command name, CPU seconds including reaped children) of every
    running process."""
    ticks = _clock_ticks()
    for entry in PROC.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
        except OSError:
            # The process exited after the directory was listed.
            continue
        name = stat[stat.index("(") + 1 : stat.rindex(")")]
        # fields[0] is field 3 of proc(5): the process group is field 5, utime, stime,
        # cutime and cstime are fields 14-17.
        fields = stat[stat.rindex(")") + 2 :].split()
        yield int(fields[2]), name, sum(int(value) for value in fields[11:15]) / ticks


def _machine_seconds() -> float:
    """Busy CPU seconds of all cores since boot (``/proc/stat``, idle and iowait excluded)."""
    with (PROC / "stat").open() as stat:
        values = [int(value) for value in stat.readline().split()[1:9]]
    user, nice, system, _idle, _iowait, irq, softirq, steal = values
    return (user + nice + system + irq + softirq + steal) / _clock_ticks()


def sample(server_group: int, services: Mapping[str, str] = SERVICE_PROCESSES) -> CpuSample:
    """The CPU used so far by the processes of ``server_group``, by the processes of each
    service (``services``: report name -> command name), by this process and by the
    machine."""
    service_of = {command: service for service, command in services.items()}
    server = 0.0
    used = dict.fromkeys(services, 0.0)
    for group, command, seconds in _process_times():
        if group == server_group:
            server += seconds
        elif command in service_of:
            used[service_of[command]] += seconds
    return CpuSample(
        at=time.monotonic(),
        machine=_machine_seconds(),
        server=server,
        load_generator=time.process_time(),
        services=used,
    )


def cores_used(start: CpuSample, end: CpuSample) -> dict[str, float]:
    """The average number of cores each part kept busy between two samples."""
    elapsed = end.at - start.at
    if elapsed <= 0:
        msg = "the end sample must be taken after the start sample"
        raise ValueError(msg)
    parts = {
        "machine": end.machine - start.machine,
        "server": end.server - start.server,
        "load_generator": end.load_generator - start.load_generator,
        **{name: end.services[name] - start.services[name] for name in start.services},
    }
    return {name: round(seconds / elapsed, 2) for name, seconds in parts.items()}

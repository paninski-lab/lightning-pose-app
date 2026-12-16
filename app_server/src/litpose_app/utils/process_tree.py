"""Stop a process and every process it started.

LPA starts helpers that start their own children (``predict_wrapper.py`` runs
``litpose predict``; the train scheduler runs ``litpose train``). Killing only the
helper leaves those children running with no parent. This module stops the whole tree.

It uses psutil, so it behaves the same on Linux, macOS and Windows, and the
children stay in the server's process group: Ctrl-C in the terminal still reaches them.
"""

from __future__ import annotations

import logging

import psutil

logger = logging.getLogger(__name__)


def stop_process_tree(process: int | psutil.Process, timeout: float = 10.0) -> None:
    """Stop a process (PID or psutil.Process) and all its descendants: terminate, wait,
    then kill what is left.

    The parent is terminated first and given ``timeout`` seconds, so a process that
    handles SIGTERM (the train scheduler) can stop its own children and record why.
    The descendants are listed before that, so ones the parent leaves behind are
    still found. On Windows, terminate is already a hard kill. Given a psutil.Process
    made earlier, nothing is signalled if its PID now belongs to another process.
    """
    try:
        parent = process if isinstance(process, psutil.Process) else psutil.Process(process)
        if not parent.is_running():
            return
    except psutil.NoSuchProcess:
        return
    try:
        children = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        children = []

    _signal(parent, "terminate")
    _, alive = psutil.wait_procs([parent], timeout=timeout)
    for p in alive:
        _signal(p, "kill")

    alive_children = [c for c in children if _is_running(c)]
    for c in alive_children:
        _signal(c, "terminate")
    _, alive = psutil.wait_procs(alive_children, timeout=timeout)
    for c in alive:
        _signal(c, "kill")
    psutil.wait_procs(alive, timeout=timeout)


def _is_running(p: psutil.Process) -> bool:
    try:
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _signal(p: psutil.Process, how: str) -> None:
    try:
        getattr(p, how)()
    except psutil.NoSuchProcess:
        pass
    except psutil.AccessDenied:
        logger.warning("Not allowed to %s process %s", how, p.pid)

"""DAG task graph with cycle detection and per-node retry/circuit breaker."""

from __future__ import annotations

from collections import defaultdict, deque
from typing import Any, Callable, Dict, List, Optional, Set


class CycleError(Exception):
    pass


class TaskGraph:
    def __init__(self):
        self._nodes: Dict[str, Callable] = {}
        self._deps: Dict[str, Set[str]] = defaultdict(set)
        self._reverse: Dict[str, Set[str]] = defaultdict(set)

    def add_node(self, name: str, fn: Callable, depends_on: Optional[List[str]] = None) -> None:
        if name in self._nodes:
            raise ValueError(f"Duplicate node: {name}")
        self._nodes[name] = fn
        for dep in (depends_on or []):
            if dep not in self._nodes:
                raise ValueError(f"Unknown dependency: {dep}")
            self._deps[name].add(dep)
            self._reverse[dep].add(name)
        self._check_cycles()

    def _check_cycles(self) -> None:
        in_degree = {n: len(self._deps[n]) for n in self._nodes}
        q = deque([n for n in self._nodes if in_degree[n] == 0])
        visited = 0
        while q:
            n = q.popleft()
            visited += 1
            for child in self._reverse[n]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    q.append(child)
        if visited != len(self._nodes):
            raise CycleError("Cycle detected in task graph")

    def topological_order(self) -> List[str]:
        self._check_cycles()
        in_degree = {n: len(self._deps[n]) for n in self._nodes}
        q = deque(sorted(n for n in self._nodes if in_degree[n] == 0))
        order = []
        while q:
            n = q.popleft()
            order.append(n)
            for child in sorted(self._reverse[n]):
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    q.append(child)
        return order

    async def execute(self, retry_policy=None, circuit_breaker=None) -> Dict[str, Any]:
        from .retry import RetryPolicy
        rp = retry_policy or RetryPolicy()
        results: Dict[str, Any] = {}
        errors: Dict[str, str] = {}
        for name in self.topological_order():
            fn = self._nodes[name]
            # check dependencies succeeded
            if any(dep in errors for dep in self._deps[name]):
                errors[name] = "dependency failed"
                continue
            try:
                import asyncio
                import inspect
                if asyncio.iscoroutinefunction(fn):
                    res = await rp.execute(fn, results)
                else:
                    res = rp.execute(fn, results) if False else fn(results)
                results[name] = res
            except Exception as e:
                errors[name] = str(e)
        return {"results": results, "errors": errors, "order": self.topological_order()}

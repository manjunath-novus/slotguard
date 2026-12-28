"""Private Locust subprocess. Read ephemeral credentials from the parent pipe."""

import json
import sys
from collections import Counter
from time import perf_counter
from typing import Any
from uuid import UUID

import gevent
from gevent.event import Event
from locust import HttpUser, task
from locust.env import Environment
from locust.exception import StopUser


class Gate:
    """Release a fixed number of cooperative users together, once."""

    def __init__(self, count: int) -> None:
        self.remaining = count
        self.ready = Event()

    def wait(self) -> None:
        self.remaining -= 1
        if self.remaining == 0:
            self.ready.set()
        self.ready.wait()


def run(port: int, event: str, seats: list[str], tokens: list[str]) -> dict[str, Any]:
    users = len(tokens)
    rounds = len(seats) // 2
    if not (1 <= port <= 65535 and 2 <= users <= 40 and 1 <= rounds <= 10):
        raise ValueError("Invalid local workload")
    path = f"/api/v1/events/{UUID(event)}/availability"
    identities = iter(enumerate(tokens))
    gates = [Gate(users) for _ in range(rounds)]
    ready = Gate(users + 1)
    start = Event()
    finished = Gate(users + 1)
    samples: list[tuple[str, int, float, bool]] = []
    wins: list[tuple[int, str, str]] = []
    cache: Counter[str] = Counter()

    class Customer(HttpUser):
        host = f"http://127.0.0.1:{port}"

        def read(self) -> None:
            with self.client.get(
                path,
                name="availability",
                timeout=10,
                allow_redirects=False,
                catch_response=True,
            ) as response:
                try:
                    body = response.json()
                    valid = (
                        response.status_code == 200
                        and body["event_id"] == event
                        and body["total"] == len(seats)
                        and body["disabled"] == body["confirmed"] == 0
                        and 0 <= body["held"] <= len(seats)
                        and body["available"] + body["held"] == len(seats)
                    )
                except (KeyError, ValueError, TypeError):
                    valid = False
                if not valid:
                    response.failure("Unexpected availability response")
                else:
                    cache[response.headers.get("X-Availability-Cache", "missing")] += 1

        def hold(self, user: int, token: str, seat: str) -> None:
            with self.client.post(
                "/api/v1/reservations",
                name="hold",
                json={"event_id": event, "seat_id": seat},
                headers={"Authorization": "Bearer " + token},
                timeout=10,
                allow_redirects=False,
                catch_response=True,
            ) as response:
                try:
                    body = response.json()
                    if response.status_code == 409 and body["code"] == "seat_taken":
                        response.success()
                        return
                    if (
                        response.status_code == 201
                        and body["status"] == "HELD"
                        and body["seat_id"] == seat
                    ):
                        wins.append((user, seat, str(UUID(body["id"]))))
                        return
                except (KeyError, ValueError, TypeError, AttributeError):
                    pass
                response.failure("Unexpected hold response")

        @task
        def compete(self) -> None:
            user, token = next(identities)
            ready.wait()
            start.wait()
            for index, gate in enumerate(gates):
                for _ in range(3):
                    self.read()
                    gevent.sleep(0.1)
                gate.wait()
                self.hold(user, token, seats[index * 2 + user % 2])
            finished.wait()
            raise StopUser()

    env = Environment(user_classes=[Customer], catch_exceptions=False)
    runner = env.create_local_runner()

    @env.events.request.add_listener
    def record(
        name: str,
        response: Any,
        response_time: float,
        exception: Exception | None,
        **_: Any,
    ) -> None:
        samples.append(
            (name, response.status_code or 0, response_time, exception is not None)
        )

    try:
        with gevent.Timeout(105, TimeoutError("Incomplete Locust workload")):
            runner.start(users, spawn_rate=5)
            ready.wait()
            started = perf_counter()
            start.set()
            finished.wait()
            elapsed = perf_counter() - started
    finally:
        runner.quit()
    return {"seconds": elapsed, "samples": samples, "wins": wins, "cache": dict(cache)}


if __name__ == "__main__":
    print(json.dumps(run(**json.load(sys.stdin))))

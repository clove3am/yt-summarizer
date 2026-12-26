from app.stagger import StaggerGate


class FakeTime:
    """Deterministic clock whose sleep advances time instead of waiting."""

    def __init__(self, step: float = 3.0) -> None:
        self.now = 0.0
        self.step = step
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now

    def random(self, low: float, high: float) -> float:
        return low + self.step if low + self.step <= high else high


def make_gate(time_source: FakeTime, low: float = 1, high: float = 10) -> StaggerGate:
    return StaggerGate(
        low,
        high,
        sleeper=time_source.sleep,
        clock=time_source.clock,
        random_source=time_source.random,
    )


async def test_first_lookup_starts_immediately():
    fake = FakeTime()
    gate = make_gate(fake)
    assert await gate.wait() == 0.0
    assert fake.sleeps == []
    assert fake.now == 0.0


async def test_lookups_are_spaced_by_a_random_delay():
    fake = FakeTime(step=4.0)
    gate = make_gate(fake, 1, 10)

    await gate.wait()  # immediate; schedules the next slot 1+4=5s out
    waited = await gate.wait()

    assert waited == 5.0
    assert fake.sleeps == [5.0]
    assert fake.now == 5.0

    # The following lookup is spaced again from the previous start.
    waited = await gate.wait()
    assert waited == 5.0
    assert fake.now == 10.0


async def test_sparse_requests_do_not_wait_when_the_slot_has_passed():
    fake = FakeTime(step=2.0)
    gate = make_gate(fake, 1, 10)

    await gate.wait()
    fake.now += 60  # user came back a minute later

    assert await gate.wait() == 0.0
    assert fake.sleeps == []


async def test_random_source_receives_the_configured_bounds():
    fake = FakeTime(step=2.0)
    calls: list[tuple[float, float]] = []

    def record(low: float, high: float) -> float:
        calls.append((low, high))
        return 2.0

    gate = StaggerGate(1, 10, sleeper=fake.sleep, clock=fake.clock, random_source=record)
    await gate.wait()
    await gate.wait()

    assert calls == [(1.0, 10.0), (1.0, 10.0)]


async def test_zero_bounds_disable_the_gate():
    fake = FakeTime()
    gate = StaggerGate(0, 0, sleeper=fake.sleep, clock=fake.clock, random_source=fake.random)

    assert gate.enabled is False
    assert await gate.wait() == 0.0
    assert fake.sleeps == []


def test_bounds_are_normalised_and_clamped():
    assert StaggerGate(10, 2).bounds == (2.0, 10.0)
    assert StaggerGate(-5, 3).bounds == (0.0, 3.0)
    assert StaggerGate(0, 0).enabled is False

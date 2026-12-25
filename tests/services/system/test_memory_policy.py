"""Pure memory-manager decisions: pressure, release order, idle limits, worker caps."""
from core.models.memory_models import ConsumerUsage, MemorySettings, MemorySnapshot
from core.services.system import memory_policy as policy

GB = 1024 ** 3


def _snap(available_gb, consumers=(), total_gb=8, pressure="normal"):
    return MemorySnapshot(total=total_gb * GB, available=int(available_gb * GB),
                          used=int((total_gb - available_gb) * GB), consumers=tuple(consumers),
                          pressure=pressure)


def _model(cid, size_gb, priority=80, state="loaded", idle=0.0, role="chat", kind="model"):
    return ConsumerUsage(id=cid, label=cid, kind=kind, bytes=int(size_gb * GB), state=state,
                         idle_seconds=idle, priority=priority, idle_role=role,
                         can_release=priority >= 0)


def test_pressure_levels_and_hysteresis():
    settings = MemorySettings(reserve_percent=15)
    assert policy.pressure(_snap(4), settings) == "normal"
    assert policy.pressure(_snap(1.6), settings) == "elevated"     # 20% free < 25%
    assert policy.pressure(_snap(1.0), settings) == "critical"     # 12.5% < 15%
    # 16% free: no longer below the reserve, but stays critical until +3%.
    assert policy.pressure(_snap(1.28), settings, previous="critical") == "critical"
    assert policy.pressure(_snap(1.28), settings, previous="normal") == "elevated"
    assert policy.pressure(_snap(4), settings, swap_growth=300 * 1024 ** 2) == "elevated"


def test_release_order_skips_busy_protected_and_foreign():
    snapshot = _snap(1, [
        _model("llm:chat", 3, priority=80),
        _model("cache:pages", 0.2, priority=10, kind="cache", role=""),
        _model("llm:embed", 0.3, priority=60, state="in_use", role="embed"),
        _model("llm:other-app", 2, priority=-1, role=""),
        _model("spacy", 0.4, priority=40, role=""),
    ])
    plan = policy.plan_releases(snapshot, int(0.5 * GB), protect=["spacy"])
    assert [item[0] for item in plan] == ["cache:pages", "llm:chat"]
    assert plan[0][1] == "trim" and plan[1][1] == "unload"
    assert policy.plan_releases(snapshot, 0) == []


def test_bytes_to_free_keeps_reserve_and_room_for_new_work():
    settings = MemorySettings(reserve_percent=15)
    assert policy.bytes_to_free(_snap(4), settings) == 0
    needed = policy.bytes_to_free(_snap(1), settings, needed=1 * GB)
    assert needed == int(8 * GB * 0.15 + GB - GB)


def test_idle_limits_per_role():
    settings = MemorySettings(idle_minutes_chat=10, idle_minutes_embed=3)
    snapshot = _snap(4, [
        _model("llm:chat", 3, idle=11 * 60),
        _model("llm:embed", 0.3, idle=4 * 60, role="embed", priority=60),
        _model("llm:fresh", 1, idle=60),
        _model("llm:busy", 1, idle=99 * 60, state="in_use"),
    ])
    assert [item[0] for item in policy.idle_releases(snapshot, settings)] == ["llm:chat", "llm:embed"]
    assert policy.idle_releases(snapshot, MemorySettings(mode="off")) == []


def test_model_fit_and_worker_caps():
    settings = MemorySettings(reserve_percent=15)
    # gemma4:e2b on this 7 GB machine: ~6.7 GB does not fit in 2.4 GB free.
    assert not policy.fits(_snap(2.4, total_gb=7), settings, int(6.7 * GB))
    assert policy.fits(_snap(6, total_gb=16), settings, int(2 * GB))
    assert policy.worker_cap(_snap(4), settings, 200 * 1024 ** 2, 4) == 4
    # 1.6 GB free − 1.2 GB reserve = 0.4 GB → two 200 MB workers; less → one.
    assert policy.worker_cap(_snap(1.6), settings, 200 * 1024 ** 2, 4) == 2
    assert policy.worker_cap(_snap(1.3), settings, 200 * 1024 ** 2, 4) == 1
    assert policy.worker_cap(_snap(4, pressure="critical"), settings, 1, 4) == 1
    assert policy.worker_cap(_snap(4), MemorySettings(max_workers=2), 1, 4) == 2

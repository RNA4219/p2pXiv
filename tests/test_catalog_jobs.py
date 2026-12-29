"""仮想時刻で同期・再告知の優先順位と復帰条件を確かめる。"""

from catalog_dht import Pointer
from catalog_jobs import Announcement, Subscription, next_job


def notice(key, public=True):
    return Announcement(Pointer(key, "", 1, "a" * 40, "b" * 128), public)


def test_due_order_and_next_wakeup():
    own, first, second = notice("z"), notice("a"), notice("b")
    relays = [second, first]
    downloads = [Subscription("d", True), Subscription("c", True)]
    assert next_job(0, own, relays, downloads) == (own, None)
    own.success(0, "t0")
    assert next_job(0, own, relays, downloads) == (first, None)
    first.success(0, "t0")
    assert next_job(0, own, relays, downloads) == (second, None)
    second.success(0, "t0")
    assert next_job(0, own, relays, downloads) == (downloads[1], None)
    for job in downloads:
        job.success(0)
    assert next_job(60, own, relays, downloads) == (None, 1740)
    assert next_job(1800, own, relays, downloads) == (downloads[1], None)
    assert next_job(3600, own, relays, downloads) == (own, None)
    assert next_job(3600, None, [], []) == (None, None)


def test_sync_backoff_is_bounded_and_manual_reference_is_single_use():
    job = Subscription("k", True)
    now = 0
    for delay in [60, 120, 240, 480, 960, 1800, 1800]:
        job.fail(now, OSError("private filename"))
        job.request(now, None)
        assert next_job(now, None, [], [job]) == (None, delay)
        assert job.state == "retry" and "private" not in job.error
        now += delay
    ref = notice("k").pointer
    job.request(now - 1, ref)
    assert job.state == "queued" and job.pointer is ref
    job.success(now)
    assert job.pointer is None and job.failures == 0 and not job.error
    job.fail(now, ValueError())
    assert job.due == now + 60


def test_local_waits_for_explicit_sync_even_after_failure():
    job = Subscription("k", False)
    local = notice("k", False)
    assert next_job(0, local, [local], [job]) == (None, None)
    job.request(0, local.pointer)
    assert next_job(0, local, [local], [job]) == (job, None)
    job.fail(1, OSError())
    assert job.state == "error" and job.pointer is None
    assert next_job(1, local, [local], [job]) == (None, None)

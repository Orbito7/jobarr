import fcntl
import os


from jobarr import locks


def test_manual_session_active(tmp_path):
    p = tmp_path / "m.lock"
    assert locks.manual_session_active(str(p)) is False
    fd = os.open(p, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_SH)
    assert locks.manual_session_active(str(p)) is True
    os.close(fd)
    assert locks.manual_session_active(str(p)) is False


def test_manual_session_active_with_read_only_lock_file(tmp_path):
    # e.g. created by root via `docker exec -u 0`: still detected, not fail-open.
    p = tmp_path / "m.lock"
    p.touch()
    p.chmod(0o444)
    fd = os.open(p, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        assert locks.manual_session_active(str(p)) is True
    finally:
        os.close(fd)
    assert locks.manual_session_active(str(p)) is False

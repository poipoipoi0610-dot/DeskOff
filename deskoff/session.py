"""Persist the physical layout before switching. Verify reality before clearing recovery data."""
import sys
import time
import uuid
from .layout import DisplayError, Layout, matches, remote_views


def wait_layout(driver, wanted, restore):
    deadline = time.monotonic() + 6
    detail = ""
    while True:
        try:
            if matches(driver.read(), wanted, exact=restore):
                return
        except Exception as error:
            detail = str(error)
        if time.monotonic() >= deadline:
            raise DisplayError("系统报告的活动输出或显示排列与预期不符。" + detail)
        time.sleep(0.2)


def restore_locked(store, driver, scope, token=None):
    record = store.read(store.journal)
    if not record or (token and record["token"] != token):
        return False
    baseline = Layout.load(record["layout"])
    if baseline.backend != driver.name:
        raise DisplayError("请从原图形会话运行 restore。")
    wanted = baseline.active()
    try:
        already_restored = matches(driver.read(), wanted, exact=True)
    except Exception:
        # A vanished virtual head can leave the display server temporarily
        # unable to describe the current desktop. Still try the known layout.
        already_restored = False
    if not already_restored:
        if record["scope"] != scope:
            raise DisplayError("恢复快照属于另一个图形会话，请切回原桌面。")
        driver.apply(baseline, wanted, check=False, restore=True)
        wait_layout(driver, wanted, True)
    store.journal.unlink()
    return True


def enter_locked(store, driver, scope, pairs, start_guard):
    if store.read(store.journal):
        raise DisplayError("已有会话或待恢复的快照，请先运行 restore。")
    baseline = driver.read()
    wanted = remote_views(baseline, pairs)
    driver.apply(baseline, wanted, check=True, restore=False)
    # Re-check after validation in case the desktop manager or a hotplug raced us.
    if not matches(driver.read(), baseline.active(), exact=True):
        raise DisplayError("显示布局在预检期间发生变化，请重新运行。")
    token = uuid.uuid4().hex
    guard = start_guard(token)
    try:
        store.write(store.journal, {"token": token, "scope": scope, "layout": baseline.dump()})
        driver.apply(baseline, wanted, check=False, restore=False)
        wait_layout(driver, wanted, False)
    except BaseException:
        try:
            restore_locked(store, driver, scope, token)
        except Exception as rollback:
            print("恢复仍待重试，原快照已保留。", rollback, file=sys.stderr)
        finally:
            guard.stdin.close()
        raise
    return token, guard

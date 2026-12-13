"""TWAIN scanning without a scanner: structures, images, the scan job against a strict fake driver
(tests/fake_twain.py), the helper process, the app-side thread, and the real TWAIN manager of this PC.

Run: python tests/test_twain.py
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import fake_twain  # noqa: E402

from omrstudio.scanning import twain as T  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="omr-twain-"))
os.environ["LOCALAPPDATA"] = str(TMP / "localappdata")  # the helper's log goes here, not into the user's profile
os.environ["APPDATA"] = str(TMP / "appdata")


def make_pages(n: int, size=(585, 413)) -> list[str]:
    rng = np.random.default_rng(7)
    out = []
    for i in range(n):
        h, w = size[0] + (i % 3), size[1] + (i % 5)  # odd widths exercise the row padding
        img = rng.integers(0, 256, (h, w), dtype=np.uint8)
        cv2.putText(img, str(i + 1), (40, 120), cv2.FONT_HERSHEY_SIMPLEX, 3, 0, 8)
        path = TMP / f"page{i + 1}.png"
        cv2.imwrite(str(path), img)
        out.append(str(path))
    return out


PAGES = make_pages(12)


def same_image(a, b) -> bool:
    x = cv2.imdecode(np.fromfile(str(a), np.uint8), cv2.IMREAD_GRAYSCALE)
    y = cv2.imdecode(np.fromfile(str(b), np.uint8), cv2.IMREAD_GRAYSCALE)
    return x is not None and y is not None and x.shape == y.shape and bool((x == y).all())


def scan(cfg: dict, policy=None, timeout=60, **job_kw):
    """Run the scan job on its own thread with its own window (as in the helper process); this thread plays
    the app: it sees every event and may answer through ``policy(event, control, events)``."""
    out_dir = Path(tempfile.mkdtemp(dir=TMP, prefix="out-"))
    job = {"cmd": "scan", "source": "Fake DS-870", "out_dir": str(out_dir), "dpi": 200, "color": "gray",
           "feeder": True, "duplex": False}
    job.update(job_kw)
    ctl = T.Control(step_mode=bool(job.get("step_mode")))
    q: queue.Queue = queue.Queue()
    res: dict = {}

    def body():
        hwnd = T.create_hidden_window()
        entry = fake_twain.create(cfg)
        tw = T.Twain(entry, hwnd)
        res["fake"] = entry.fake
        try:
            res["pages"], res["error"] = T.run_scan(tw, job, ctl, q.put)
        except T.TwainError as e:
            res["pages"], res["error"] = 0, str(e)
        finally:
            tw.close()
            T.destroy_window(hwnd)
            q.put({"ev": "end"})

    th = threading.Thread(target=body, daemon=True)
    th.start()
    events: list = []
    t0 = time.monotonic()
    while True:
        ev = q.get(timeout=max(1.0, timeout - (time.monotonic() - t0)))
        if ev["ev"] == "end":
            break
        events.append(ev)
        if policy:
            policy(ev, ctl, events)
    th.join(10)
    res["events"], res["out_dir"], res["control"] = events, out_dir, ctl
    res["files"] = [e["path"] for e in events if e["ev"] == "page"]
    return res


def triplets(fake, dat, msg) -> int:
    return sum(1 for _dg, d, m in fake.calls if d == dat and m == msg)


def clean(res) -> bool:
    f = res["fake"]
    return not f.violations and f.state == 2


# ------------------------------------------------------------------ structures
def test_structures_match_twain_h():
    sizes = {T.TW_IDENTITY: 156, T.TW_VERSION: 42, T.TW_USERINTERFACE: 12, T.TW_CAPABILITY: 12, T.TW_ONEVALUE: 6,
             T.TW_ARRAY: 6, T.TW_ENUMERATION: 14, T.TW_RANGE: 22, T.TW_PENDINGXFERS: 6, T.TW_EVENT: 10,
             T.TW_STATUS: 4, T.TW_CALLBACK: 14, T.TW_IMAGEINFO: 42}
    for st, size in sizes.items():
        assert ctypes.sizeof(st) == size, (st.__name__, ctypes.sizeof(st))
    assert T.TW_USERINTERFACE.hParent.offset == 4 and T.TW_CAPABILITY.hContainer.offset == 4
    assert T.TW_ONEVALUE.Item.offset == 2 and T.TW_IDENTITY.ProductName.offset == 122


def test_values_round_trip():
    for ty, v in ((T.TWTY_FIX32, 200.0), (T.TWTY_FIX32, 72.5), (T.TWTY_FIX32, -1.25), (T.TWTY_BOOL, True),
                  (T.TWTY_BOOL, False), (T.TWTY_INT16, -1), (T.TWTY_INT32, -2), (T.TWTY_UINT16, 65535),
                  (T.TWTY_UINT32, 4_000_000_000)):
        assert T.unpack_item(ty, T.pack_item(ty, v)) == v, (ty, v)


def test_dib_to_bmp_every_pixel_format():
    gray = cv2.imread(PAGES[1], cv2.IMREAD_GRAYSCALE)  # width 414: rows need padding in every format
    for pixel, top_down in ((T.TWPT_GRAY, False), (T.TWPT_GRAY, True), (T.TWPT_RGB, False), (T.TWPT_BW, False)):
        bmp = T.dib_to_bmp(fake_twain.make_dib(gray, pixel, top_down))
        img = cv2.imdecode(np.frombuffer(bmp, np.uint8), cv2.IMREAD_GRAYSCALE)
        want = ((gray > 127) * 255).astype(np.uint8) if pixel == T.TWPT_BW else gray
        assert img is not None and img.shape == gray.shape and (img == want).all(), (pixel, top_down)
    dib = fake_twain.make_dib(gray, T.TWPT_GRAY)
    for bad in (dib[:30], dib[:2000], b"\0" * 60):
        try:
            T.dib_to_bmp(bad)
        except ValueError:
            continue
        raise AssertionError("a broken image must be refused")


# ------------------------------------------------------------- the scan job
def test_continuous_feeding_scans_the_whole_stack():
    res = scan({"pages": PAGES[:8]})
    assert res["error"] == "" and res["pages"] == 8 and len(res["files"]) == 8, res
    assert all(same_image(f, p) for f, p in zip(res["files"], PAGES)), "pages must arrive unchanged and in order"
    assert all(f.endswith(".bmp") for f in res["files"]) and not list(res["out_dir"].glob("*.part"))
    f = res["fake"]
    assert clean(res), f.violations
    caps = f.caps
    assert caps[T.CAP_AUTOFEED] is True, "continuous feeding must be on"
    assert caps[T.CAP_XFERCOUNT] == -1 and caps[T.CAP_FEEDERENABLED] is True and caps[T.CAP_INDICATORS] is False
    assert caps[T.ICAP_PIXELTYPE] == T.TWPT_GRAY and caps[T.ICAP_BITDEPTH] == 8
    assert caps[T.ICAP_XRESOLUTION] == 200.0 and caps[T.ICAP_YRESOLUTION] == 200.0
    assert caps[T.ICAP_AUTODISCARDBLANKPAGES] == T.TWBP_DISABLE and caps[T.ICAP_AUTOSIZE] == T.TWAS_AUTO
    assert caps[T.CAP_DOUBLEFEEDDETECTION] == [T.TWDF_ULTRASONIC]
    assert caps[T.CAP_DOUBLEFEEDDETECTIONRESPONSE] == [T.TWDP_STOP]
    assert triplets(f, T.DAT_USERINTERFACE, T.MSG_ENABLEDS) == 1, "one scan session for the whole stack"
    statuses = [e["key"] for e in res["events"] if e["ev"] == "status"]
    assert statuses[0] == "Connecting to the scanner…" and "Scanner paused" not in statuses


def test_old_style_sources_and_unknown_page_counts():
    for cfg in ({"twain2": False, "count_mode": "unknown"}, {"count_mode": "nomedia"},
                {"twain2": False, "count_mode": "nomedia", "top_down": True}):
        res = scan(dict(cfg, pages=PAGES[:5]))
        assert res["error"] == "" and res["pages"] == 5 and clean(res), (cfg, res["error"], res["fake"].violations)
        assert all(same_image(f, p) for f, p in zip(res["files"], PAGES))


def test_colour_and_black_and_white():
    for color, pixel in (("color", T.TWPT_RGB), ("bw", T.TWPT_BW)):
        res = scan({"pages": PAGES[:2]}, color=color)
        assert res["pages"] == 2 and res["fake"].caps[T.ICAP_PIXELTYPE] == pixel and clean(res)
        assert T.ICAP_BITDEPTH not in res["fake"].caps
        img = cv2.imread(res["files"][0], cv2.IMREAD_GRAYSCALE)
        assert img is not None and img.shape[:2] == cv2.imread(PAGES[0], cv2.IMREAD_GRAYSCALE).shape


def test_pause_mode_waits_for_each_sheet_to_be_checked():
    released = {}

    def app(ev, ctl, events):
        if ev["ev"] == "page":
            n = ev["n"]

            def release():
                released[n] = time.monotonic()
                ctl.command({"cmd": "release"})

            threading.Timer(0.25 if n == 2 else 0.05, release).start()  # sheet 2 takes a while to check

    res = scan({"pages": PAGES[:4]}, policy=app, step_mode=True)
    f = res["fake"]
    assert res["pages"] == 4 and res["error"] == "" and clean(res), (res["error"], f.violations)
    for i in range(3):  # sheet i+2 is only transferred after sheet i+1 was released
        assert f.xfer_times[i + 1] >= released[i + 1], f"sheet {i + 2} came before sheet {i + 1} was checked"
    assert f.xfer_times[2] - f.xfer_times[1] >= 0.24
    assert f.caps[T.CAP_AUTOFEED] is True, "the scanner keeps feeding into its buffer while a sheet is checked"


def checked(on_page=None):
    """Pause mode as the app runs it: every sheet is released once it was read; ``on_page(n, ctl)`` may act first."""
    def app(ev, ctl, events):
        if ev["ev"] == "page":
            if on_page and on_page(ev["n"], ctl):
                return
            ctl.command({"cmd": "release"})
    return app


def test_hold_and_resume():
    marks = {}

    def at(n, ctl):
        if n == 2:  # the user presses Pause while sheet 2 is being read
            ctl.command({"cmd": "hold"})
            ctl.command({"cmd": "release"})

            def go():
                marks["resume"] = time.monotonic()
                ctl.command({"cmd": "resume"})

            threading.Timer(0.3, go).start()
            return True

    res = scan({"pages": PAGES[:4]}, policy=checked(at), step_mode=True)
    assert res["pages"] == 4 and clean(res)
    assert res["fake"].xfer_times[2] >= marks["resume"]
    assert any(e.get("key") == "Scanner paused" for e in res["events"])


def test_switching_pause_off_during_the_run():
    def app(ev, ctl, events):
        if ev["ev"] == "page" and ev["n"] == 1:
            ctl.command({"cmd": "step", "on": False})  # the user picks "Review at the end" while scanning

    res = scan({"pages": PAGES[:5]}, policy=app, step_mode=True)
    assert res["pages"] == 5 and res["error"] == "" and clean(res)


def stop_at(page):
    def at(n, ctl):
        if n == page:
            ctl.command({"cmd": "stop"})
            return True
    return checked(at)


def test_stop_keeps_the_sheets_already_inside_the_scanner():
    res = scan({"pages": PAGES[:10], "in_path": 2}, policy=stop_at(3), step_mode=True)
    f = res["fake"]
    assert res["pages"] == 5 and res["error"] == "" and clean(res), (res["pages"], res["error"], f.violations)
    assert triplets(f, T.DAT_PENDINGXFERS, T.MSG_STOPFEEDER) == 1


def test_stop_without_stop_feeder_warns_about_the_tray():
    res = scan({"pages": PAGES[:10], "no_stopfeeder": True}, policy=stop_at(3), step_mode=True)
    assert res["pages"] == 3 and res["error"] == T.MSG_STOP_UNSAFE and clean(res)
    assert triplets(res["fake"], T.DAT_PENDINGXFERS, T.MSG_RESET) >= 1


def test_stop_cuts_off_a_scanner_that_keeps_feeding():
    stack = PAGES * 3
    res = scan({"pages": stack, "in_path": 100, "count_mode": "unknown", "page_ms": 2}, policy=stop_at(2),
               step_mode=True)
    assert res["pages"] == 12 and clean(res), res["pages"]


def test_stop_while_connecting():
    def app(ev, ctl, events):
        if ev["ev"] == "status" and ev["key"].startswith("Connecting"):
            ctl.command({"cmd": "stop"})

    res = scan({"pages": PAGES[:3], "warmup_ms": 3000}, policy=app)
    assert res["pages"] == 0 and res["error"] == "" and clean(res)


def test_jams_and_double_feeds():
    res = scan({"pages": PAGES[:6], "fail_at": {"page": 4, "cc": T.TWCC_PAPERDOUBLEFEED}})
    assert res["pages"] == 3 and res["error"] == T.TWCC_MESSAGES[T.TWCC_PAPERDOUBLEFEED] and clean(res)
    res = scan({"pages": PAGES[:6], "fail_at": {"page": 1, "cc": T.TWCC_PAPERJAM}})
    assert res["pages"] == 0 and "jam" in res["error"].lower() and clean(res)
    res = scan({"pages": PAGES[:6], "fail_at": {"page": 2, "cc": 999}})
    assert res["pages"] == 1 and res["error"] == T.MSG_GENERAL and clean(res)


def test_empty_feeder():
    res = scan({"pages": PAGES[:3], "feeder_loaded": False})
    assert res["pages"] == 0 and res["error"] == T.MSG_EMPTY and clean(res)
    assert triplets(res["fake"], T.DAT_USERINTERFACE, T.MSG_ENABLEDS) == 0, "no scan is started"


def test_key_sheet_one_page_only():
    res = scan({"pages": PAGES[:5]}, max_pages=1, flatbed_fallback=True)
    f = res["fake"]
    assert res["pages"] == 1 and res["error"] == "" and clean(res), f.violations
    assert f.caps[T.CAP_AUTOFEED] is False and f.caps[T.CAP_XFERCOUNT] == 1 and f.sent == 1


def test_key_sheet_from_the_glass():
    glass = PAGES[7]
    res = scan({"pages": [], "feeder_loaded": False, "glass_page": glass}, max_pages=1, flatbed_fallback=True)
    assert res["pages"] == 1 and same_image(res["files"][0], glass) and clean(res), res
    assert res["fake"].caps[T.CAP_FEEDERENABLED] is False
    # a scanner that cannot tell whether the feeder is loaded: the first transfer fails, then the glass
    res = scan({"pages": [], "feeder_loaded": None, "glass_page": glass}, max_pages=1, flatbed_fallback=True)
    assert res["pages"] == 1 and res["error"] == "" and clean(res), (res["error"], res["fake"].violations)
    # a feeder-only scanner has no glass
    res = scan({"pages": [], "feeder_loaded": False, "no_glass": True}, max_pages=1, flatbed_fallback=True)
    assert res["pages"] == 0 and res["error"] == T.MSG_EMPTY and clean(res)


def test_scanners_without_optional_capabilities():
    missing = [T.ICAP_AUTOSIZE, T.CAP_DOUBLEFEEDDETECTION, T.CAP_INDICATORS, T.ICAP_AUTODISCARDBLANKPAGES,
               T.CAP_FEEDERENABLED, T.CAP_FEEDERLOADED]
    res = scan({"pages": PAGES[:3], "unsupported": missing})
    f = res["fake"]
    assert res["pages"] == 3 and res["error"] == "" and clean(res), (res["error"], f.violations)
    assert f.caps[T.ICAP_SUPPORTEDSIZES] == T.TWSS_A4, "without auto-size the page is A4"
    assert f.caps[T.CAP_DUPLEXENABLED] is False and f.caps[T.CAP_AUTOFEED] is True, \
        "a feeder-only scanner (no feeder switch) still gets the feeder settings"
    res = scan({"pages": PAGES[:3], "unsupported": missing + [T.CAP_AUTOFEED, T.CAP_PAPERDETECTABLE]})
    assert res["pages"] == 3 and res["error"] == "" and clean(res), "a scanner with almost no capabilities"


def test_paper_size_and_double_feed_settings():
    res = scan({"pages": PAGES[:1]}, paper="letter", double_feed=False)
    caps = res["fake"].caps
    assert caps[T.ICAP_AUTOSIZE] == T.TWAS_NONE and caps[T.ICAP_SUPPORTEDSIZES] == T.TWSS_USLETTER
    assert caps[T.CAP_DOUBLEFEEDDETECTION] == [] and T.CAP_DOUBLEFEEDDETECTIONRESPONSE not in caps
    res = scan({"pages": PAGES[:1]}, paper="driver")
    assert T.ICAP_AUTOSIZE not in res["fake"].caps and T.ICAP_SUPPORTEDSIZES not in res["fake"].caps


def test_scanner_that_cannot_be_opened_or_started():
    cases = [({"open_fail": T.TWCC_MAXCONNECTIONS}, T.MSG_IN_USE), ({"open_fail": T.TWCC_BUMMER}, T.MSG_CANT_OPEN),
             ({"open_fail": T.TWCC_NODS}, T.MSG_NO_DRIVER), ({"enable_fail": T.TWCC_CHECKDEVICEONLINE}, T.MSG_OFFLINE),
             ({"enable_fail": T.TWCC_BUMMER}, T.MSG_OFFLINE),
             ({"enable_fail": T.TWCC_INTERLOCK}, T.TWCC_MESSAGES[T.TWCC_INTERLOCK])]
    for cfg, msg in cases:
        res = scan(dict(cfg, pages=PAGES[:2]))
        assert res["pages"] == 0 and res["error"] == msg and clean(res), (cfg, res["error"], res["fake"].violations)
    res = scan({"pages": PAGES[:2]}, source="Some other scanner")
    assert res["error"] == T.MSG_NOT_FOUND and clean(res)


def test_scanner_window_two_stacks_then_closed():
    res = scan({"pages": PAGES[:3], "more_pages": PAGES[3:5], "ui_batches": 2}, show_ui=True)
    f = res["fake"]
    assert res["pages"] == 5 and res["error"] == "" and clean(res), (res["error"], f.violations)
    assert f.batches == 2 and T.CAP_INDICATORS not in f.caps
    assert triplets(f, T.DAT_USERINTERFACE, T.MSG_DISABLEDS) == 1


# ----------------------------------------------------- the helper process
def fake_env(cfg: dict | None) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    if cfg is not None:
        env["OMRSTUDIO_TWAIN_FAKE"] = str(ROOT / "tests" / "fake_twain.py")
        env["OMRSTUDIO_TWAIN_FAKE_CONFIG"] = json.dumps(cfg)
    return env


def worker(cfg: dict | None, job: dict, keep_open=True, timeout=60):
    """Run the helper like the app does; with keep_open the app stays until the helper says it is done."""
    proc = subprocess.Popen([sys.executable, "-m", "omrstudio.scanning.twain_worker"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, env=fake_env(cfg), cwd=str(TMP))
    proc.stdin.write((json.dumps(job) + "\n").encode())
    proc.stdin.flush()
    if not keep_open:
        proc.stdin.close()
    events = []
    t0 = time.monotonic()
    for line in proc.stdout:
        events.append(json.loads(line))
        if events[-1]["ev"] in ("done", "sources") or time.monotonic() - t0 > timeout:
            break
    if keep_open:
        proc.stdin.close()
    proc.wait(timeout)
    return proc.returncode, events


def test_helper_process_scans_and_reports():
    report = TMP / "report1.json"
    out_dir = TMP / "w1"
    code, events = worker({"pages": PAGES[:6], "report": str(report)},
                          {"cmd": "scan", "source": "Fake DS-870", "out_dir": str(out_dir), "dpi": 200,
                           "color": "gray", "feeder": True})
    pages = [e for e in events if e["ev"] == "page"]
    assert code == 0 and len(pages) == 6 and events[-1]["ev"] == "done" and events[-1]["pages"] == 6, events[-3:]
    assert events[-1]["error"] == "" and events[-1]["ppm"] > 0
    rep = json.loads(report.read_text(encoding="utf-8"))
    assert rep["violations"] == [] and rep["sent"] == 6
    assert all(same_image(e["path"], p) for e, p in zip(pages, PAGES))
    log_text = (TMP / "localappdata" / "OMR Studio" / "logs" / "twain.log").read_text(encoding="utf-8")
    assert "pages/min" in log_text and "negotiated" in log_text


def test_helper_process_closes_when_the_app_goes_away():
    # stdin closes right after the job (the app vanished): the helper stops at once, cleanly
    report = TMP / "report2.json"
    code, events = worker({"pages": PAGES[:10], "report": str(report), "page_ms": 80},
                          {"cmd": "scan", "source": "Fake DS-870", "out_dir": str(TMP / "w2")}, keep_open=False)
    rep = json.loads(report.read_text(encoding="utf-8"))
    assert code == 0 and events[-1]["ev"] == "done" and rep["violations"] == [] and rep["sent"] < 10, rep["sent"]


def test_helper_process_lists_the_real_twain_scanners():
    code, events = worker(None, {"cmd": "list"})
    assert code == 0 and events and events[-1]["ev"] == "sources" and isinstance(events[-1]["items"], list)
    print("   TWAIN scanners on this PC:", [i["name"] for i in events[-1]["items"]] or "none")


# ------------------------------------------------- the app-side thread (Qt)
_app = None


def run_thread(cfg: dict, on_page=None, limit=60, step_mode=False, **kw):
    """TwainScanThread with the fake driver in its helper process; returns (pages, error, page paths, thread)."""
    global _app
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

    from omrstudio.scanning import twain_thread

    _app = _app or QCoreApplication.instance() or QCoreApplication([])
    os.environ.update({k: v for k, v in fake_env(cfg).items() if k.startswith("OMRSTUDIO_")})
    out_dir = Path(tempfile.mkdtemp(dir=TMP, prefix="qt-"))
    th = twain_thread.TwainScanThread("Fake DS-870", out_dir, **kw)
    got, result = [], {}
    loop = QEventLoop()

    def page(path):
        got.append(path)
        if on_page:
            on_page(len(got), th)

    th.pageScanned.connect(page)
    th.finishedScan.connect(lambda n, err: (result.update(n=n, err=err), loop.quit()))
    th.step_mode = step_mode  # set before start, as LiveScan does
    th.start()
    QTimer.singleShot(int(limit * 1000), loop.quit)
    loop.exec()
    th.wait(5000)
    for k in ("OMRSTUDIO_TWAIN_FAKE", "OMRSTUDIO_TWAIN_FAKE_CONFIG"):
        os.environ.pop(k, None)
    return result.get("n"), result.get("err"), got, th


def test_app_thread_scans_a_stack():
    n, err, got, th = run_thread({"pages": PAGES[:5]})
    assert n == 5 and err == "" and len(got) == 5 and th.ppm > 0, (n, err)
    assert all(same_image(g, p) for g, p in zip(got, PAGES))


def test_app_thread_pause_mode_and_stop():
    def checked_then_stop(i, th):
        th.stop() if i == 3 else th.release()

    n, err, got, _ = run_thread({"pages": PAGES[:10], "in_path": 2}, on_page=checked_then_stop, step_mode=True)
    assert n == 5 and err == "" and len(got) == 5, (n, err)


def test_app_thread_driver_crash_is_reported_kindly():
    from omrstudio.scanning.twain_thread import MSG_CRASHED

    n, err, got, _ = run_thread({"pages": PAGES[:6], "crash_at": 3})
    assert n == 2 and err == MSG_CRASHED and len(got) == 2, (n, err)


def test_app_thread_ends_a_driver_that_hangs_after_stop():
    from omrstudio.scanning import twain_thread

    old = twain_thread.STOP_GRACE_S
    twain_thread.STOP_GRACE_S = 1.0
    try:
        t0 = time.monotonic()
        n, err, got, _ = run_thread({"pages": PAGES[:6], "hang_at": 2},
                                    on_page=lambda i, th: threading.Timer(0.2, th.stop).start())
        assert n == 1 and err == T.MSG_STOP_UNSAFE and time.monotonic() - t0 < 15, (n, err)
    finally:
        twain_thread.STOP_GRACE_S = old


def test_real_twain_manager_opens_and_closes():
    """Structures and calls against this PC's TWAINDSM.dll (no scanner is opened)."""
    try:
        entry = T.load_dsm()
    except T.TwainError:
        print("   (no TWAIN manager on this PC)")
        return
    hwnd = T.create_hidden_window()
    tw = T.Twain(entry, hwnd)
    try:
        tw.open_dsm()
        assert tw.state == 3 and tw.app.Id != 0 and tw.app.SupportedGroups & T.DF_DSM2
        for s in tw.sources():
            info = T.source_info(s)
            assert info["name"] and info["name"].isprintable() and info["protocol"][0] in "12", info
    finally:
        tw.close()
        T.destroy_window(hwnd)
    assert tw.state == 2


if __name__ == "__main__":
    t_start = time.monotonic()
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            t0 = time.monotonic()
            try:
                fn()
                print(f"ok   {name} ({time.monotonic() - t0:.1f}s)")
            except Exception as e:  # report every test, then fail
                failed += 1
                import traceback

                traceback.print_exc()
                print(f"FAIL {name}: {e!r}")
    print(f"{'FAILED' if failed else 'all passed'} in {time.monotonic() - t_start:.1f}s")
    sys.exit(1 if failed else 0)

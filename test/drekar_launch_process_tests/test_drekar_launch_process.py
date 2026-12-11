import subprocess
from pathlib import Path
import sys
import time
import drekar_launch_process
from multiprocessing import Process
import os
import threading

if sys.platform == "win32":
    import win32gui
    import win32con
    import win32process

def _send_shutdown_signal(proc):
    if sys.platform == "win32":
        # proc.send_signal(subprocess.signal.CTRL_C_EVENT)
        # Send WM_CLOSE to the window

        # Find all windows for process proc using pywin32
        

        windows = []
        print(proc.pid)
        # Use FindWindowsEx to find all WM_MESSAGE windows for the process
        hwnd_child_after = 0
        while True:
            hWnd = win32gui.FindWindowEx(win32con.HWND_MESSAGE, hwnd_child_after, None, None)
            if hWnd == 0:
                break
            pid = win32process.GetWindowThreadProcessId(hWnd)[1]
            if pid == proc.pid:
                windows.append(hWnd)
            hwnd_child_after = hWnd

        # Send WM_CLOSE to all windows
        print(windows)
        for hwnd in windows:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    
        # os.kill(proc.pid, subprocess.signal.CTRL_C_EVENT)
    else:
        os.kill(proc.pid, subprocess.signal.SIGINT)

def _wait_proc_exit(proc):
    # Process.join() returns at the timeout without raising
    proc.join(timeout=10)
    if proc.is_alive():
        proc.kill()
        proc.join()
        assert False, "Process did not exit in time"
    assert proc.exitcode == 0, f"Process exit code {proc.exitcode}"
        

def _sub_launch_wait_exit():
    drekar_launch_process.wait_exit()

def _run_wait_exit_proc():

    proc = Process(target=_sub_launch_wait_exit)
    proc.start()
    return proc

def test_drekar_launch_process_wait_exit():
    
    launch_proc = _run_wait_exit_proc()

    # TODO: check servers status

    time.sleep(5)

    _send_shutdown_signal(launch_proc)
    print("Sent shutdown")
    _wait_proc_exit(launch_proc)
    print("Process exited")

def _sub_launch_callback_exit():
    evt = threading.Event()
    drekar_launch_process.wait_exit_callback(lambda: evt.set())
    evt.wait()

def _run_callback_exit_proc():

    proc = Process(target=_sub_launch_callback_exit)
    proc.start()
    return proc

def test_drekar_launch_process_callback_exit():
    
    launch_proc = _run_callback_exit_proc()

    # TODO: check servers status

    time.sleep(5)

    _send_shutdown_signal(launch_proc)
    print("Sent shutdown")
    _wait_proc_exit(launch_proc)
    print("Process exited")

def _start_and_wait_ready(code):
    """Start code, which prints "ready" when it can take the signals, and wait for that line. Signals sent before,
    while Python is still starting, test the interpreter instead of this library: a KeyboardInterrupt at an
    arbitrary point of the startup can leave a lock held and hang the process."""
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    line = proc.stdout.readline()
    assert line.strip() == b"ready", f"Expected ready, got {line!r}"
    return proc


def _run_and_signal(code, sig):
    proc = _start_and_wait_ready(code)
    try:
        # wait_exit() installs its handlers just after printing ready
        time.sleep(0.5)
        proc.send_signal(sig)
        out, _ = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    return proc.returncode, out.decode(errors="replace")


import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
@pytest.mark.parametrize("call", ["wait_exit()", "wait_exit_callback()"])
def test_drekar_launch_process_posix_signals(sig, call):
    """wait_exit() and wait_exit_callback() return on SIGINT and SIGTERM instead of the process being terminated"""
    if call == "wait_exit()":
        code = ("import drekar_launch_process; print('ready', flush=True); "
                "drekar_launch_process.wait_exit(); print('returned')")
    else:
        code = ("import threading, drekar_launch_process; evt = threading.Event(); "
                "drekar_launch_process.wait_exit_callback(evt.set); print('ready', flush=True); evt.wait(); "
                "print('returned')")
    returncode, out = _run_and_signal(code, getattr(subprocess.signal, sig))
    assert returncode == 0 and "returned" in out, f"Return code {returncode}: {out}"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_drekar_launch_process_posix_signal_burst():
    """Many signals in a row do not deadlock wait_exit_callback(). The signal handler runs between bytecodes of the
    main thread: if it took a lock (Event.set()), a signal arriving while that lock is held would hang the process."""
    code = ("import threading, drekar_launch_process; evt = threading.Event(); "
            "drekar_launch_process.wait_exit_callback(evt.set); print('ready', flush=True); evt.wait(); "
            "print('returned', flush=True)")
    for i in range(15):
        proc = _start_and_wait_ready(code)
        try:
            # Vary when the burst lands in the main thread's wait
            time.sleep((i % 5) * 0.05)
            for j in range(200):
                try:
                    os.kill(proc.pid, subprocess.signal.SIGTERM if j % 2 else subprocess.signal.SIGINT)
                except ProcessLookupError:
                    break
            try:
                proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                assert False, f"The process hung on run {i}"
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_drekar_launch_process_posix_other_signal():
    """Another signal with a Python handler (it is written to the same wakeup fd) is not an exit request"""
    code = ("import signal, threading, drekar_launch_process; evt = threading.Event(); "
            "signal.signal(signal.SIGHUP, lambda s, f: print('hup', flush=True)); "
            "drekar_launch_process.wait_exit_callback(evt.set); print('ready', flush=True); evt.wait(); "
            "print('returned', flush=True)")
    proc = _start_and_wait_ready(code)
    try:
        proc.send_signal(subprocess.signal.SIGHUP)
        assert proc.stdout.readline().strip() == b"hup"
        time.sleep(1)
        assert proc.poll() is None, "SIGHUP made wait_exit_callback() return"
        proc.send_signal(subprocess.signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
        assert proc.returncode == 0 and b"returned" in out, f"Return code {proc.returncode}: {out!r}"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()

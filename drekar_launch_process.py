import sys
import atexit
import traceback
import threading

def wait_exit():

    #Wait for shutdown signal if running in service mode
    #print("Press Ctrl-C to quit...")
    if sys.platform == "win32":
        _win32_wait_exit()
    else:
        _posix_wait_exit()

def _posix_signal_pipe():
    """A pipe and a signal handler that writes a byte to it. The handler must not take a lock: it runs in the main
    thread between bytecodes, possibly while the main thread holds that lock (for example inside Event.wait()) or
    inside another run of the handler, and would deadlock. os.write() takes no Python lock."""
    import os
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    def handler(signum, frame):
        try:
            # The signal number, as the wakeup fd writes it
            os.write(write_fd, bytes([signum]))
        except OSError:
            # The pipe is full: a byte is already waiting
            pass
    return read_fd, write_fd, handler

def _posix_read_exit_signal(read_fd):
    """Wait until SIGINT or SIGTERM is written to the pipe. The wakeup fd also gets the numbers of other signals that
    have a Python handler (SIGCHLD, SIGHUP...): those are not an exit request."""
    import os
    import signal
    exit_signals = (int(signal.SIGINT), int(signal.SIGTERM))
    while True:
        data = os.read(read_fd, 512)
        if not data or any(b in exit_signals for b in data):
            return

def _posix_set_wakeup_fd(write_fd):
    """Make CPython's C signal handler write to the pipe. The Python handler alone can miss the signals: CPython runs
    it later in the main thread, and a signal arriving just before the main thread blocks in a C call (a lock wait,
    a read) is noted but does not wake it. The wakeup fd is written right away, from the thread the signal arrives
    in. There is only one wakeup fd per process: if another one is set (for example by asyncio's
    add_signal_handler()), keep it and rely on the Python handler. Returns True if the wakeup fd was set."""
    import signal
    try:
        old_fd = signal.set_wakeup_fd(write_fd, warn_on_full_buffer=False)
    except TypeError:
        # Python 3.6
        old_fd = signal.set_wakeup_fd(write_fd)
    if old_fd != -1:
        signal.set_wakeup_fd(old_fd)
        return False
    return True

def _posix_clear_wakeup_fd(write_fd):
    import signal
    old_fd = signal.set_wakeup_fd(-1)
    if old_fd not in (-1, write_fd):
        # Another wakeup fd was set since: keep it
        signal.set_wakeup_fd(old_fd)

def _posix_wait_exit():
    import os
    import signal
    signals = [signal.SIGTERM, signal.SIGINT]
    if threading.current_thread() is threading.main_thread():
        # Handle the signals in Python until one arrives. sigwait() alone does not work: the signals must be blocked
        # in every thread for sigwait() to receive them, otherwise SIGTERM terminates the process.
        read_fd, write_fd, handler = _posix_signal_pipe()
        old_handlers = {s: signal.signal(s, handler) for s in signals}
        wakeup_fd_set = _posix_set_wakeup_fd(write_fd)
        try:
            _posix_read_exit_signal(read_fd)
        finally:
            if wakeup_fd_set:
                _posix_clear_wakeup_fd(write_fd)
            for s, h in old_handlers.items():
                signal.signal(s, h if h is not None else signal.SIG_DFL)
            os.close(read_fd)
            os.close(write_fd)
    else:
        # signal.signal() only works in the main thread. Block the signals in this thread and wait for them; the
        # other threads must block them too.
        old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, signals)
        try:
            signal.sigwait(signals)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
    
def wait_exit_callback(callback):
    if sys.platform != "win32":
        import os
        # The pipe stays open for the life of the process: the handler stays installed
        read_fd, write_fd, signal_handler = _posix_signal_pipe()
    def t_func():
        try:
            
            #Wait for shutdown signal if running in service mode
            #print("Press Ctrl-C to quit...")
            if sys.platform == "win32":
                hwnd = _win32_create_message_hwnd()
                def _stop_loop():
                    _win32_post_hwnd_close(hwnd)
                try:
                    atexit.register(_stop_loop)
                    _win32_wait_message_hwnd(hwnd)
                finally:
                    try:
                        atexit.unregister(_stop_loop)
                    except Exception: pass
            else:
                _posix_read_exit_signal(read_fd)
        except Exception:
            traceback.print_exc()
        callback()
    
    # setDaemon() is deprecated
    t = threading.Thread(target=t_func, daemon=True)
    t.start()

    # Block signals in main thread
    if sys.platform != "win32":
        import signal
        # The C signal handler wakes the waiting thread through the pipe (the wakeup fd); the Python handler also
        # writes to it, in case another wakeup fd is set. The wakeup fd stays set for the life of the process.
        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)
        _posix_set_wakeup_fd(write_fd)

def wait_exit_stop_loop(loop): 
    wait_exit_callback(lambda: loop.call_soon_threadsafe(loop.stop))

if sys.platform == "win32":
    # https://gist.github.com/mouseroot/6128651
    import ctypes
    import ctypes.wintypes

    # Private instances of the DLLs, so the function types set here do not affect other users of ctypes.windll.
    # Handles and LRESULT are pointer sized: without restype and argtypes, ctypes would truncate them to 32 bit ints.
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ERROR_CLASS_ALREADY_EXISTS = 1410

    WNDPROCTYPE = ctypes.WINFUNCTYPE(ctypes.wintypes.LPARAM, ctypes.wintypes.HWND, ctypes.wintypes.UINT, 
                                     ctypes.wintypes.WPARAM, ctypes.wintypes.LPARAM)
    CtrlCHandlerRoutine = ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.DWORD)
    WM_DESTROY = 2
    WM_CLOSE = 16
    HWND_MESSAGE = ctypes.wintypes.HWND(-3)
    CTRL_C_EVENT = 0
    CTRL_BREAK_EVENT = 1
    CTRL_CLOSE_EVENT = 2

    _user32.CreateWindowExW.restype = ctypes.wintypes.HWND
    _user32.CreateWindowExW.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.LPCWSTR, ctypes.wintypes.LPCWSTR,
                                        ctypes.wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                        ctypes.wintypes.HWND, ctypes.wintypes.HMENU, ctypes.wintypes.HINSTANCE,
                                        ctypes.wintypes.LPVOID]
    _user32.DefWindowProcW.restype = ctypes.wintypes.LPARAM
    _user32.DefWindowProcW.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT, ctypes.wintypes.WPARAM,
                                       ctypes.wintypes.LPARAM]
    _user32.DestroyWindow.argtypes = [ctypes.wintypes.HWND]
    _user32.PostMessageW.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.UINT, ctypes.wintypes.WPARAM,
                                     ctypes.wintypes.LPARAM]
    _user32.GetMessageW.argtypes = [ctypes.POINTER(ctypes.wintypes.MSG), ctypes.wintypes.HWND, ctypes.wintypes.UINT,
                                    ctypes.wintypes.UINT]
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(ctypes.wintypes.MSG)]
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(ctypes.wintypes.MSG)]
    _user32.DispatchMessageW.restype = ctypes.wintypes.LPARAM
    _kernel32.GetModuleHandleW.restype = ctypes.wintypes.HMODULE
    _kernel32.GetModuleHandleW.argtypes = [ctypes.wintypes.LPCWSTR]

    class WNDCLASSEX(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint),
                    ("style", ctypes.c_uint),
                    ("lpfnWndProc", WNDPROCTYPE),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", ctypes.wintypes.HANDLE),
                    ("hIcon", ctypes.wintypes.HANDLE),
                    ("hCursor", ctypes.wintypes.HANDLE),
                    ("hBrush", ctypes.wintypes.HANDLE),
                    ("lpszMenuName", ctypes.wintypes.LPCWSTR),
                    ("lpszClassName", ctypes.wintypes.LPCWSTR),
                    ("hIconSm", ctypes.wintypes.HANDLE)]

    def _PyWndProcedure(hWnd, Msg, wParam, lParam):
        if Msg == WM_DESTROY:
            _user32.PostQuitMessage(0)
        elif Msg == WM_CLOSE:
            _user32.DestroyWindow(hWnd)
        else:
            return _user32.DefWindowProcW(hWnd, Msg, wParam, lParam)
        return 0

    WndProc = WNDPROCTYPE(_PyWndProcedure)

    def _ctrl_c_empty_handler(code):
        return True

    _ctrl_c_empty_handler_ptr = CtrlCHandlerRoutine(_ctrl_c_empty_handler)

    def _win32_wait_exit():
        hwnd = _win32_create_message_hwnd()
        _win32_wait_message_hwnd(hwnd)

    def _win32_create_message_hwnd():
        
        hInst = _kernel32.GetModuleHandleW(None)
        wclassName = 'drekar_message_window'
        wname = 'drekar_hidden_window'
        
        wndClass = WNDCLASSEX()
        wndClass.cbSize = ctypes.sizeof(WNDCLASSEX)
        wndClass.lpfnWndProc = WndProc
        wndClass.lpszClassName = wclassName
        wndClass.hInstance = hInst

        # The class stays registered after the first window: a second wait (for example wait_exit() after
        # wait_exit_callback()) reuses it
        regRes = _user32.RegisterClassExW(ctypes.byref(wndClass))
        assert regRes or ctypes.get_last_error() == ERROR_CLASS_ALREADY_EXISTS, \
            "Could not create win32 message wnd class"

        hWnd = _user32.CreateWindowExW( 0, wclassName, wname, 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None )
        assert hWnd, "Could not create win32 message hwnd"
        return hWnd

    def _win32_wait_message_hwnd(hWnd):


        # Install a ctrl-c handler to send WM_QUIT

        def ctrl_c_handler(code):
            if (code in (CTRL_C_EVENT, CTRL_BREAK_EVENT, CTRL_CLOSE_EVENT)):
                _win32_post_hwnd_close(hWnd)
            return True

        ctrl_c_handler_ptr = CtrlCHandlerRoutine(ctrl_c_handler)
        
        _kernel32.SetConsoleCtrlHandler(ctrl_c_handler_ptr, 1)
        try:
            msg = ctypes.wintypes.MSG()
            lpmsg = ctypes.pointer(msg)
            # GetMessage returns -1 on error
            while _user32.GetMessageW(lpmsg, None, 0, 0) > 0:
                _user32.TranslateMessage(lpmsg)
                _user32.DispatchMessageW(lpmsg)
        finally:
            # Keep ignoring Ctrl-C while the program shuts down. Remove this wait's handler: its function pointer is
            # freed when this function returns.
            _kernel32.SetConsoleCtrlHandler(_ctrl_c_empty_handler_ptr, 1)
            _kernel32.SetConsoleCtrlHandler(ctrl_c_handler_ptr, 0)

    def _win32_post_hwnd_close(hWnd):
        _user32.PostMessageW(hWnd,WM_CLOSE,0,0)

__all__ = ["wait_exit","wait_exit_callback","wait_exit_stop_loop"]
"""Background async event loop for discrete-time adapters.

Multiple audio-native adapters need to bridge synchronous adapter methods
(``connect``, ``run_tick``, ``disconnect``) with an asynchronous provider
layer.  This module provides a thin helper that manages a dedicated
``asyncio`` event loop running in a daemon thread and exposes a blocking
``run_coroutine`` method for scheduling work on it.
"""

import asyncio
import inspect
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Optional, TypeVar

from realbench.utils.errors import cleanup_steps

T = TypeVar("T")


class BackgroundAsyncLoop:
    """Manages a background thread running an asyncio event loop.

    Usage::

        bg = BackgroundAsyncLoop()
        bg.start()

        result = bg.run_coroutine(some_async_fn(), timeout=30.0)

        bg.stop()
    """

    def __init__(self, executor_workers: Optional[int] = None) -> None:
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._executor_workers = executor_workers
        self._state_lock = threading.RLock()
        self._ready = threading.Event()
        self._stopping = False
        self._startup_error = None

    @property
    def loop(self) -> Optional[asyncio.AbstractEventLoop]:
        """The underlying event loop, or ``None`` if not started."""
        return self._loop

    @property
    def is_running(self) -> bool:
        """``True`` when the background loop is alive and usable."""
        loop, thread = self._loop, self._thread
        return (
            not self._stopping
            and loop is not None
            and not loop.is_closed()
            and loop.is_running()
            and thread is not None
            and thread.is_alive()
        )

    def start(self) -> None:
        """Start the background thread and event loop.

        This is a no-op if the loop is already running.
        """

        def _run_loop() -> None:
            # Closing the runner also cancels tasks and joins codec executors.
            loop = None
            try:
                with asyncio.Runner() as runner:
                    loop = runner.get_loop()
                    with self._state_lock:
                        self._loop = loop
                    if self._executor_workers is not None:
                        loop.set_default_executor(
                            ThreadPoolExecutor(
                                max_workers=self._executor_workers,
                                thread_name_prefix="realbench-audio",
                            )
                        )
                    loop.call_soon(self._ready.set)
                    loop.run_forever()
            except BaseException as error:
                self._startup_error = error
            finally:
                with self._state_lock:
                    if self._loop is loop:
                        self._loop = None
                self._ready.set()

        with self._state_lock:
            if self.is_running:
                return
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Background event loop is still shutting down")
            self._ready.clear()
            self._startup_error = None
            self._stopping = False
            self._thread = threading.Thread(target=_run_loop, daemon=True)
            self._thread.start()
        if not self._ready.wait(timeout=5):
            error = TimeoutError("Background event loop did not start")
            cleanup_steps([("event_loop_startup", self.stop)], primary=error)
            raise error
        if not self.is_running:
            raise RuntimeError(
                "Background event loop failed to start"
            ) from self._startup_error

    def stop(self) -> None:
        """Stop the background event loop and join the thread."""
        with self._state_lock:
            already_stopping = self._stopping
            self._stopping = True
            loop, thread = self._loop, self._thread
            if not already_stopping and loop is not None and not loop.is_closed():
                try:
                    loop.call_soon_threadsafe(loop.stop)
                except RuntimeError:
                    if not loop.is_closed():
                        raise
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
            if thread.is_alive():
                # Retain ownership, reject new work, and allow a later stop to
                # finish joining instead of starting a second loop/thread.
                raise TimeoutError("Background event loop did not stop")
        with self._state_lock:
            if thread is None or not thread.is_alive():
                if self._loop is loop:
                    self._loop = None
                if self._thread is thread:
                    self._thread = None

    def run_coroutine(self, coro: Any, timeout: float = 30.0) -> T:
        """Schedule *coro* on the background loop and block until it completes.

        Args:
            coro: An awaitable to execute on the background loop.
            timeout: Maximum seconds to wait for the result.

        Returns:
            The value returned by *coro*.

        Raises:
            RuntimeError: If the background loop is not running.
            Exception: Any exception raised by *coro*.
        """
        future = self.submit_coroutine(coro)
        try:
            return future.result(timeout=timeout)
        except TimeoutError as error:
            if not future.done():
                cleanup_steps([("timed_out_coroutine", future.cancel)], primary=error)
            raise

    def submit_coroutine(self, coro: Any) -> Future:
        """Schedule on the owned live loop, closing unscheduled coroutines."""
        try:
            with self._state_lock:
                if not self.is_running:
                    raise RuntimeError(
                        "BackgroundAsyncLoop is not running. Call start() first."
                    )
                return asyncio.run_coroutine_threadsafe(coro, self._loop)
        except BaseException:
            if inspect.iscoroutine(coro):
                coro.close()
            raise

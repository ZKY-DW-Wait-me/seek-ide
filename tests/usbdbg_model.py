"""Offline model of the CanMV/OpenMV USB debug protocol read path.

This module is a *pure Python model* used to pin down the expected behaviour of
the Qt/C++ OpenMV plugin before/while the real implementation is changed.  It
does NOT talk to a serial port, does NOT execute firmware, and is NOT the real
C++ driver.  Passing these tests proves only that the contract described below
is internally consistent and that the reference model satisfies it.

Expected contract (T10/T11 of the repair plan)
==============================================
* Every command produces exactly one terminal result with one of:
  ``Ok``, ``Partial``, ``TimedOut``, ``Cancelled``, ``Disconnected``.
  (The task plan calls ``TimedOut`` simply "Timeout"; the Qt enum is expected
  to be ``OpenMVPluginSerialPortResultStatus::TimedOut``.)
* ``Ok`` means the full ``responseLen`` bytes arrived.  Extra bytes read in the
  same poll are reported and discarded (they can desynchronise the stream; the
  caller must treat that as a protocol anomaly).
* ``Partial`` means some bytes arrived but the operation did not complete.
  For a recoverable, abortable text-buffer stall the result is marked
  ``ok=True`` and the port stays open (bounded drain first).  For a fatal
  overall-deadline expiry the result is marked ``ok=False`` and the port is
  closed.
* ``TimedOut`` means no usable response was obtained (or a frame-dump chunk
  stalled); a frame-dump timeout always discards the partial chunk and keeps
  the port open after a bounded drain.
* ``Cancelled`` means the caller asked to cancel; the command returns quickly
  (at the next poll boundary), the partial response is discarded and the port
  is closed to resynchronise the byte stream.  A frame is never cut in the
  middle and reused; the whole frame attempt is discarded.
* ``Disconnected`` means the transport was lost / invalid before or during the
  command.  Disconnection is detected promptly rather than after the overall
  deadline.
* The overall deadline is fixed when the command starts and is NEVER extended
  by progress.  Only the idle/stall timer resets when bytes arrive.
* Frame-dump chunks use a short fixed stall budget (200 ms in the Qt code)
  instead of the general text-buffer stall budget.
* A frame is assembled from ``ceil(size / mtu)`` chunk commands.  Frames carry
  an ``epoch`` (connection/session generation) and a monotonically increasing
  ``generation`` (sequence).  Only a complete frame of the current epoch and
  generation is ever published; a partial or failed frame is never shown and
  its partial buffer is dropped.  Chunks from an old generation/epoch that
  arrive late are dropped and never pollute a new frame.
* A *normal* frame failure (chunk timeout, overflow, superseded assembly) does
  NOT clear the previous complete frame nor a pending decode result of that
  complete frame.  Only epoch invalidation - ``stop``/``invalidate``,
  disconnect, or reopen - bumps ``epoch``, clears the displayed frame and
  makes in-flight/queued decode results stale so they are never displayed.
* Frame-dump failure accounting is a per-session state (never static/global):
  a complete frame resets it, a new epoch resets it, and only a run of more
  than 10 consecutive failed frames (11th failure) is fatal.  A fatal session
  rejects further frame requests until it is reopened (new epoch).
* Decode mailbox: one decode in flight plus one pending slot; the pending slot
  keeps the newest frame (latest wins, older pending is dropped).  HISTORICAL
  R1-BEFORE SEMANTICS: this Python model still drops a completed result when a
  newer pending frame exists and dispatches pending instead.  Production
  OpenMVPluginIO::frameDecoded was fixed in R1 to display the completed
  current-session result first and then dispatch pending; this model is kept as
  a historical reference and is NOT production behavior.  A decode result is
  displayed only if its epoch is still current; results for an invalidated epoch
  are dropped.
* Cancellation: only shutdown/disconnect cancels the in-flight chunk (the
  worker closes the port to keep the byte stream in sync and returns
  ``Cancelled``).  ``stop`` only drops preview chunks that have not been sent
  yet; the in-flight chunk is allowed to reach its frame boundary.
* Resource budgets are validated before any chunk command is issued:
  dimension <= 8192, pixels <= 16 Mi, frame bytes <= 64 MiB, chunks <= 16384,
  MTU in [64, 4096] (default 4096; an invalid learned MTU is rejected and the
  previous bounded MTU is kept), TX buffer <= 16 MiB, max 10 tolerated
  consecutive frame failures per session.  A rejected request sends no
  FRAME_DUMP command and allocates no frame buffer.
* Wire format is unchanged: 0x30, opcode, 32-bit little-endian argument.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Protocol constants (mirror src/plugins/openmv/openmvpluginserialport.h and
# the budgets introduced in openmvpluginio.h)
# ---------------------------------------------------------------------------

USBDBG_CMD = 0x30
USBDBG_FRAME_SIZE = 0x81
USBDBG_FRAME_DUMP = 0x82
USBDBG_LEARN_MTU = 0x84
USBDBG_SCRIPT_RUNNING = 0x87
USBDBG_TX_BUF = 0x8F

#: SERIAL_COMMAND_MAX_RESPONSE_BYTES in the planned Qt change.
MAX_RESPONSE_BYTES = 64 * 1024 * 1024

#: OPENMV_MAX_* constants introduced in the planned Qt change.
MAX_FRAME_DIMENSION = 8192
MAX_FRAME_PIXELS = 16 * 1024 * 1024
MAX_FRAME_BYTES = 64 * 1024 * 1024
MAX_FRAME_CHUNKS = 16384
MAX_TX_BUFFER_BYTES = 16 * 1024 * 1024
DEFAULT_MTU = 4096
MIN_MTU = 64
MAX_MTU = 4096
MAX_FRAME_DUMP_FAILURES = 10

#: SERIAL_FRAME_DUMP_STALL_TIMEOUT in the planned Qt change.
FRAME_DUMP_STALL_MS = 200


# ---------------------------------------------------------------------------
# Virtual time and scripted transport
# ---------------------------------------------------------------------------


class VirtualClock:
    """Deterministic millisecond clock; no real sleeping and no threads."""

    def __init__(self, start_ms: int = 0) -> None:
        self.now_ms = start_ms
        self._timers: List[Tuple[int, int, Callable[[], None]]] = []
        self._seq = 0

    def schedule(self, at_ms: int, callback: Callable[[], None]) -> None:
        """Run ``callback`` when virtual time reaches ``at_ms``."""
        self._seq += 1
        self._timers.append((max(at_ms, self.now_ms), self._seq, callback))
        self._timers.sort(key=lambda item: (item[0], item[1]))

    def advance_to(self, target_ms: int) -> None:
        target_ms = max(target_ms, self.now_ms)
        while self._timers and self._timers[0][0] <= target_ms:
            at_ms, _, callback = self._timers.pop(0)
            self.now_ms = max(self.now_ms, at_ms)
            callback()
        self.now_ms = target_ms

    def advance(self, delta_ms: int) -> None:
        self.advance_to(self.now_ms + max(0, delta_ms))


@dataclass(frozen=True)
class PortEvent:
    """One scripted transport event: data becomes readable or link drops."""

    at_ms: int
    kind: str  # "data" | "disconnect"
    data: bytes = b""


def data_event(at_ms: int, payload: bytes) -> PortEvent:
    return PortEvent(at_ms=at_ms, kind="data", data=bytes(payload))


def disconnect_event(at_ms: int) -> PortEvent:
    return PortEvent(at_ms=at_ms, kind="disconnect")


class FakePort:
    """Scripted serial/TCP transport.

    ``events`` are delivered in time order by :meth:`wait_for_ready_read`.
    Reading is chunked exactly as scripted, which lets tests model short reads,
    slow trickles, silence, late bytes and link loss.
    """

    def __init__(
        self,
        clock: VirtualClock,
        events: Sequence[PortEvent] = (),
        *,
        open: bool = True,
        write_ok: bool = True,
        write_delay_ms: int = 0,
        name: str = "fake-usbdbg",
    ) -> None:
        self.clock = clock
        self.name = name
        self._events: List[PortEvent] = sorted(events, key=lambda event: event.at_ms)
        self._available = bytearray()
        self.written: List[bytes] = []
        self.wait_calls = 0
        self.wait_timeouts: List[int] = []
        self.closed = not open
        self.error = False
        self.write_ok = write_ok
        self.write_delay_ms = write_delay_ms
        self.read_bytes = 0

    # -- transport state ---------------------------------------------------

    @property
    def is_open(self) -> bool:
        return not self.closed and not self.error

    def open(self) -> None:
        self.closed = False
        self.error = False
        self._available.clear()

    def close(self) -> None:
        self.closed = True
        self._available.clear()

    # -- I/O ---------------------------------------------------------------

    def write(self, data: bytes) -> bool:
        """Write bytes; returns False on a failed/partial write."""
        if not self.is_open:
            return False
        self.written.append(bytes(data))
        if self.write_delay_ms > 0:
            self.clock.advance(self.write_delay_ms)
        if not self.write_ok:
            self.error = True
            return False
        return True

    def wait_for_ready_read(self, timeout_ms: int, clock: Optional[VirtualClock] = None) -> bool:
        """Block up to ``timeout_ms`` of virtual time for readable bytes."""
        clock = clock or self.clock
        self.wait_calls += 1
        self.wait_timeouts.append(timeout_ms)
        if not self.is_open:
            return False
        if self._available:
            return True
        target_ms = clock.now_ms + timeout_ms
        if self._events and self._events[0].at_ms <= target_ms:
            event = self._events.pop(0)
            clock.advance_to(event.at_ms)
            if not self.is_open:
                return False
            if event.kind == "data":
                self._available.extend(event.data)
                return True
            if event.kind == "disconnect":
                self.closed = True
                self.error = True
                self._available.clear()
                return False
            raise ValueError("unknown port event kind: %r" % (event.kind,))
        clock.advance_to(target_ms)
        return False

    def read_all(self) -> bytes:
        data = bytes(self._available)
        self._available.clear()
        self.read_bytes += len(data)
        return data


# ---------------------------------------------------------------------------
# Commands and results
# ---------------------------------------------------------------------------


class CommandStatus(str, Enum):
    """Terminal state of one command transaction."""

    OK = "Ok"
    PARTIAL = "Partial"
    TIMED_OUT = "TimedOut"  # the task plan calls this "Timeout"
    CANCELLED = "Cancelled"
    DISCONNECTED = "Disconnected"


Status = CommandStatus

ALL_RESULT_STATUSES = frozenset(
    {
        CommandStatus.OK,
        CommandStatus.PARTIAL,
        CommandStatus.TIMED_OUT,
        CommandStatus.CANCELLED,
        CommandStatus.DISCONNECTED,
    }
)


def build_command(opcode: int, arg: int = 0) -> bytes:
    """Wire format: 0x30, opcode, little-endian 32-bit argument."""
    return bytes((USBDBG_CMD, opcode & 0xFF)) + struct.pack("<I", arg & 0xFFFFFFFF)


def frame_dump_spec(chunk_size: int) -> "CommandSpec":
    """FRAME_DUMP command requesting ``chunk_size`` raw bytes."""
    return CommandSpec(opcode=USBDBG_FRAME_DUMP, response_len=chunk_size, arg=chunk_size)


def tx_buffer_spec(arg: int = 0, response_len: Optional[int] = None) -> "CommandSpec":
    """Abortable text-buffer command used to exercise stall/partial handling."""
    return CommandSpec(
        opcode=USBDBG_TX_BUF,
        response_len=0 if response_len is None else response_len,
        arg=arg,
        command_abort_ok=True,
    )


@dataclass(frozen=True)
class CommandSpec:
    """One request/response transaction."""

    opcode: int
    response_len: int
    arg: int = 0
    command_abort_ok: bool = False

    @property
    def is_frame_dump(self) -> bool:
        return self.opcode == USBDBG_FRAME_DUMP

    @property
    def command_bytes(self) -> bytes:
        return build_command(self.opcode, self.arg)


@dataclass(frozen=True)
class CommandResult:
    """The single terminal result emitted for a command."""

    spec: CommandSpec
    status: CommandStatus
    ok: bool
    data: bytes
    received_bytes: int
    expected_bytes: int
    elapsed_ms: int
    write_attempted: bool
    bytes_written: int
    port_open: bool
    stalled: bool = False
    frame_stalled: bool = False
    overall_expired: bool = False
    disconnected: bool = False
    cancelled: bool = False
    drain_bytes: int = 0
    extra_bytes_discarded: int = 0


class CancelToken:
    """Thread-safe cancellation flag in the real code; a plain flag in model."""

    def __init__(self) -> None:
        self._cancelled = False

    def request(self) -> None:
        self._cancelled = True

    def clear(self) -> None:
        self._cancelled = False

    @property
    def requested(self) -> bool:
        return self._cancelled


@dataclass(frozen=True)
class TimeoutConfig:
    """Timeout budgets for one command transaction (milliseconds)."""

    overall_ms: int = 5000
    idle_ms: int = 1000
    frame_dump_stall_ms: int = FRAME_DUMP_STALL_MS
    poll_ms: int = 10
    drain_quiet_ms: int = 50
    drain_max_ms: int = 300
    drain_max_bytes: int = 1024 * 1024


class CommandRunner:
    """Reference reader state machine for one request/response transaction.

    It mirrors the planned ``OpenMVPluginSerialPort_private::command`` loop:
    fixed overall deadline, idle/stall timer reset only on progress, 200 ms
    frame-dump stall, cancellation checked on every poll, bounded drain after
    recoverable stalls, and exactly one terminal result per call.
    """

    def __init__(self, timeouts: Optional[TimeoutConfig] = None) -> None:
        self.timeouts = timeouts or TimeoutConfig()

    def _drain(self, port: FakePort, clock: VirtualClock, cancel: CancelToken) -> int:
        """Bounded stale-byte drain after a frame/text stall.

        Returns the number of discarded bytes.  Does not read more than
        ``drain_max_bytes`` nor wait longer than ``drain_max_ms``.
        """
        timeouts = self.timeouts
        start_ms = clock.now_ms
        quiet_since_ms = clock.now_ms
        drained = 0
        while clock.now_ms - start_ms < timeouts.drain_max_ms:
            if cancel.requested or not port.is_open:
                break
            remaining = timeouts.drain_max_ms - (clock.now_ms - start_ms)
            poll_ms = max(1, min(timeouts.poll_ms, remaining))
            got = port.wait_for_ready_read(poll_ms, clock)
            if got:
                payload = port.read_all()
                if payload:
                    drained += len(payload)
                    quiet_since_ms = clock.now_ms
                    if drained >= timeouts.drain_max_bytes:
                        break
            else:
                if not port.is_open:
                    break
                if clock.now_ms - quiet_since_ms >= timeouts.drain_quiet_ms:
                    break
        return drained

    def run(
        self,
        spec: CommandSpec,
        port: FakePort,
        clock: VirtualClock,
        cancel: Optional[CancelToken] = None,
        on_result: Optional[Callable[[CommandResult], None]] = None,
    ) -> CommandResult:
        """Execute one command; the caller-provided sink is called exactly once."""
        timeouts = self.timeouts
        cancel = cancel if cancel is not None else CancelToken()
        start_ms = clock.now_ms
        response = bytearray()
        state = {
            "write_attempted": False,
            "bytes_written": 0,
            "stalled": False,
            "frame_stalled": False,
            "overall_expired": False,
            "disconnected": False,
            "cancelled": False,
            "drain_bytes": 0,
            "extra": 0,
        }

        def finish(status: CommandStatus, ok: bool, data: bytes = b"") -> CommandResult:
            cancel.clear()
            result = CommandResult(
                spec=spec,
                status=status,
                ok=ok,
                data=bytes(data),
                received_bytes=len(response),
                expected_bytes=spec.response_len,
                elapsed_ms=clock.now_ms - start_ms,
                write_attempted=state["write_attempted"],
                bytes_written=state["bytes_written"],
                port_open=port.is_open,
                stalled=state["stalled"],
                frame_stalled=state["frame_stalled"],
                overall_expired=state["overall_expired"],
                disconnected=state["disconnected"],
                cancelled=state["cancelled"],
                drain_bytes=state["drain_bytes"],
                extra_bytes_discarded=state["extra"],
            )
            if on_result is not None:
                on_result(result)
            return result

        # ---- validation before touching the wire -------------------------
        if spec.response_len < 0 or spec.response_len > MAX_RESPONSE_BYTES:
            state["disconnected"] = True
            if port.is_open:
                port.close()
            return finish(CommandStatus.DISCONNECTED, False)

        if not port.is_open:
            state["disconnected"] = True
            return finish(CommandStatus.DISCONNECTED, False)

        if cancel.requested:
            state["cancelled"] = True
            return finish(CommandStatus.CANCELLED, False)

        # ---- write --------------------------------------------------------
        state["write_attempted"] = True
        if not port.write(spec.command_bytes):
            state["bytes_written"] = 0
            state["disconnected"] = True
            port.close()
            return finish(CommandStatus.DISCONNECTED, False)
        state["bytes_written"] = len(spec.command_bytes)

        if cancel.requested:
            state["cancelled"] = True
            port.close()
            return finish(CommandStatus.CANCELLED, False)

        if not port.is_open:
            state["disconnected"] = True
            return finish(CommandStatus.DISCONNECTED, False)

        if spec.response_len == 0:
            # Write-only command (e.g. FB enable / reset): success once the
            # request bytes left the host.  Per-command waits are bounded.
            return finish(CommandStatus.OK, True)

        # ---- read loop -----------------------------------------------------
        expected = spec.response_len
        # The overall deadline starts when the read stage starts (after the
        # request bytes were written), matching the planned Qt command loop.
        # Result.elapsed_ms still covers the whole command for diagnostics.
        read_start_ms = clock.now_ms
        idle_since_ms = clock.now_ms
        disconnected = False
        cancelled = False
        stalled = False
        frame_stalled = False
        overall_expired = False

        while len(response) < expected:
            if cancel.requested:
                cancelled = True
                break

            elapsed_ms = clock.now_ms - read_start_ms
            remaining_ms = timeouts.overall_ms - elapsed_ms
            if remaining_ms <= 0:
                overall_expired = True
                break

            poll_ms = max(1, min(timeouts.poll_ms, remaining_ms))
            got = port.wait_for_ready_read(poll_ms, clock)

            if not port.is_open:
                disconnected = True
                break

            if got:
                payload = port.read_all()
                if payload:
                    response.extend(payload)
                    # Only the idle timer resets on progress.  The overall
                    # deadline (start_ms + overall_ms) is never extended.
                    idle_since_ms = clock.now_ms

            if len(response) >= expected:
                break

            idle_ms = clock.now_ms - idle_since_ms
            if spec.is_frame_dump and idle_ms >= timeouts.frame_dump_stall_ms:
                frame_stalled = True
                break
            if spec.command_abort_ok and (not spec.is_frame_dump) and idle_ms >= timeouts.idle_ms:
                stalled = True
                break

        if cancel.requested:
            cancelled = True

        if not cancelled and len(response) < expected:
            if clock.now_ms - read_start_ms >= timeouts.overall_ms:
                overall_expired = True

        state["overall_expired"] = overall_expired
        state["stalled"] = stalled
        state["frame_stalled"] = frame_stalled

        # ---- resolve exactly one terminal state ---------------------------
        if disconnected:
            state["disconnected"] = True
            port.close()
            return finish(CommandStatus.DISCONNECTED, False)

        if cancelled:
            state["cancelled"] = True
            # Close the transport so a late/partial chunk cannot be mistaken
            # for the start of the next command; the frame attempt is dropped.
            port.close()
            return finish(CommandStatus.CANCELLED, False)

        if len(response) >= expected:
            if len(response) > expected:
                state["extra"] = len(response) - expected
            return finish(CommandStatus.OK, True, bytes(response[:expected]))

        if spec.is_frame_dump:
            # Frame chunk did not complete: discard late bytes (bounded), keep
            # the port open, and report an explicit timeout.  The caller must
            # discard the whole frame; partial bytes never become a result.
            state["drain_bytes"] = self._drain(port, clock, cancel)
            return finish(CommandStatus.TIMED_OUT, False, bytes(response))

        if stalled and spec.command_abort_ok:
            # Recoverable text-buffer stall: keep the port open and return the
            # bytes received so far as an explicit, ok=True partial result.
            state["drain_bytes"] = self._drain(port, clock, cancel)
            return finish(CommandStatus.PARTIAL, True, bytes(response))

        port.close()
        if len(response) == 0:
            return finish(CommandStatus.TIMED_OUT, False)
        return finish(CommandStatus.PARTIAL, False, bytes(response))


# ---------------------------------------------------------------------------
# Frame budgeting, chunk planning and assembly
# ---------------------------------------------------------------------------


class FrameRejected(ValueError):
    """A frame request violates a protocol/resource budget."""


class FrameFailureLimit(FrameRejected):
    """Too many consecutive frame failures in this session/epoch."""


@dataclass(frozen=True)
class FrameBudget:
    max_dimension: int = MAX_FRAME_DIMENSION
    max_pixels: int = MAX_FRAME_PIXELS
    max_bytes: int = MAX_FRAME_BYTES
    max_chunks: int = MAX_FRAME_CHUNKS
    min_mtu: int = MIN_MTU
    max_mtu: int = MAX_MTU
    default_mtu: int = DEFAULT_MTU
    max_dump_failures: int = MAX_FRAME_DUMP_FAILURES


def frame_size_bytes(width: int, height: int, bpp: int, budget: Optional[FrameBudget] = None) -> int:
    """Validate a compressed (JPEG/PNG) frame header and return its byte size.

    Mirrors the planned ``getImageSize(w, h, bpp, true, PIXFORMAT_JPEG)``
    hardening: dimensions, pixel count and byte size are all bounded before any
    allocation or chunk command.  ``bpp`` carries the compressed byte count.
    """
    budget = budget or FrameBudget()
    if not isinstance(width, int) or not isinstance(height, int) or not isinstance(bpp, int):
        raise FrameRejected("invalid_dimensions")
    if width <= 0 or height <= 0 or width > budget.max_dimension or height > budget.max_dimension:
        raise FrameRejected("invalid_dimensions")
    if width * height > budget.max_pixels:
        raise FrameRejected("frame_pixels_over_budget")
    if bpp <= 0:
        raise FrameRejected("invalid_frame_size")
    if bpp > budget.max_bytes:
        raise FrameRejected("frame_bytes_over_budget")
    return bpp


def validate_frame_size(expected_size: int, budget: Optional[FrameBudget] = None) -> int:
    budget = budget or FrameBudget()
    if not isinstance(expected_size, int) or expected_size <= 0:
        raise FrameRejected("invalid_frame_size")
    if expected_size > budget.max_bytes:
        raise FrameRejected("frame_bytes_over_budget")
    return expected_size


def normalize_mtu(value: int, budget: Optional[FrameBudget] = None) -> Tuple[int, bool, str]:
    """Validate a learned MTU.

    Returns ``(effective_mtu, accepted, reason)``.  An out-of-range/learned
    value is rejected (the returned effective value is the bounded default for
    standalone callers); chunk requests are never allowed to exceed
    ``budget.max_mtu``.  :meth:`DebugSession.apply_learned_mtu` keeps the
    previous bounded MTU on rejection, matching OpenMVPluginIO.
    """
    budget = budget or FrameBudget()
    if isinstance(value, int) and (not isinstance(value, bool)) and budget.min_mtu <= value <= budget.max_mtu:
        return value, True, ""
    return budget.default_mtu, False, "mtu_out_of_range"


def plan_chunks(
    expected_size: int,
    mtu: int = DEFAULT_MTU,
    budget: Optional[FrameBudget] = None,
) -> List[int]:
    """Split a frame into FRAME_DUMP chunk sizes; every chunk is 1..mtu."""
    budget = budget or FrameBudget()
    validate_frame_size(expected_size, budget)
    if not isinstance(mtu, int) or isinstance(mtu, bool) or mtu < budget.min_mtu or mtu > budget.max_mtu:
        raise FrameRejected("mtu_out_of_range")
    full_chunks, remainder = divmod(expected_size, mtu)
    chunk_count = full_chunks + (1 if remainder else 0)
    if chunk_count > budget.max_chunks:
        raise FrameRejected("frame_chunks_over_budget")
    chunks = [mtu] * full_chunks
    if remainder:
        chunks.append(remainder)
    if sum(chunks) != expected_size or any(chunk <= 0 or chunk > mtu for chunk in chunks):
        raise FrameRejected("invalid_chunk_plan")
    return chunks


@dataclass(frozen=True)
class Frame:
    """A complete, validated frame.  ``generation`` is the frame sequence."""

    epoch: int
    generation: int
    width: int
    height: int
    bpp: int
    expected_size: int
    data: bytes

    def __post_init__(self) -> None:
        if len(self.data) != self.expected_size:
            raise ValueError("frame data length does not match expected size")


@dataclass(frozen=True)
class FrameEvent:
    """Frame-level lifecycle event (started / ready / failed / rejected)."""

    kind: str
    epoch: int
    generation: int
    reason: str = ""
    data_len: int = 0
    frame: Optional[Frame] = None


@dataclass
class _PendingFrame:
    epoch: int
    generation: int
    width: int
    height: int
    bpp: int
    expected_size: int
    buffer: bytearray = field(default_factory=bytearray)


class FrameAssembler:
    """Frame assembly with epoch/generation isolation and failure accounting.

    Invariants:
    * Only a complete frame of the current epoch/generation is published.
    * A partial/failed frame is never published; its buffer is dropped.  The
      previous complete frame of the same epoch stays visible until a newer
      complete frame replaces it or the epoch is invalidated.
    * Chunks from stale generations/epochs are dropped and counted.
    * Failure count is a per-session member (never a static/global), resets on
      a successful frame and on a new epoch, and only more than 10 consecutive
      failures is fatal.
    """

    def __init__(self, budget: Optional[FrameBudget] = None, epoch: int = 1) -> None:
        self.budget = budget or FrameBudget()
        self.epoch = epoch
        self.generation = 0
        self.current: Optional[_PendingFrame] = None
        self.visible: Optional[Frame] = None
        self.events: List[FrameEvent] = []
        self.dump_failures = 0
        self.stale_chunks = 0
        self.stale_bytes = 0

    @property
    def failure_limit_reached(self) -> bool:
        # More than 10 consecutive failures is fatal; the 11th failure trips it.
        return self.dump_failures > self.budget.max_dump_failures

    def _fail_current(self, reason: str, *, count_failure: bool = True) -> bool:
        current = self.current
        self.current = None
        # NOTE: the previous *complete* frame stays visible.  A failed/partial
        # frame is never published, and its buffer is dropped here.  Only an
        # epoch change (stop/invalidate/disconnect/reopen) clears visible.
        if current is None:
            return False
        if count_failure:
            self.dump_failures += 1
        self.events.append(
            FrameEvent(
                kind="failed",
                epoch=current.epoch,
                generation=current.generation,
                reason=reason,
                data_len=len(current.buffer),
            )
        )
        return True

    def new_epoch(self, reason: str = "session_epoch_changed") -> int:
        """Invalidate the current frame when the connection/session changes."""
        self._fail_current(reason, count_failure=False)
        self.visible = None
        self.dump_failures = 0
        self.epoch += 1
        self.current = None
        return self.epoch

    def reject(self, reason: str, *, failure_limit: bool = False) -> int:
        """Reject a frame request before any chunk command is sent."""
        self._fail_current("superseded_by_rejected", count_failure=False)
        self.generation += 1
        self.events.append(
            FrameEvent(
                kind="rejected",
                epoch=self.epoch,
                generation=self.generation,
                reason=reason,
            )
        )
        return self.generation

    def begin(self, width: int, height: int, bpp: int, expected_size: Optional[int] = None) -> int:
        """Start a new frame generation; validates budgets unless size given."""
        if self.failure_limit_reached:
            raise FrameFailureLimit("frame_dump_failure_limit")
        if expected_size is None:
            expected_size = frame_size_bytes(width, height, bpp, self.budget)
        else:
            validate_frame_size(expected_size, self.budget)
            if width <= 0 or height <= 0 or width > self.budget.max_dimension or height > self.budget.max_dimension:
                raise FrameRejected("invalid_dimensions")
            if width * height > self.budget.max_pixels:
                raise FrameRejected("frame_pixels_over_budget")
        if self.current is not None:
            # An unfinished frame is being replaced; it can never be shown.
            # A new frame-size header is a normal reset of the assembly, not a
            # device failure, so it does not consume the failure budget.
            self._fail_current("superseded", count_failure=False)
        self.generation += 1
        self.current = _PendingFrame(
            epoch=self.epoch,
            generation=self.generation,
            width=width,
            height=height,
            bpp=bpp,
            expected_size=expected_size,
        )
        self.events.append(FrameEvent(kind="started", epoch=self.epoch, generation=self.generation))
        return self.generation

    def feed(self, generation: int, chunk: bytes) -> Optional[Frame]:
        """Append a chunk; returns the Frame exactly when it completes."""
        payload = bytes(chunk)
        current = self.current
        if current is None or generation != current.generation or current.epoch != self.epoch:
            self.stale_chunks += 1
            self.stale_bytes += len(payload)
            return None
        if not payload:
            return None
        if len(current.buffer) + len(payload) > current.expected_size:
            self._fail_current("overflow", count_failure=True)
            return None
        current.buffer.extend(payload)
        if len(current.buffer) == current.expected_size:
            frame = Frame(
                epoch=current.epoch,
                generation=current.generation,
                width=current.width,
                height=current.height,
                bpp=current.bpp,
                expected_size=current.expected_size,
                data=bytes(current.buffer),
            )
            self.current = None
            self.visible = frame
            self.dump_failures = 0
            self.events.append(
                FrameEvent(
                    kind="ready",
                    epoch=frame.epoch,
                    generation=frame.generation,
                    data_len=len(frame.data),
                    frame=frame,
                )
            )
            return frame
        return None

    def fail(self, generation: int, reason: str = "failed") -> bool:
        """Abort the current frame generation; late chunks are then stale."""
        current = self.current
        if current is None or generation != current.generation:
            return False
        return self._fail_current(reason, count_failure=True)


@dataclass(frozen=True)
class DecodeJob:
    """One decode request handed to the worker; identifies epoch + sequence."""

    epoch: int
    generation: int
    payload: bytes = b""


@dataclass(frozen=True)
class DecodeResult:
    """A decoded image ready for the GUI thread."""

    epoch: int
    generation: int
    image: str


class DecodeMailbox:
    """Decode result mailbox: 1 in-flight + 1 pending, latest pending wins.

    * A ``DecodeJob`` is submitted for every complete frame.  While one decode
      is in flight, a newer frame may occupy the single pending slot; an older
      pending job is dropped (latest frame wins).
    * ``complete()`` accepts a worker result only when it belongs to the
      in-flight job AND its epoch is still current.  Stale results are counted
      and dropped, never displayed.  HISTORICAL R1-BEFORE SEMANTICS: if a newer
      frame is already pending when the in-flight decode completes, the older
      completed result is dropped (latest wins) and the pending job is
      dispatched instead.  Production ``OpenMVPluginIO::frameDecoded`` was fixed
      in R1 to display the completed current-session result first and then
      dispatch the pending frame; this model is not production behavior.
    * ``invalidate(new_epoch)`` clears the displayed image and drops pending
      work; an in-flight result from the old epoch will be dropped when it
      arrives.  New work can be queued behind the stale in-flight slot.
    """

    def __init__(self, epoch: int = 1) -> None:
        self.epoch = epoch
        self.in_flight: Optional[DecodeJob] = None
        self.pending: Optional[DecodeJob] = None
        self.displayed: Optional[DecodeResult] = None
        self.displayed_history: List[DecodeResult] = []
        self.dropped_pending = 0
        self.dropped_completed = 0
        self.stale_results_dropped = 0

    def submit(self, job: DecodeJob) -> bool:
        """Queue a decode job; returns True when it starts immediately."""
        if job.epoch != self.epoch:
            self.stale_results_dropped += 1
            return False
        if self.in_flight is None:
            self.in_flight = job
            return True
        if self.pending is not None:
            self.dropped_pending += 1
        self.pending = job
        return False

    def _promote(self) -> None:
        if self.in_flight is None and self.pending is not None:
            job = self.pending
            self.pending = None
            if job.epoch == self.epoch:
                self.in_flight = job
            else:
                self.dropped_pending += 1

    def complete(self, epoch: int, generation: int, image: str) -> Optional[DecodeResult]:
        """Deliver a worker result; returns it if displayed, else None."""
        result = DecodeResult(epoch=epoch, generation=generation, image=image)
        in_flight = self.in_flight
        matches_in_flight = (
            in_flight is not None
            and in_flight.epoch == epoch
            and in_flight.generation == generation
        )
        if epoch != self.epoch:
            # Result of an invalidated epoch: never display, but free the
            # worker slot so pending work from the current epoch can start.
            self.stale_results_dropped += 1
            if matches_in_flight:
                self.in_flight = None
                self._promote()
            return None
        if not matches_in_flight:
            # Unowned/duplicate/late result: never display.
            self.stale_results_dropped += 1
            return None
        if self.pending is not None:
            # HISTORICAL R1-BEFORE behavior: a newer frame is already waiting,
            # so this older completed result is dropped without being displayed.
            # Production OpenMVPluginIO was fixed in R1 to display the completed
            # current-session frame first, then dispatch pending; this model is
            # not production behavior (see tests/cpp for the production tests).
            self.dropped_completed += 1
            self.in_flight = None
            self._promote()
            return None
        self.displayed = result
        self.displayed_history.append(result)
        self.in_flight = None
        self._promote()
        return result

    def invalidate(self, new_epoch: int) -> None:
        """Bump epoch: old results become stale and the displayed image is gone."""
        if new_epoch <= self.epoch:
            new_epoch = self.epoch + 1
        self.epoch = new_epoch
        if self.pending is not None:
            self.pending = None
            self.dropped_pending += 1
        self.displayed = None


@dataclass
class FrameFetchResult:
    """High-level outcome of fetching one frame (plain status string)."""

    status: str
    reason: str = ""
    frame: Optional[Frame] = None
    frame_generation: int = 0
    commands: List[CommandResult] = field(default_factory=list)
    chunks_planned: int = 0
    failure_limit_reached: bool = False
    fatal: bool = False
    needs_reconnect: bool = False


class DebugSession:
    """Reference IO-layer state machine: frame header -> chunks -> assembly.

    Wires :class:`CommandRunner` and :class:`FrameAssembler` together the way
    the planned ``OpenMVPluginIO`` should drive them, including the decode
    mailbox and the two distinct cancellation paths:

    * shutdown/disconnect: the in-flight chunk is cancelled through
      :class:`CancelToken`; the transport closes the port and returns
      ``Cancelled``; the caller must :meth:`reopen` before the next frame.
    * preview stop: :meth:`stop_preview` only sets a cooperative flag; the
      in-flight chunk is allowed to finish at its frame boundary, unsent
      chunks are dropped, the epoch is invalidated so old decode results are
      not shown, and the next frame can start without reconnecting.

    The test seam ``between_chunks`` injects an asynchronous action exactly at
    a chunk/frame boundary (for example a stop request); transport
    cancellation is also exercised inside :class:`CommandRunner`.
    """

    def __init__(
        self,
        port: FakePort,
        clock: VirtualClock,
        timeouts: Optional[TimeoutConfig] = None,
        budget: Optional[FrameBudget] = None,
        cancel: Optional[CancelToken] = None,
    ) -> None:
        self.port = port
        self.clock = clock
        self.timeouts = timeouts or TimeoutConfig()
        self.budget = budget or FrameBudget()
        self.runner = CommandRunner(self.timeouts)
        self.assembler = FrameAssembler(self.budget)
        self.cancel = cancel or CancelToken()
        self.mailbox = DecodeMailbox(epoch=self.assembler.epoch)
        self.mtu = self.budget.default_mtu
        self.command_results: List[CommandResult] = []
        self.frame_results: List[FrameFetchResult] = []
        self.published_frames: List[Frame] = []
        self.fatal = False
        self.stop_requested = False

    # -- session/transport control -----------------------------------------

    @property
    def visible_frame(self) -> Optional[Frame]:
        return self.assembler.visible

    @property
    def epoch(self) -> int:
        return self.assembler.epoch

    def run(self, spec: CommandSpec) -> CommandResult:
        return self.runner.run(
            spec,
            self.port,
            self.clock,
            self.cancel,
            on_result=self.command_results.append,
        )

    def apply_learned_mtu(self, value: int) -> Tuple[bool, int, str]:
        """Validate LEARN_MTU result; invalid values keep the previous MTU."""
        mtu, accepted, reason = normalize_mtu(value, self.budget)
        # OpenMVPluginIO keeps the previous bounded MTU when a learned value is
        # out of range (initial value is the 4096 default), so chunk requests
        # never exceed a valid negotiated/bounded MTU.
        if accepted:
            self.mtu = mtu
            return True, mtu, ""
        return False, self.mtu, reason

    def _bump_epoch(self, reason: str) -> int:
        """Epoch++: drop assembly/decode state from the previous epoch."""
        epoch = self.assembler.new_epoch(reason)
        self.mailbox.invalidate(epoch)
        return epoch

    def invalidate(self, reason: str = "invalidated") -> int:
        """Stop/invalidate: epoch++ so old frames and decode results vanish."""
        self.cancel.clear()
        self.stop_requested = False
        return self._bump_epoch(reason)

    def stop_preview(self) -> None:
        """Cooperative preview stop; in-flight chunk finishes at its boundary."""
        self.stop_requested = True

    def complete_decode(self, epoch: int, generation: int, image: str) -> Optional[DecodeResult]:
        """Deliver a worker decode result into the mailbox/UI model."""
        return self.mailbox.complete(epoch, generation, image)

    def reopen(self) -> None:
        """Start a new connection epoch (after cancel/disconnect)."""
        self.cancel.clear()
        self.stop_requested = False
        self.port.open()
        self.mtu = self.budget.default_mtu
        self.fatal = False
        self._bump_epoch("reopened")

    def disconnect(self) -> None:
        """Transport loss: drop frame state and close the port."""
        self.cancel.clear()
        self.stop_requested = False
        self.port.close()
        self._bump_epoch("disconnected")

    # -- frame fetch --------------------------------------------------------

    def fetch_frame(
        self,
        width: int,
        height: int,
        bpp: int,
        *,
        expected_size: Optional[int] = None,
        between_chunks: Optional[Callable[[int], None]] = None,
    ) -> FrameFetchResult:
        """Fetch and assemble one frame; returns an explicit outcome."""
        try:
            return self._fetch_frame(
                width,
                height,
                bpp,
                expected_size=expected_size,
                between_chunks=between_chunks,
            )
        finally:
            # A stop request is consumed by the frame it interrupted; a stop
            # arriving after the final chunk does not poison the next frame.
            self.stop_requested = False

    def _record_frame_result(self, outcome: FrameFetchResult) -> FrameFetchResult:
        self.frame_results.append(outcome)
        return outcome

    def _stop_current_frame(
        self,
        generation: int,
        commands: List[CommandResult],
        chunks_planned: int,
    ) -> FrameFetchResult:
        """Cooperative stop at a frame boundary: in-flight work has finished."""
        self._bump_epoch("preview_stopped")
        return self._record_frame_result(
            FrameFetchResult(
                status="Stopped",
                reason="preview_stopped",
                frame_generation=generation,
                commands=commands,
                chunks_planned=chunks_planned,
            )
        )

    def _fail_frame(
        self,
        generation: int,
        index: int,
        result: CommandResult,
        commands: List[CommandResult],
        chunks_planned: int,
    ) -> FrameFetchResult:
        """Handle a non-Ok chunk result: drop the frame, classify recovery."""
        self.assembler.fail(generation, result.status.value)
        status = result.status.value
        needs_reconnect = False
        if result.status in (CommandStatus.CANCELLED, CommandStatus.DISCONNECTED):
            # Shutdown/disconnect: the transport already closed the port to keep
            # the byte stream in sync; epoch++ makes old decode results stale.
            # The next frame requires reopen()/reconnect.
            reason = "cancelled" if result.status is CommandStatus.CANCELLED else "disconnected"
            self._bump_epoch(reason)
            needs_reconnect = True
        fatal = False
        if self.assembler.failure_limit_reached:
            # More than 10 consecutive failed frames is fatal for preview.
            fatal = True
            self.fatal = True
            self.port.close()
            needs_reconnect = True
        return self._record_frame_result(
            FrameFetchResult(
                status=status,
                reason="chunk_%d_%s" % (index, status),
                frame_generation=generation,
                commands=commands,
                chunks_planned=chunks_planned,
                failure_limit_reached=self.assembler.failure_limit_reached,
                fatal=fatal,
                needs_reconnect=needs_reconnect,
            )
        )

    def _fetch_frame(
        self,
        width: int,
        height: int,
        bpp: int,
        *,
        expected_size: Optional[int] = None,
        between_chunks: Optional[Callable[[int], None]] = None,
    ) -> FrameFetchResult:
        if self.fatal or self.assembler.failure_limit_reached:
            generation = self.assembler.reject("frame_dump_failure_limit")
            return self._record_frame_result(
                FrameFetchResult(
                    status="Rejected",
                    reason="frame_dump_failure_limit",
                    frame_generation=generation,
                    failure_limit_reached=True,
                    fatal=True,
                    needs_reconnect=True,
                )
            )

        if not self.port.is_open:
            generation = self.assembler.reject("port_closed")
            return self._record_frame_result(
                FrameFetchResult(
                    status=CommandStatus.DISCONNECTED.value,
                    reason="port_closed",
                    frame_generation=generation,
                    failure_limit_reached=self.assembler.failure_limit_reached,
                    needs_reconnect=True,
                )
            )

        # Validate the header and plan all chunks BEFORE sending any command or
        # allocating a frame buffer.  A rejected request sends zero FRAME_DUMPs.
        try:
            size = expected_size if expected_size is not None else frame_size_bytes(width, height, bpp, self.budget)
            validate_frame_size(size, self.budget)
            chunks = plan_chunks(size, self.mtu, self.budget)
            generation = self.assembler.begin(width, height, bpp, expected_size=size)
        except FrameRejected as exc:
            limit = isinstance(exc, FrameFailureLimit)
            generation = self.assembler.reject(str(exc), failure_limit=limit)
            fatal = limit or self.assembler.failure_limit_reached
            return self._record_frame_result(
                FrameFetchResult(
                    status="Rejected",
                    reason=str(exc),
                    frame_generation=generation,
                    failure_limit_reached=fatal,
                    fatal=fatal,
                    needs_reconnect=fatal,
                )
            )

        commands: List[CommandResult] = []
        for index, chunk_size in enumerate(chunks):
            # Cooperative stop is honoured only at a frame/chunk boundary: a
            # chunk already in flight is allowed to finish, and unsent chunks
            # are dropped without touching the wire.
            if self.stop_requested:
                return self._stop_current_frame(generation, commands, len(chunks))
            if index > 0 and between_chunks is not None:
                between_chunks(index)
            if self.stop_requested:
                return self._stop_current_frame(generation, commands, len(chunks))

            result = self.run(frame_dump_spec(chunk_size))
            commands.append(result)

            if result.status is not CommandStatus.OK:
                return self._fail_frame(generation, index, result, commands, len(chunks))

            frame = self.assembler.feed(generation, result.data)
            if frame is not None:
                self.published_frames.append(frame)
                self.mailbox.submit(
                    DecodeJob(epoch=frame.epoch, generation=frame.generation, payload=frame.data)
                )
                return self._record_frame_result(
                    FrameFetchResult(
                        status=CommandStatus.OK.value,
                        frame=frame,
                        frame_generation=generation,
                        commands=commands,
                        chunks_planned=len(chunks),
                        failure_limit_reached=self.assembler.failure_limit_reached,
                    )
                )
            if self.assembler.current is None:
                # The assembler rejected an oversized chunk and dropped the frame.
                return self._record_frame_result(
                    FrameFetchResult(
                        status="Partial",
                        reason="frame_overflow",
                        frame_generation=generation,
                        commands=commands,
                        chunks_planned=len(chunks),
                        failure_limit_reached=self.assembler.failure_limit_reached,
                    )
                )

        # Chunk plan always sums to the expected size, so this is unreachable
        # unless the plan is buggy; fail closed rather than publish partial data.
        self.assembler.fail(generation, "incomplete")
        return self._record_frame_result(
            FrameFetchResult(
                status="Partial",
                reason="incomplete",
                frame_generation=generation,
                commands=commands,
                chunks_planned=len(chunks),
                failure_limit_reached=self.assembler.failure_limit_reached,
            )
        )

"""Offline protocol/timeout/frame-assembly tests for the CanMV IDE repair.

These tests exercise the pure-Python reference model in
``tests/usbdbg_model.py``.  They are OFFLINE MODEL TESTS: no serial port, no
firmware, no board, and no real C++ driver is involved.  Passing them proves
that the documented contract is satisfiable and pins the behaviour the Qt
changes must implement; hardware verification remains BLOCKED until a board is
available.
"""

from __future__ import annotations

import struct
import unittest

from usbdbg_model import (
    ALL_RESULT_STATUSES,
    DEFAULT_MTU,
    FRAME_DUMP_STALL_MS,
    MAX_FRAME_CHUNKS,
    MAX_FRAME_DIMENSION,
    MAX_FRAME_BYTES,
    MAX_FRAME_DUMP_FAILURES,
    MAX_FRAME_PIXELS,
    MAX_RESPONSE_BYTES,
    MAX_TX_BUFFER_BYTES,
    MIN_MTU,
    MAX_MTU,
    USBDBG_CMD,
    USBDBG_FRAME_DUMP,
    USBDBG_SCRIPT_RUNNING,
    USBDBG_TX_BUF,
    CancelToken,
    CommandResult,
    CommandRunner,
    CommandSpec,
    DecodeJob,
    DecodeMailbox,
    DebugSession,
    FakePort,
    FrameAssembler,
    FrameFailureLimit,
    FrameRejected,
    Status,
    TimeoutConfig,
    VirtualClock,
    build_command,
    data_event,
    disconnect_event,
    frame_dump_spec,
    frame_size_bytes,
    plan_chunks,
    tx_buffer_spec,
)

FAST = TimeoutConfig(
    overall_ms=500,
    idle_ms=150,
    frame_dump_stall_ms=200,
    poll_ms=10,
    drain_quiet_ms=50,
    drain_max_ms=300,
)

QUICK_IDLE = TimeoutConfig(
    overall_ms=500,
    idle_ms=100,
    frame_dump_stall_ms=200,
    poll_ms=10,
    drain_quiet_ms=50,
    drain_max_ms=300,
)


def pattern(length: int, seed: int = 1) -> bytes:
    """Deterministic non-repeating-ish payload bytes."""
    return bytes(((seed * 37 + i * 13) % 251) for i in range(length))


def split_payload(payload: bytes, chunks) -> list:
    parts = []
    offset = 0
    for size in chunks:
        parts.append(payload[offset:offset + size])
        offset += size
    assert offset == len(payload)
    return parts


def chunk_events(start_ms: int, gap_ms: int, payload_parts) -> list:
    events = []
    at_ms = start_ms
    for part in payload_parts:
        events.append(data_event(at_ms, part))
        at_ms += gap_ms
    return events


class DeadlineAndStallTests(unittest.TestCase):
    """Overall deadline, idle/stall, short reads, silence, disconnect."""

    def test_overall_deadline_is_not_reset_by_progress(self):
        # 10 bytes every 50 ms would finish 1000 bytes at ~5000 ms if the
        # overall deadline were reset on progress.  It must stop at 500 ms.
        clock = VirtualClock()
        events = [data_event(50 * i, b"x" * 10) for i in range(1, 10)]
        port = FakePort(clock, events)
        results = []
        res = CommandRunner(FAST).run(
            tx_buffer_spec(response_len=1000), port, clock, on_result=results.append
        )
        self.assertEqual(len(results), 1)
        self.assertIs(results[0], res)
        self.assertIs(res.status, Status.PARTIAL)
        self.assertFalse(res.ok)
        self.assertTrue(res.overall_expired)
        self.assertFalse(res.stalled)
        self.assertEqual(res.elapsed_ms, 500)
        self.assertEqual(res.received_bytes, 90)
        self.assertEqual(res.data, b"x" * 90)
        self.assertFalse(port.is_open)

    def test_slow_valid_response_completes_with_short_reads(self):
        clock = VirtualClock()
        payload = pattern(100, seed=3)
        events = [data_event(20 * i, payload[(i - 1) * 10:i * 10]) for i in range(1, 11)]
        port = FakePort(clock, events)
        res = CommandRunner(FAST).run(tx_buffer_spec(response_len=100), port, clock)
        self.assertIs(res.status, Status.OK)
        self.assertTrue(res.ok)
        self.assertEqual(res.data, payload)
        self.assertEqual(res.elapsed_ms, 200)
        self.assertEqual(res.received_bytes, 100)
        self.assertFalse(res.overall_expired)
        self.assertFalse(res.stalled)
        self.assertTrue(port.is_open)
        self.assertEqual(port.wait_calls, 20)
        self.assertTrue(all(timeout > 0 for timeout in port.wait_timeouts))

    def test_abortable_idle_stall_returns_partial_and_keeps_port(self):
        clock = VirtualClock()
        events = [data_event(10, b"x" * 40), data_event(200, b"okay")]
        port = FakePort(clock, events)
        runner = CommandRunner(QUICK_IDLE)
        res = runner.run(tx_buffer_spec(response_len=1000), port, clock)
        self.assertIs(res.status, Status.PARTIAL)
        self.assertTrue(res.ok)
        self.assertTrue(res.stalled)
        self.assertFalse(res.overall_expired)
        self.assertEqual(res.elapsed_ms, 160)  # 100 ms idle + 50 ms quiet drain
        self.assertEqual(res.received_bytes, 40)
        self.assertEqual(res.data, b"x" * 40)
        self.assertEqual(res.drain_bytes, 0)
        self.assertTrue(port.is_open)
        # The port stayed open, so the next command works on the same transport.
        res2 = runner.run(tx_buffer_spec(response_len=4), port, clock)
        self.assertIs(res2.status, Status.OK)
        self.assertEqual(res2.data, b"okay")
        self.assertEqual(res2.elapsed_ms, 40)
        self.assertTrue(port.is_open)

    def test_non_abortable_stall_waits_for_overall_deadline(self):
        clock = VirtualClock()
        port = FakePort(clock, [data_event(10, b"x" * 10)])
        spec = CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100)
        res = CommandRunner(FAST).run(spec, port, clock)
        self.assertIs(res.status, Status.PARTIAL)
        self.assertFalse(res.ok)
        self.assertTrue(res.overall_expired)
        self.assertFalse(res.stalled)
        self.assertEqual(res.elapsed_ms, 500)
        self.assertEqual(res.received_bytes, 10)
        self.assertFalse(port.is_open)

    def test_frame_dump_stall_uses_short_budget_and_recovers(self):
        clock = VirtualClock()
        events = [data_event(10, b"x" * 40), data_event(400, b"next")]
        port = FakePort(clock, events)
        runner = CommandRunner(FAST)
        res = runner.run(frame_dump_spec(1024), port, clock)
        self.assertIs(res.status, Status.TIMED_OUT)
        self.assertFalse(res.ok)
        self.assertTrue(res.frame_stalled)
        self.assertFalse(res.overall_expired)
        self.assertEqual(res.elapsed_ms, 260)  # 200 ms frame stall + 50 ms drain
        self.assertEqual(res.received_bytes, 40)
        self.assertEqual(res.data, b"x" * 40)
        self.assertEqual(res.drain_bytes, 0)
        self.assertTrue(port.is_open)
        res2 = runner.run(tx_buffer_spec(response_len=4), port, clock)
        self.assertIs(res2.status, Status.OK)
        self.assertEqual(res2.data, b"next")
        self.assertTrue(port.is_open)

    def test_no_response_times_out_without_busy_polling(self):
        clock = VirtualClock()
        port = FakePort(clock, [])
        results = []
        spec = CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100)
        res = CommandRunner(FAST).run(spec, port, clock, on_result=results.append)
        self.assertEqual(len(results), 1)
        self.assertIs(res.status, Status.TIMED_OUT)
        self.assertFalse(res.ok)
        self.assertEqual(res.data, b"")
        self.assertEqual(res.elapsed_ms, 500)
        self.assertTrue(res.overall_expired)
        self.assertFalse(port.is_open)
        self.assertEqual(port.wait_calls, 50)  # 500 ms / 10 ms poll, no busy spin
        self.assertTrue(all(0 < timeout <= FAST.poll_ms for timeout in port.wait_timeouts))

    def test_disconnect_is_reported_promptly(self):
        clock = VirtualClock()
        events = [data_event(10, b"x" * 10), disconnect_event(60)]
        port = FakePort(clock, events)
        spec = CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100)
        res = CommandRunner(FAST).run(spec, port, clock)
        self.assertIs(res.status, Status.DISCONNECTED)
        self.assertFalse(res.ok)
        self.assertEqual(res.data, b"")
        self.assertTrue(res.disconnected)
        self.assertFalse(res.overall_expired)
        self.assertLessEqual(res.elapsed_ms, 70)
        self.assertLess(res.elapsed_ms, FAST.overall_ms)
        self.assertEqual(res.received_bytes, 10)
        self.assertFalse(port.is_open)

    def test_write_failure_is_disconnected(self):
        clock = VirtualClock()
        port = FakePort(clock, [], write_ok=False)
        results = []
        res = CommandRunner(FAST).run(
            tx_buffer_spec(response_len=100), port, clock, on_result=results.append
        )
        self.assertEqual(len(results), 1)
        self.assertIs(res.status, Status.DISCONNECTED)
        self.assertFalse(res.ok)
        self.assertTrue(res.write_attempted)
        self.assertEqual(res.bytes_written, 0)
        self.assertEqual(len(port.written), 1)
        self.assertEqual(port.wait_calls, 0)
        self.assertEqual(res.elapsed_ms, 0)
        self.assertFalse(port.is_open)

    def test_extra_response_bytes_are_truncated_and_reported(self):
        clock = VirtualClock()
        events = [data_event(10, b"0123456789abcdef"), data_event(30, b"ok")]
        port = FakePort(clock, events)
        runner = CommandRunner(FAST)
        res = runner.run(tx_buffer_spec(response_len=10), port, clock)
        self.assertIs(res.status, Status.OK)
        self.assertEqual(res.data, b"0123456789")
        self.assertEqual(res.received_bytes, 16)
        self.assertEqual(res.extra_bytes_discarded, 6)
        self.assertTrue(port.is_open)
        res2 = runner.run(tx_buffer_spec(response_len=2), port, clock)
        self.assertIs(res2.status, Status.OK)
        self.assertEqual(res2.data, b"ok")

    def test_invalid_response_len_is_rejected_without_write(self):
        for bad in (-1, MAX_RESPONSE_BYTES + 1):
            with self.subTest(response_len=bad):
                clock = VirtualClock()
                port = FakePort(clock, [data_event(10, b"x")])
                res = CommandRunner(FAST).run(tx_buffer_spec(response_len=bad), port, clock)
                self.assertIs(res.status, Status.DISCONNECTED)
                self.assertFalse(res.ok)
                self.assertFalse(res.write_attempted)
                self.assertEqual(port.written, [])
                self.assertEqual(port.wait_calls, 0)
                self.assertEqual(res.elapsed_ms, 0)
                self.assertFalse(port.is_open)


class CancellationTests(unittest.TestCase):
    """Cancellation at poll boundaries; never two terminal results."""

    def test_cancel_before_write_emits_cancelled_without_wire_bytes(self):
        clock = VirtualClock()
        port = FakePort(clock, [data_event(10, b"okay")])
        cancel = CancelToken()
        cancel.request()
        runner = CommandRunner(FAST)
        res = runner.run(tx_buffer_spec(response_len=100), port, clock, cancel)
        self.assertIs(res.status, Status.CANCELLED)
        self.assertFalse(res.ok)
        self.assertEqual(res.data, b"")
        self.assertFalse(res.write_attempted)
        self.assertEqual(res.bytes_written, 0)
        self.assertEqual(port.written, [])
        self.assertEqual(port.wait_calls, 0)
        self.assertTrue(port.is_open)
        self.assertFalse(cancel.requested)  # token is cleared after the command
        res2 = runner.run(tx_buffer_spec(response_len=4), port, clock, cancel)
        self.assertIs(res2.status, Status.OK)
        self.assertEqual(res2.data, b"okay")

    def test_cancel_during_read_is_honoured_within_one_poll(self):
        clock = VirtualClock()
        events = [data_event(10, b"x" * 10)]
        port = FakePort(clock, events)
        cancel = CancelToken()
        clock.schedule(55, cancel.request)
        results = []
        res = CommandRunner(FAST).run(
            tx_buffer_spec(response_len=100),
            port,
            clock,
            cancel,
            on_result=results.append,
        )
        self.assertEqual(len(results), 1)
        self.assertIs(res.status, Status.CANCELLED)
        self.assertFalse(res.ok)
        self.assertEqual(res.data, b"")
        self.assertTrue(res.cancelled)
        self.assertEqual(res.received_bytes, 10)
        self.assertGreaterEqual(res.elapsed_ms, 55)
        self.assertLessEqual(res.elapsed_ms, 55 + FAST.poll_ms)
        self.assertEqual(res.elapsed_ms, 60)
        self.assertTrue(res.write_attempted)
        self.assertEqual(res.bytes_written, 6)
        self.assertFalse(port.is_open)
        self.assertFalse(cancel.requested)

    def test_cancel_during_write_closes_port_and_returns_cancelled(self):
        clock = VirtualClock()
        port = FakePort(clock, [], write_delay_ms=50)
        cancel = CancelToken()
        clock.schedule(20, cancel.request)
        res = CommandRunner(FAST).run(tx_buffer_spec(response_len=100), port, clock, cancel)
        self.assertIs(res.status, Status.CANCELLED)
        self.assertFalse(res.ok)
        self.assertEqual(res.data, b"")
        self.assertEqual(res.elapsed_ms, 50)
        self.assertTrue(res.write_attempted)
        self.assertEqual(res.bytes_written, 6)
        self.assertEqual(len(port.written), 1)
        self.assertEqual(port.wait_calls, 0)
        self.assertFalse(port.is_open)
        self.assertFalse(cancel.requested)

    def test_cancel_wins_when_final_bytes_arrive_in_same_poll(self):
        # Documented precedence: if cancellation is observed before the command
        # emits its result, the command is Cancelled even if the final bytes
        # arrived in the same poll.  The partial response is discarded.
        clock = VirtualClock()
        events = [data_event(50, b"x" * 20)]
        port = FakePort(clock, events)
        cancel = CancelToken()
        clock.schedule(50, cancel.request)
        results = []
        spec = CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=20)
        res = CommandRunner(FAST).run(spec, port, clock, cancel, on_result=results.append)
        self.assertEqual(len(results), 1)
        self.assertIs(res.status, Status.CANCELLED)
        self.assertFalse(res.ok)
        self.assertEqual(res.data, b"")
        self.assertEqual(res.received_bytes, 20)
        self.assertEqual(res.elapsed_ms, 50)
        self.assertTrue(res.cancelled)
        self.assertFalse(port.is_open)
        self.assertFalse(cancel.requested)


class FrameProtocolTests(unittest.TestCase):
    """Chunk assembly, generation/epoch, budgets, stop/cancel recovery."""

    def make_session(self, events=(), *, mtu=None, timeouts=None):
        clock = VirtualClock()
        port = FakePort(clock, list(events))
        session = DebugSession(port, clock, timeouts=timeouts or FAST)
        if mtu is not None:
            accepted, effective, reason = session.apply_learned_mtu(mtu)
            self.assertTrue(accepted, reason)
            self.assertEqual(effective, mtu)
        return session, clock, port

    def test_complete_frame_assembles_from_chunks(self):
        payload = pattern(5000, seed=5)
        chunks = [1024, 1024, 1024, 1024, 904]
        events = chunk_events(10, 10, split_payload(payload, chunks))
        session, clock, port = self.make_session(events, mtu=1024)

        result = session.fetch_frame(2, 2, 5000)

        self.assertEqual(result.status, "Ok")
        self.assertIsNotNone(result.frame)
        self.assertIs(result.frame, session.visible_frame)
        self.assertEqual(result.frame.data, payload)
        self.assertEqual(result.frame.generation, 1)
        self.assertEqual(result.frame.epoch, 1)
        self.assertEqual(result.frame_generation, 1)
        self.assertEqual(result.chunks_planned, 5)
        self.assertEqual(len(result.commands), 5)
        self.assertTrue(all(cmd.status is Status.OK for cmd in result.commands))
        self.assertTrue(all(cmd.bytes_written == 6 for cmd in result.commands))
        self.assertEqual([event.kind for event in session.assembler.events], ["started", "ready"])
        self.assertEqual(session.assembler.dump_failures, 0)
        self.assertEqual(session.epoch, 1)
        self.assertEqual(clock.now_ms, 50)
        # Wire format: 0x30 0x82 + little-endian chunk size, unchanged.
        self.assertEqual(
            port.written,
            [build_command(USBDBG_FRAME_DUMP, size) for size in chunks],
        )
        self.assertEqual(session.mailbox.in_flight, DecodeJob(epoch=1, generation=1, payload=payload))

    def test_frame_with_exact_multiple_chunks(self):
        payload = pattern(2048, seed=6)
        chunks = [1024, 1024]
        events = chunk_events(10, 10, split_payload(payload, chunks))
        session, _clock, port = self.make_session(events, mtu=1024)
        result = session.fetch_frame(2, 2, 2048)
        self.assertEqual(result.status, "Ok")
        self.assertEqual(result.frame.data, payload)
        self.assertEqual(len(result.commands), 2)
        self.assertEqual(port.written, [build_command(0x82, 1024)] * 2)

    def test_partial_frame_failure_keeps_previous_complete_frame_and_decode(self):
        payload_a = pattern(1500, seed=7)
        payload_c = pattern(1000, seed=33)
        events = chunk_events(10, 10, split_payload(payload_a, [1024, 476]))
        events += [data_event(50, pattern(1024, seed=21)), data_event(60, pattern(100, seed=22))]
        events += [data_event(400, payload_c)]
        session, clock, port = self.make_session(events, mtu=1024)

        res_a = session.fetch_frame(2, 2, 1500)
        self.assertEqual(res_a.status, "Ok")
        self.assertEqual(res_a.frame.generation, 1)
        self.assertEqual(session.mailbox.in_flight.generation, 1)

        # Second frame: chunk 0 ok, chunk 1 delivers only 100/1024 bytes and
        # then stalls; the whole frame is discarded (never published).
        res_b = session.fetch_frame(2, 2, 2500)
        self.assertEqual(res_b.status, "TimedOut")
        self.assertIsNone(res_b.frame)
        self.assertFalse(res_b.fatal)
        self.assertFalse(res_b.failure_limit_reached)
        self.assertEqual(res_b.chunks_planned, 3)
        self.assertEqual(len(res_b.commands), 2)
        self.assertEqual([c.status for c in res_b.commands], [Status.OK, Status.TIMED_OUT])
        self.assertTrue(res_b.commands[1].frame_stalled)
        self.assertEqual(clock.now_ms, 310)  # 200 ms stall at 260 + 50 ms drain
        self.assertEqual(session.assembler.dump_failures, 1)
        self.assertIsNone(session.assembler.current)
        # Failed frame never becomes visible; the last complete frame stays.
        self.assertIsNotNone(session.visible_frame)
        self.assertEqual(session.visible_frame.generation, 1)
        self.assertEqual(session.visible_frame.data, payload_a)
        self.assertEqual([f.generation for f in session.published_frames], [1])
        self.assertEqual(
            [event.kind for event in session.assembler.events],
            ["started", "ready", "started", "failed"],
        )
        self.assertEqual(session.assembler.events[-1].generation, 2)
        self.assertEqual(session.assembler.events[-1].reason, "TimedOut")
        # The previous complete frame's pending decode is NOT cleared by the
        # later frame failure, and it is still displayable.
        self.assertEqual(session.mailbox.in_flight, DecodeJob(epoch=1, generation=1, payload=payload_a))
        self.assertIsNone(session.mailbox.displayed)
        decoded = session.complete_decode(1, 1, "image-A")
        self.assertIsNotNone(decoded)
        self.assertEqual(decoded.image, "image-A")
        self.assertEqual(session.mailbox.displayed.generation, 1)
        self.assertIs(session.visible_frame.generation, 1)

        # Next frame works without reconnecting; the failed generation did not
        # disturb the stream or the generation counter.
        res_c = session.fetch_frame(2, 2, 1000)
        self.assertEqual(res_c.status, "Ok")
        self.assertEqual(res_c.frame.generation, 3)
        self.assertEqual(res_c.frame.data, payload_c)
        self.assertIs(session.visible_frame, res_c.frame)
        self.assertEqual(session.assembler.dump_failures, 0)  # success resets counter
        decoded_c = session.complete_decode(1, 3, "image-C")
        self.assertEqual(decoded_c.image, "image-C")
        self.assertEqual(session.mailbox.displayed.generation, 3)
        # Every command emitted exactly one terminal result, all tracked once.
        self.assertEqual(len(session.command_results), 5)
        self.assertEqual(
            len(session.command_results),
            sum(len(item.commands) for item in session.frame_results),
        )

    def test_late_chunk_is_drained_and_does_not_pollute_next_frame(self):
        payload1 = pattern(2500, seed=41)
        payload2 = pattern(2500, seed=42)
        events = [
            data_event(10, payload1[0:1024]),
            data_event(20, payload1[1024:1124]),  # only 100 of 1024 bytes
            data_event(250, payload1[1124:2048]),  # late 924 bytes, during drain
        ]
        events += chunk_events(320, 10, split_payload(payload2, [1024, 1024, 452]))
        session, clock, port = self.make_session(events, mtu=1024)

        res1 = session.fetch_frame(2, 2, 2500)
        self.assertEqual(res1.status, "TimedOut")
        self.assertIsNone(res1.frame)
        self.assertEqual(res1.commands[1].data, payload1[1024:1124])
        self.assertEqual(res1.commands[1].received_bytes, 100)
        self.assertEqual(res1.commands[1].drain_bytes, 924)
        self.assertTrue(res1.commands[1].frame_stalled)
        self.assertEqual(clock.now_ms, 300)  # 200 ms stall at 220 + 80 ms drain
        self.assertTrue(port.is_open)
        self.assertEqual(session.assembler.dump_failures, 1)
        self.assertIsNone(session.visible_frame)

        res2 = session.fetch_frame(2, 2, 2500)
        self.assertEqual(res2.status, "Ok")
        self.assertEqual(res2.frame.generation, 2)
        self.assertEqual(res2.frame.data, payload2)  # no stale bytes leaked in
        self.assertIs(session.visible_frame, res2.frame)
        self.assertEqual(session.assembler.stale_chunks, 0)
        self.assertEqual(session.assembler.stale_bytes, 0)
        self.assertEqual(session.assembler.dump_failures, 0)
        self.assertEqual(clock.now_ms, 340)
        self.assertEqual(len(port.written), 5)

    def test_chunk_overflow_fails_frame(self):
        assembler = FrameAssembler()
        gen = assembler.begin(1, 1, 10)  # compressed size = 10 bytes
        self.assertIsNone(assembler.feed(gen, b"123456"))
        self.assertIsNone(assembler.feed(gen, b"78901"))  # 11 > 10 -> overflow
        self.assertIsNone(assembler.current)
        self.assertIsNone(assembler.visible)
        self.assertEqual(assembler.dump_failures, 1)
        failed = [event for event in assembler.events if event.kind == "failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0].reason, "overflow")
        self.assertEqual(failed[0].data_len, 6)
        self.assertEqual(failed[0].generation, gen)
        # Chunks arriving after the failure are stale and ignored.
        self.assertIsNone(assembler.feed(gen, b"x"))
        self.assertEqual(assembler.stale_chunks, 1)
        self.assertEqual(assembler.stale_bytes, 1)
        self.assertIsNone(assembler.visible)

    def test_new_frame_size_supersedes_incomplete_assembly(self):
        assembler = FrameAssembler()
        gen1 = assembler.begin(1, 1, 100)
        self.assertIsNone(assembler.feed(gen1, b"a" * 40))
        gen2 = assembler.begin(1, 1, 50)
        self.assertEqual(gen2, 2)
        self.assertEqual(len(assembler.current.buffer), 0)
        self.assertEqual(assembler.dump_failures, 0)  # supersede is not a failure
        self.assertEqual(
            [event.kind for event in assembler.events],
            ["started", "failed", "started"],
        )
        self.assertEqual(assembler.events[1].reason, "superseded")
        self.assertEqual(assembler.events[1].data_len, 40)
        # A late chunk from the old generation is dropped, not appended to gen2.
        self.assertIsNone(assembler.feed(gen1, b"b" * 60))
        self.assertEqual(assembler.stale_chunks, 1)
        self.assertEqual(assembler.stale_bytes, 60)
        frame = assembler.feed(gen2, b"c" * 50)
        self.assertIsNotNone(frame)
        self.assertEqual(frame.generation, 2)
        self.assertEqual(frame.data, b"c" * 50)
        self.assertIs(assembler.visible, frame)
        self.assertIsNone(assembler.feed(gen2, b"d"))
        self.assertEqual(assembler.stale_chunks, 2)

    def test_stop_during_inflight_chunk_lets_chunk_finish(self):
        payload = pattern(2500, seed=61)
        payload_next = pattern(500, seed=62)
        chunks = [1024, 1024, 452]
        events = chunk_events(10, 20, split_payload(payload, chunks)[:2])  # 10, 30
        events += [data_event(100, payload_next)]
        session, clock, port = self.make_session(events, mtu=1024)
        clock.schedule(15, session.stop_preview)  # stop arrives while chunk 2 waits

        res = session.fetch_frame(2, 2, 2500)

        self.assertEqual(res.status, "Stopped")
        self.assertEqual(res.reason, "preview_stopped")
        self.assertIsNone(res.frame)
        self.assertEqual(res.chunks_planned, 3)
        self.assertEqual(len(res.commands), 2)
        # The in-flight chunk ran to its frame boundary; it was NOT cancelled.
        self.assertEqual([c.status for c in res.commands], [Status.OK, Status.OK])
        self.assertLessEqual(res.commands[1].elapsed_ms, 20)
        self.assertEqual(len(port.written), 2)  # third chunk was never sent
        self.assertFalse(res.needs_reconnect)
        self.assertTrue(port.is_open)
        self.assertIsNone(session.visible_frame)
        self.assertEqual(session.epoch, 2)
        self.assertEqual(clock.now_ms, 30)
        self.assertEqual(session.assembler.dump_failures, 0)
        self.assertEqual([e.kind for e in session.assembler.events], ["started", "failed"])
        self.assertEqual(session.assembler.events[-1].reason, "preview_stopped")
        self.assertFalse(session.stop_requested)

        # Next frame resumes without reconnecting (new epoch).
        res2 = session.fetch_frame(2, 2, 500)
        self.assertEqual(res2.status, "Ok")
        self.assertEqual(res2.frame.epoch, 2)
        self.assertEqual(res2.frame.generation, 2)
        self.assertEqual(res2.frame.data, payload_next)
        self.assertIs(session.visible_frame, res2.frame)
        self.assertEqual(port.written[-1], build_command(USBDBG_FRAME_DUMP, 500))

    def test_stop_between_chunks_drops_unsent_commands(self):
        payload = pattern(2500, seed=71)
        payload_next = pattern(500, seed=72)
        chunks = [1024, 1024, 452]
        events = chunk_events(10, 10, split_payload(payload, chunks)[:2])  # 10, 20
        events += [data_event(100, payload_next)]
        session, _clock, port = self.make_session(events, mtu=1024)

        def between_chunks(index):
            if index == 2:
                session.stop_preview()

        res = session.fetch_frame(2, 2, 2500, between_chunks=between_chunks)
        self.assertEqual(res.status, "Stopped")
        self.assertEqual([c.status for c in res.commands], [Status.OK, Status.OK])
        self.assertEqual(len(port.written), 2)
        self.assertIsNone(session.visible_frame)
        self.assertEqual(session.epoch, 2)

        res2 = session.fetch_frame(2, 2, 500)
        self.assertEqual(res2.status, "Ok")
        self.assertEqual(res2.frame.generation, 2)
        self.assertEqual(res2.frame.data, payload_next)

    def test_shutdown_cancel_mid_frame_requires_reopen_and_recovers(self):
        payload_new = pattern(1500, seed=82)
        events = [
            data_event(10, pattern(1024, seed=81)),
            data_event(20, pattern(100, seed=83)),
            data_event(200, payload_new[0:1024]),
            data_event(210, payload_new[1024:1500]),
        ]
        session, clock, port = self.make_session(events, mtu=1024)
        clock.schedule(55, session.cancel.request)  # shutdown/disconnect cancel

        res = session.fetch_frame(2, 2, 2500)

        self.assertEqual(res.status, "Cancelled")
        self.assertIsNone(res.frame)
        self.assertTrue(res.needs_reconnect)
        self.assertEqual([c.status for c in res.commands], [Status.OK, Status.CANCELLED])
        self.assertTrue(res.commands[1].write_attempted)  # chunk 2 was in flight
        self.assertFalse(port.is_open)
        self.assertIsNone(session.visible_frame)
        self.assertEqual(session.epoch, 2)
        self.assertTrue(session.mailbox.displayed is None)
        self.assertEqual(session.assembler.dump_failures, 0)
        self.assertEqual(clock.now_ms, 60)

        # While disconnected, a frame request is refused without wire traffic.
        blocked = session.fetch_frame(2, 2, 500)
        self.assertEqual(blocked.status, "Disconnected")
        self.assertEqual(blocked.reason, "port_closed")
        self.assertEqual(blocked.commands, [])
        self.assertTrue(blocked.needs_reconnect)

        # Reconnect, then the next frame recovers cleanly (new epoch).
        session.reopen()
        self.assertTrue(port.is_open)
        self.assertEqual(session.epoch, 3)
        res2 = session.fetch_frame(2, 2, 1500)
        self.assertEqual(res2.status, "Ok")
        self.assertEqual(res2.frame.epoch, 3)
        self.assertEqual(res2.frame.data, payload_new)
        self.assertEqual(res2.frame.generation, 3)  # gen1 failed, gen2 rejected, gen3 ok
        self.assertIs(session.visible_frame, res2.frame)
        self.assertIsNone(session.assembler.current)

    def test_invalidate_makes_old_decode_results_stale(self):
        payload = pattern(500, seed=81)
        session, _clock, _port = self.make_session([data_event(10, payload)])
        res = session.fetch_frame(2, 2, 500)
        self.assertEqual(res.status, "Ok")
        self.assertEqual(session.mailbox.in_flight.generation, 1)

        epoch = session.invalidate("stop")
        self.assertEqual(epoch, 2)
        self.assertIsNone(session.visible_frame)
        self.assertIsNone(session.mailbox.displayed)
        self.assertEqual(session.mailbox.epoch, 2)

        # The old epoch's decode result arrives late and must not be shown.
        self.assertIsNone(session.complete_decode(1, 1, "old-A"))
        self.assertEqual(session.mailbox.stale_results_dropped, 1)
        self.assertIsNone(session.mailbox.displayed)
        self.assertIsNone(session.mailbox.in_flight)

    def test_disconnect_invalidates_epoch_and_stale_decode(self):
        payload_a = pattern(500, seed=91)
        payload_b = pattern(500, seed=92)
        events = [data_event(10, payload_a), data_event(60, payload_b)]
        session, _clock, port = self.make_session(events)
        res_a = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_a.status, "Ok")
        self.assertEqual(res_a.frame.epoch, 1)

        session.disconnect()
        self.assertFalse(port.is_open)
        self.assertIsNone(session.visible_frame)
        self.assertEqual(session.epoch, 2)
        self.assertIsNone(session.complete_decode(1, 1, "A"))  # stale after disconnect
        self.assertEqual(session.mailbox.stale_results_dropped, 1)
        self.assertEqual(session.mailbox.displayed, None)

        # Old generation chunk cannot contaminate anything after disconnect.
        self.assertIsNone(session.assembler.feed(1, b"late"))
        self.assertEqual(session.assembler.stale_chunks, 1)

        # A frame request while closed is refused and allocates no buffer.
        blocked = session.fetch_frame(2, 2, 500)
        self.assertEqual(blocked.status, "Disconnected")
        self.assertEqual(blocked.commands, [])
        self.assertEqual(blocked.frame_generation, 2)
        self.assertIsNone(session.visible_frame)

        session.reopen()
        self.assertEqual(session.epoch, 3)
        res_b = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_b.status, "Ok")
        self.assertEqual(res_b.frame.epoch, 3)
        self.assertEqual(res_b.frame.generation, 3)
        self.assertEqual(res_b.frame.data, payload_b)
        self.assertEqual(session.mailbox.in_flight.epoch, 3)
        decoded = session.complete_decode(3, 3, "B")
        self.assertEqual(decoded.image, "B")
        self.assertEqual(session.mailbox.displayed.generation, 3)

    def test_frame_budget_rejections_send_no_commands(self):
        payload = pattern(100, seed=101)
        session, _clock, port = self.make_session([data_event(100, payload)])
        bad_cases = [
            (0, 1, 100, "invalid_dimensions"),
            (1, 0, 100, "invalid_dimensions"),
            (8193, 1, 100, "invalid_dimensions"),
            (1, 8193, 100, "invalid_dimensions"),
            (8192, 2049, 100, "frame_pixels_over_budget"),
            (1, 1, 0, "invalid_frame_size"),
            (1, 1, MAX_FRAME_BYTES + 1, "frame_bytes_over_budget"),
        ]
        for width, height, bpp, reason in bad_cases:
            with self.subTest(width=width, height=height, bpp=bpp):
                res = session.fetch_frame(width, height, bpp)
                self.assertEqual(res.status, "Rejected")
                self.assertEqual(res.reason, reason)
                self.assertEqual(res.commands, [])
                self.assertIsNone(res.frame)
                self.assertFalse(res.failure_limit_reached)
                self.assertEqual(port.written, [])
                self.assertEqual(session.command_results, [])
                self.assertIsNone(session.visible_frame)

        # Explicit expected_size override is also bounded before any command.
        res = session.fetch_frame(1, 1, 10, expected_size=MAX_FRAME_BYTES + 1)
        self.assertEqual(res.status, "Rejected")
        self.assertEqual(res.reason, "frame_bytes_over_budget")
        self.assertEqual(res.commands, [])
        self.assertEqual(port.written, [])
        res = session.fetch_frame(1, 1, 10, expected_size=0)
        self.assertEqual(res.status, "Rejected")
        self.assertEqual(res.reason, "invalid_frame_size")
        self.assertEqual(port.written, [])

        rejected_count = len(bad_cases) + 2
        self.assertEqual(
            [e.kind for e in session.assembler.events],
            ["rejected"] * rejected_count,
        )

        # A valid request after rejections still works; generation is monotonic.
        res = session.fetch_frame(2, 2, 100)
        self.assertEqual(res.status, "Ok")
        self.assertEqual(res.frame.data, payload)
        self.assertEqual(res.frame.epoch, 1)
        self.assertEqual(res.frame.generation, 1 + rejected_count)
        self.assertEqual(port.written, [build_command(USBDBG_FRAME_DUMP, 100)])

    def test_plan_chunks_and_mtu_bounds(self):
        self.assertEqual(plan_chunks(5000, 1024), [1024, 1024, 1024, 1024, 904])
        self.assertEqual(plan_chunks(2048, 1024), [1024, 1024])
        self.assertEqual(plan_chunks(100, 4096), [100])
        self.assertEqual(plan_chunks(100, 64), [64, 36])
        for expected_size, mtu in ((5000, 1024), (100, 64), (100, 4096)):
            chunks = plan_chunks(expected_size, mtu)
            self.assertEqual(sum(chunks), expected_size)
            self.assertTrue(all(1 <= size <= mtu for size in chunks))

        # Maximum frame with the default MTU fits the chunk budget exactly.
        chunks = plan_chunks(MAX_FRAME_BYTES, 4096)
        self.assertEqual(len(chunks), MAX_FRAME_CHUNKS)
        self.assertEqual(sum(chunks), MAX_FRAME_BYTES)
        self.assertTrue(all(size == 4096 for size in chunks))

        with self.assertRaises(FrameRejected) as caught:
            plan_chunks(MAX_FRAME_BYTES, 2048)
        self.assertEqual(str(caught.exception), "frame_chunks_over_budget")
        for bad_mtu in (0, -1, 63, 4097, 32768):
            with self.subTest(mtu=bad_mtu), self.assertRaises(FrameRejected) as caught:
                plan_chunks(100, bad_mtu)
            self.assertEqual(str(caught.exception), "mtu_out_of_range")
        with self.assertRaises(FrameRejected) as caught:
            plan_chunks(0, 1024)
        self.assertEqual(str(caught.exception), "invalid_frame_size")
        with self.assertRaises(FrameRejected) as caught:
            plan_chunks(MAX_FRAME_BYTES + 1, 4096)
        self.assertEqual(str(caught.exception), "frame_bytes_over_budget")

    def test_frame_size_validation(self):
        self.assertEqual(frame_size_bytes(1, 1, 1), 1)
        self.assertEqual(frame_size_bytes(4096, 4096, 100), 100)  # 16 Mi pixels exactly
        self.assertEqual(frame_size_bytes(8192, 2048, 100), 100)
        self.assertEqual(frame_size_bytes(1, 1, MAX_FRAME_BYTES), MAX_FRAME_BYTES)
        cases = [
            ((0, 1, 1), "invalid_dimensions"),
            ((1, 0, 1), "invalid_dimensions"),
            ((8193, 1, 1), "invalid_dimensions"),
            ((1, 8193, 1), "invalid_dimensions"),
            ((8192, 2049, 100), "frame_pixels_over_budget"),
            ((1, 1, 0), "invalid_frame_size"),
            ((1, 1, -5), "invalid_frame_size"),
            ((1, 1, MAX_FRAME_BYTES + 1), "frame_bytes_over_budget"),
        ]
        for args, reason in cases:
            with self.subTest(args=args), self.assertRaises(FrameRejected) as caught:
                frame_size_bytes(*args)
            self.assertEqual(str(caught.exception), reason)

    def test_learned_mtu_validation_and_chunk_usage(self):
        session, _clock, _port = self.make_session([])
        self.assertEqual(session.mtu, 4096)
        for bad in (0, -1, 32, 63, 4097, 32768, 1 << 30):
            with self.subTest(mtu=bad):
                accepted, effective, reason = session.apply_learned_mtu(bad)
                self.assertFalse(accepted)
                self.assertEqual(effective, 4096)
                self.assertEqual(reason, "mtu_out_of_range")
                self.assertEqual(session.mtu, 4096)
        for good in (64, 128, 512, 1024, 4096):
            accepted, effective, reason = session.apply_learned_mtu(good)
            self.assertTrue(accepted)
            self.assertEqual(effective, good)
            self.assertEqual(reason, "")
            self.assertEqual(session.mtu, good)
        # Rejecting a bad value keeps the previous bounded MTU (matches
        # OpenMVPluginIO: "invalid learned MTU ... keeping").
        self.assertTrue(session.apply_learned_mtu(1024)[0])
        accepted, effective, reason = session.apply_learned_mtu(1 << 30)
        self.assertFalse(accepted)
        self.assertEqual(effective, 1024)
        self.assertEqual(reason, "mtu_out_of_range")
        self.assertEqual(session.mtu, 1024)
        accepted, effective, reason = session.apply_learned_mtu(0)
        self.assertFalse(accepted)
        self.assertEqual(effective, 1024)
        self.assertEqual(session.mtu, 1024)

        payload = pattern(1500, seed=111)
        events = chunk_events(10, 10, split_payload(payload, [1024, 476]))
        session2, _clock2, port2 = self.make_session(events, mtu=1024)
        res = session2.fetch_frame(2, 2, 1500)
        self.assertEqual(res.status, "Ok")
        self.assertEqual(res.frame.data, payload)
        self.assertEqual(
            port2.written,
            [build_command(USBDBG_FRAME_DUMP, 1024), build_command(USBDBG_FRAME_DUMP, 476)],
        )

        # A fresh session starts at 4096; an invalid learned MTU keeps it.
        payload2 = pattern(5000, seed=112)
        events2 = chunk_events(10, 10, split_payload(payload2, [4096, 904]))
        session3, _clock3, port3 = self.make_session(events2)
        accepted, effective, reason = session3.apply_learned_mtu(1 << 30)
        self.assertFalse(accepted)
        self.assertEqual(effective, 4096)
        self.assertEqual(reason, "mtu_out_of_range")
        res2 = session3.fetch_frame(2, 2, 5000)
        self.assertEqual(res2.status, "Ok")
        self.assertEqual(res2.frame.data, payload2)
        self.assertEqual(
            port3.written,
            [build_command(USBDBG_FRAME_DUMP, 4096), build_command(USBDBG_FRAME_DUMP, 904)],
        )

    def test_session_mailbox_keeps_latest_complete_frame(self):
        payload_a = pattern(500, seed=113)
        payload_b = pattern(500, seed=114)
        session, _clock, _port = self.make_session(
            [data_event(10, payload_a), data_event(20, payload_b)]
        )
        res_a = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_a.status, "Ok")
        self.assertEqual(session.mailbox.in_flight.generation, 1)
        res_b = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_b.status, "Ok")
        self.assertEqual(res_b.frame.generation, 2)
        self.assertIs(session.visible_frame, res_b.frame)
        self.assertEqual(session.mailbox.in_flight.generation, 1)
        self.assertEqual(session.mailbox.pending.generation, 2)

        # Decode of the older frame A finishes after frame B was already
        # queued: latest wins, so A is not displayed and B starts decoding.
        self.assertIsNone(session.complete_decode(1, 1, "A"))
        self.assertEqual(session.mailbox.dropped_completed, 1)
        self.assertIsNone(session.mailbox.displayed)
        self.assertEqual(session.mailbox.in_flight.generation, 2)
        self.assertIsNone(session.mailbox.pending)

        decoded_b = session.complete_decode(1, 2, "B")
        self.assertEqual(decoded_b.image, "B")
        self.assertEqual(session.mailbox.displayed.generation, 2)
        self.assertEqual([item.image for item in session.mailbox.displayed_history], ["B"])

    def test_wire_format_unchanged(self):
        self.assertEqual(build_command(USBDBG_FRAME_DUMP, 1024), b"\x30\x82\x00\x04\x00\x00")
        self.assertEqual(build_command(USBDBG_TX_BUF, 0), b"\x30\x8f\x00\x00\x00\x00")
        self.assertEqual(frame_dump_spec(452).command_bytes, b"\x30\x82\xc4\x01\x00\x00")
        self.assertEqual(
            build_command(USBDBG_SCRIPT_RUNNING, 0),
            b"\x30\x87\x00\x00\x00\x00",
        )
        self.assertEqual(tx_buffer_spec().command_bytes, b"\x30\x8f\x00\x00\x00\x00")
        self.assertEqual(frame_dump_spec(1024).response_len, 1024)
        self.assertEqual(
            struct.unpack("<I", frame_dump_spec(70000).command_bytes[2:])[0],
            70000,
        )

    def test_parallel_named_constant_matches_wire_header(self):
        # Protocol header byte is 0x30; keep the imported constant honest.
        self.assertEqual(USBDBG_CMD, 0x30)
        self.assertEqual(f"{USBDBG_CMD:02x}{USBDBG_FRAME_DUMP:02x}", "3082")

    def test_budget_constants_match_the_agreed_qt_header_values(self):
        # These mirror OPENMV_MAX_* / SERIAL_* in the planned Qt headers.  If
        # the C++ values change, update the model and this test together so the
        # contract review stays explicit.
        self.assertEqual(MAX_FRAME_DIMENSION, 8192)
        self.assertEqual(MAX_FRAME_PIXELS, 16 * 1024 * 1024)
        self.assertEqual(MAX_FRAME_BYTES, 64 * 1024 * 1024)
        self.assertEqual(MAX_FRAME_CHUNKS, 16384)
        self.assertEqual(MAX_TX_BUFFER_BYTES, 16 * 1024 * 1024)
        self.assertEqual(DEFAULT_MTU, 4096)
        self.assertEqual(MIN_MTU, 64)
        self.assertEqual(MAX_MTU, 4096)
        self.assertEqual(MAX_FRAME_DUMP_FAILURES, 10)
        self.assertEqual(MAX_RESPONSE_BYTES, 64 * 1024 * 1024)
        self.assertEqual(FRAME_DUMP_STALL_MS, 200)

    def test_stop_before_next_frame_invalidates_old_decode(self):
        payload_a = pattern(500, seed=85)
        payload_b = pattern(500, seed=86)
        session, clock, port = self.make_session(
            [data_event(10, payload_a), data_event(100, payload_b)], mtu=1024
        )
        res_a = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_a.status, "Ok")
        self.assertEqual(session.mailbox.in_flight.generation, 1)
        self.assertEqual(len(port.written), 1)

        # Preview stop arrives between frames: no chunk is sent for the next
        # frame, the epoch is invalidated, and the old decode result is stale.
        session.stop_preview()
        stopped = session.fetch_frame(2, 2, 500)
        self.assertEqual(stopped.status, "Stopped")
        self.assertEqual(stopped.reason, "preview_stopped")
        self.assertEqual(stopped.commands, [])
        self.assertEqual(len(port.written), 1)  # nothing written for the stopped frame
        self.assertEqual(session.epoch, 2)
        self.assertIsNone(session.visible_frame)
        self.assertIsNone(session.mailbox.displayed)
        self.assertEqual(session.mailbox.epoch, 2)
        self.assertIsNone(session.complete_decode(1, 1, "old-A"))
        self.assertEqual(session.mailbox.stale_results_dropped, 1)
        self.assertIsNone(session.mailbox.displayed)
        self.assertFalse(session.stop_requested)

        # The next frame starts in the new epoch without reconnecting.
        res_b = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_b.status, "Ok")
        self.assertEqual(res_b.frame.epoch, 2)
        self.assertEqual(res_b.frame.generation, 3)  # gen2 was stopped before any chunk
        self.assertEqual(res_b.frame.data, payload_b)
        self.assertEqual(session.mailbox.in_flight.epoch, 2)
        self.assertEqual(session.complete_decode(2, 3, "B").image, "B")
        self.assertEqual(session.mailbox.displayed.generation, 3)


class FailureLimitTests(unittest.TestCase):
    """Per-session failure accounting and fatal-after->10 semantics."""

    def test_failure_counter_is_per_session_and_resets(self):
        b1 = FrameAssembler()
        b2 = FrameAssembler()
        for _ in range(5):
            gen = b1.begin(1, 1, 100)
            self.assertTrue(b1.fail(gen, "timeout"))
        self.assertEqual(b1.dump_failures, 5)
        self.assertFalse(b1.failure_limit_reached)
        self.assertEqual(b2.dump_failures, 0)  # no cross-instance/static counter

        b3 = FrameAssembler()
        for _ in range(10):
            gen = b3.begin(1, 1, 10)
            self.assertTrue(b3.fail(gen, "timeout"))
        self.assertEqual(b3.dump_failures, 10)
        self.assertFalse(b3.failure_limit_reached)  # 10 failures are tolerated
        gen = b3.begin(1, 1, 10)
        self.assertTrue(b3.fail(gen, "timeout"))
        self.assertEqual(b3.dump_failures, 11)
        self.assertTrue(b3.failure_limit_reached)
        with self.assertRaises(FrameFailureLimit) as caught:
            b3.begin(1, 1, 10)
        self.assertEqual(str(caught.exception), "frame_dump_failure_limit")

        # A new epoch resets the counter.
        b3.new_epoch("reopened")
        self.assertEqual(b3.dump_failures, 0)
        self.assertFalse(b3.failure_limit_reached)
        self.assertEqual(b3.begin(1, 1, 10), 12)

        # A complete frame resets the counter.
        b4 = FrameAssembler()
        for _ in range(3):
            gen = b4.begin(1, 1, 10)
            b4.fail(gen, "timeout")
        self.assertEqual(b4.dump_failures, 3)
        gen = b4.begin(1, 1, 4)
        self.assertIsNotNone(b4.feed(gen, b"abcd"))
        self.assertEqual(b4.dump_failures, 0)

    def test_eleven_consecutive_frame_failures_are_fatal_until_reopen(self):
        payload_a = pattern(500, seed=121)
        payload_new = pattern(500, seed=122)
        events = [data_event(10, payload_a), data_event(2800, payload_new)]
        clock = VirtualClock()
        port = FakePort(clock, events)
        session = DebugSession(port, clock, timeouts=FAST)

        res_a = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_a.status, "Ok")
        self.assertEqual(res_a.frame.generation, 1)
        decoded_a = session.complete_decode(1, 1, "A")
        self.assertEqual(decoded_a.image, "A")
        self.assertEqual(session.mailbox.displayed.generation, 1)

        # 11 consecutive failed frame requests (expected 100, one chunk, no data).
        for attempt in range(11):
            res = session.fetch_frame(1, 1, 100)
            self.assertEqual(res.status, "TimedOut", "attempt %d" % attempt)
            self.assertIsNone(res.frame)
            self.assertEqual(res.fatal, attempt == 10)
            self.assertEqual(res.failure_limit_reached, attempt == 10)
            self.assertEqual(res.needs_reconnect, attempt == 10)
        self.assertEqual(session.assembler.dump_failures, 11)
        self.assertTrue(session.fatal)
        self.assertEqual(clock.now_ms, 2760)  # 10 ms frame + 11 * 250 ms
        self.assertFalse(port.is_open)  # fatal closes the transport

        # The previous complete frame and its decode result are not cleared by
        # the failures; failed frames were never published.
        self.assertIsNotNone(session.visible_frame)
        self.assertEqual(session.visible_frame.generation, 1)
        self.assertIsNotNone(session.mailbox.displayed)
        self.assertEqual(session.mailbox.displayed.image, "A")
        self.assertEqual([f.generation for f in session.published_frames], [1])

        # While fatal, further frame requests are rejected without wire traffic.
        rejected = session.fetch_frame(1, 1, 100)
        self.assertEqual(rejected.status, "Rejected")
        self.assertEqual(rejected.reason, "frame_dump_failure_limit")
        self.assertTrue(rejected.fatal)
        self.assertTrue(rejected.needs_reconnect)
        self.assertEqual(rejected.commands, [])
        self.assertEqual(len(port.written), 1 + 11)  # only the 11 failed attempts
        self.assertEqual(session.mailbox.displayed.image, "A")

        # Reconnect: new epoch, failure counter reset, old frame/decode cleared.
        session.reopen()
        self.assertFalse(session.fatal)
        self.assertEqual(session.assembler.dump_failures, 0)
        self.assertIsNone(session.visible_frame)
        self.assertIsNone(session.mailbox.displayed)
        self.assertEqual(session.epoch, 2)

        res_new = session.fetch_frame(2, 2, 500)
        self.assertEqual(res_new.status, "Ok")
        self.assertEqual(res_new.frame.epoch, 2)
        self.assertEqual(res_new.frame.generation, 14)  # 1 + 11 fails + 1 reject + new
        self.assertEqual(res_new.frame.data, payload_new)
        self.assertIs(session.visible_frame, res_new.frame)


class OrdinaryCommandFailureTests(unittest.TestCase):
    """A failed non-frame command is fatal for the connection (port closed)."""

    def test_ordinary_timeout_closes_port_and_reopen_recovers(self):
        payload = pattern(500, seed=131)
        clock = VirtualClock()
        port = FakePort(clock, [data_event(700, payload)])
        session = DebugSession(port, clock, timeouts=FAST)

        res = session.run(CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100))
        self.assertIs(res.status, Status.TIMED_OUT)
        self.assertFalse(res.ok)
        self.assertFalse(port.is_open)
        self.assertEqual(res.elapsed_ms, 500)

        # A frame request while closed is refused without wire traffic.
        blocked = session.fetch_frame(2, 2, 500)
        self.assertEqual(blocked.status, "Disconnected")
        self.assertEqual(blocked.reason, "port_closed")
        self.assertEqual(blocked.commands, [])
        self.assertTrue(blocked.needs_reconnect)

        session.reopen()
        self.assertTrue(port.is_open)
        self.assertIsNone(session.visible_frame)
        res2 = session.fetch_frame(2, 2, 500)
        self.assertEqual(res2.status, "Ok")
        self.assertEqual(res2.frame.data, payload)
        self.assertEqual(res2.frame.epoch, 2)
        self.assertEqual(res2.frame.generation, 2)  # gen1 consumed by the rejected request

    def test_partial_ordinary_response_is_fatal_partial(self):
        clock = VirtualClock()
        port = FakePort(clock, [data_event(10, b"y" * 20)])
        results = []
        spec = CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100)
        res = CommandRunner(FAST).run(spec, port, clock, on_result=results.append)
        self.assertEqual(len(results), 1)
        self.assertIs(res.status, Status.PARTIAL)
        self.assertFalse(res.ok)
        self.assertTrue(res.overall_expired)
        self.assertEqual(res.data, b"y" * 20)
        self.assertFalse(port.is_open)

    def test_abortable_stall_is_recoverable_partial(self):
        clock = VirtualClock()
        port = FakePort(clock, [data_event(10, b"z" * 20), data_event(300, b"ok")])
        runner = CommandRunner(FAST)
        spec = tx_buffer_spec(response_len=100)
        res = runner.run(spec, port, clock)
        self.assertIs(res.status, Status.PARTIAL)
        self.assertTrue(res.ok)
        self.assertTrue(res.stalled)
        self.assertTrue(port.is_open)
        res2 = runner.run(tx_buffer_spec(response_len=2), port, clock)
        self.assertIs(res2.status, Status.OK)
        self.assertEqual(res2.data, b"ok")


class DecodeMailboxTests(unittest.TestCase):
    """1 in-flight + 1 pending, latest wins, stale epochs never displayed."""

    def test_one_in_flight_one_pending_latest_wins(self):
        mailbox = DecodeMailbox(epoch=1)
        self.assertTrue(mailbox.submit(DecodeJob(epoch=1, generation=1)))
        self.assertFalse(mailbox.submit(DecodeJob(epoch=1, generation=2)))
        self.assertFalse(mailbox.submit(DecodeJob(epoch=1, generation=3)))  # replaces 2
        self.assertEqual(mailbox.dropped_pending, 1)
        self.assertEqual(mailbox.in_flight.generation, 1)
        self.assertEqual(mailbox.pending.generation, 3)

        # The older in-flight result finishes while a newer frame is pending:
        # latest wins, so img1 is dropped and never displayed.
        first = mailbox.complete(1, 1, "img1")
        self.assertIsNone(first)
        self.assertIsNone(mailbox.displayed)
        self.assertEqual(mailbox.dropped_completed, 1)
        self.assertEqual(mailbox.in_flight.generation, 3)  # pending promoted
        self.assertIsNone(mailbox.pending)

        second = mailbox.complete(1, 3, "img3")
        self.assertEqual(second.image, "img3")
        self.assertEqual(mailbox.displayed.generation, 3)
        self.assertEqual([item.generation for item in mailbox.displayed_history], [3])
        self.assertIsNone(mailbox.in_flight)

    def test_invalidate_clears_displayed_and_drops_stale_result(self):
        mailbox = DecodeMailbox(epoch=1)
        mailbox.submit(DecodeJob(epoch=1, generation=1))
        self.assertEqual(mailbox.complete(1, 1, "img1").image, "img1")
        self.assertEqual(mailbox.displayed.generation, 1)

        mailbox.invalidate(2)
        self.assertEqual(mailbox.epoch, 2)
        self.assertIsNone(mailbox.displayed)

        mailbox.submit(DecodeJob(epoch=2, generation=2))
        self.assertEqual(mailbox.in_flight.generation, 2)
        self.assertIsNone(mailbox.complete(1, 1, "old-duplicate"))
        self.assertEqual(mailbox.stale_results_dropped, 1)
        self.assertIsNone(mailbox.displayed)
        self.assertEqual(mailbox.complete(2, 2, "img2").image, "img2")
        self.assertEqual(mailbox.displayed.generation, 2)

    def test_stale_in_flight_frees_slot_and_pending_promotes(self):
        mailbox = DecodeMailbox(epoch=1)
        mailbox.submit(DecodeJob(epoch=1, generation=1))  # in flight
        mailbox.invalidate(2)
        mailbox.submit(DecodeJob(epoch=2, generation=2))  # pending behind stale slot
        self.assertEqual(mailbox.in_flight.generation, 1)
        self.assertEqual(mailbox.pending.generation, 2)

        self.assertIsNone(mailbox.complete(1, 1, "old"))  # stale result dropped
        self.assertEqual(mailbox.stale_results_dropped, 1)
        self.assertIsNone(mailbox.displayed)
        self.assertEqual(mailbox.in_flight.epoch, 2)
        self.assertEqual(mailbox.in_flight.generation, 2)

        decoded = mailbox.complete(2, 2, "new")
        self.assertEqual(decoded.image, "new")
        self.assertEqual(mailbox.displayed.generation, 2)
        self.assertEqual(mailbox.displayed_history, [decoded])

    def test_unowned_or_duplicate_result_is_dropped(self):
        mailbox = DecodeMailbox(epoch=1)
        mailbox.submit(DecodeJob(epoch=1, generation=1))
        self.assertIsNone(mailbox.complete(1, 99, "unknown"))
        self.assertEqual(mailbox.stale_results_dropped, 1)
        self.assertIsNone(mailbox.displayed)
        self.assertEqual(mailbox.in_flight.generation, 1)
        self.assertEqual(mailbox.complete(1, 1, "ok").image, "ok")
        self.assertIsNone(mailbox.complete(1, 1, "duplicate"))
        self.assertEqual(mailbox.stale_results_dropped, 2)
        self.assertEqual(mailbox.displayed.image, "ok")


class TerminalStateContractTests(unittest.TestCase):
    """Every command emits exactly one terminal result with consistent fields."""

    def _run_case(
        self,
        spec,
        events=(),
        *,
        cancel_before=False,
        cancel_at=None,
        write_ok=True,
        write_delay_ms=0,
    ):
        clock = VirtualClock()
        port = FakePort(
            clock,
            list(events),
            write_ok=write_ok,
            write_delay_ms=write_delay_ms,
        )
        cancel = CancelToken()
        if cancel_before:
            cancel.request()
        if cancel_at is not None:
            clock.schedule(cancel_at, cancel.request)
        results = []
        res = CommandRunner(FAST).run(spec, port, clock, cancel, on_result=results.append)
        return res, results, port, clock, cancel

    def test_every_command_has_exactly_one_terminal_result(self):
        cases = [
            ("ok", tx_buffer_spec(response_len=10), [data_event(10, b"x" * 10)], {}, Status.OK, True),
            (
                "overall timeout with partial data",
                CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100),
                [data_event(10, b"x" * 10)],
                {},
                Status.PARTIAL,
                False,
            ),
            (
                "overall timeout with no data",
                CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100),
                [],
                {},
                Status.TIMED_OUT,
                False,
            ),
            (
                "abortable idle stall",
                tx_buffer_spec(response_len=100),
                [data_event(10, b"x" * 10)],
                {},
                Status.PARTIAL,
                True,
            ),
            (
                "frame dump stall",
                frame_dump_spec(1024),
                [data_event(10, b"x" * 10)],
                {},
                Status.TIMED_OUT,
                False,
            ),
            (
                "cancel before write",
                tx_buffer_spec(response_len=100),
                [],
                {"cancel_before": True},
                Status.CANCELLED,
                False,
            ),
            (
                "cancel during read",
                tx_buffer_spec(response_len=100),
                [data_event(10, b"x" * 10)],
                {"cancel_at": 55},
                Status.CANCELLED,
                False,
            ),
            (
                "disconnect during read",
                CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100),
                [data_event(10, b"x" * 10), disconnect_event(60)],
                {},
                Status.DISCONNECTED,
                False,
            ),
            (
                "write failure",
                tx_buffer_spec(response_len=10),
                [],
                {"write_ok": False},
                Status.DISCONNECTED,
                False,
            ),
            (
                "invalid response length",
                tx_buffer_spec(response_len=-1),
                [],
                {},
                Status.DISCONNECTED,
                False,
            ),
        ]
        for name, spec, events, kwargs, expected, expected_ok in cases:
            with self.subTest(case=name):
                res, results, port, _clock, cancel = self._run_case(spec, events, **kwargs)
                self.assertIsInstance(res, CommandResult)
                self.assertEqual(len(results), 1)
                self.assertIs(results[0], res)
                self.assertIn(res.status, ALL_RESULT_STATUSES)
                self.assertIs(res.status, expected)
                self.assertEqual(res.ok, expected_ok)
                self.assertGreaterEqual(res.elapsed_ms, 0)
                self.assertGreaterEqual(res.received_bytes, 0)
                self.assertFalse(cancel.requested)

                if res.status is Status.OK:
                    self.assertTrue(res.ok)
                    self.assertEqual(len(res.data), spec.response_len)
                    self.assertGreaterEqual(res.received_bytes, spec.response_len)
                    self.assertTrue(port.is_open)
                elif res.status is Status.CANCELLED:
                    self.assertFalse(res.ok)
                    self.assertEqual(res.data, b"")
                    # Cancelled either before touching the wire or closes the
                    # port to resynchronise the stream.
                    self.assertTrue((not res.write_attempted) or (not port.is_open))
                elif res.status is Status.DISCONNECTED:
                    self.assertFalse(res.ok)
                    self.assertEqual(res.data, b"")
                    self.assertFalse(port.is_open)
                elif res.status is Status.TIMED_OUT:
                    self.assertFalse(res.ok)
                    self.assertLess(res.received_bytes, spec.response_len)
                    if spec.is_frame_dump:
                        self.assertTrue(port.is_open)  # frame chunk timeout keeps port
                    else:
                        self.assertFalse(port.is_open)
                elif res.status is Status.PARTIAL:
                    self.assertLess(res.received_bytes, spec.response_len)
                    self.assertEqual(len(res.data), res.received_bytes)
                    if res.ok:
                        # Recoverable abortable stall: port stays open.
                        self.assertTrue(res.stalled)
                        self.assertTrue(port.is_open)
                    else:
                        # Overall deadline expiry: connection is closed (fatal).
                        self.assertTrue(res.overall_expired)
                        self.assertFalse(port.is_open)

    def test_command_result_fields_never_claim_success_with_short_data(self):
        clock = VirtualClock()
        port = FakePort(clock, [data_event(10, b"x" * 10)])
        spec = CommandSpec(opcode=USBDBG_SCRIPT_RUNNING, response_len=100)
        res = CommandRunner(FAST).run(spec, port, clock)
        self.assertFalse(res.ok)
        self.assertNotEqual(res.status, Status.OK)
        self.assertLess(len(res.data), spec.response_len)
        self.assertEqual(res.expected_bytes, 100)


if __name__ == "__main__":
    unittest.main(verbosity=2)

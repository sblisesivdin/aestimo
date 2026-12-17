"""Console polling keeps one timer and shuts down without hiding active errors."""
import io
from pathlib import Path
import queue
import sys
import tkinter
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aestimo_gui import AestimoGUI


def console_fixture():
    widget = Mock()
    widget.index.return_value = "10.0"
    autoscroll = Mock()
    autoscroll.get.return_value = True
    gui = SimpleNamespace(
        log_queue=queue.Queue(), console_text=widget, console_autoscroll_var=autoscroll,
        _closing=False, _console_poll_after_id=None,
        after=Mock(return_value="poll-next"), after_cancel=Mock(), destroy=Mock(),
        set_external_console_visible=Mock(), report_callback_exception=Mock(),
    )
    gui.poll_console_queue = MethodType(AestimoGUI.poll_console_queue, gui)
    return gui


class TestGUIConsolePolling(unittest.TestCase):
    def setUp(self):
        self.gui = console_fixture()

    def test_empty_queue_schedules_one_followup(self):
        self.gui.poll_console_queue()
        self.gui.console_text.insert.assert_not_called()
        self.gui.after.assert_called_once_with(40, self.gui.poll_console_queue)
        self.gui.after_cancel.assert_not_called()
        self.assertEqual(self.gui._console_poll_after_id, "poll-next")

    def test_queue_empty_race_is_harmless(self):
        self.gui.log_queue = Mock()
        self.gui.log_queue.empty.return_value = False
        self.gui.log_queue.get_nowait.side_effect = queue.Empty
        self.gui.poll_console_queue()
        self.gui.console_text.insert.assert_not_called()
        self.gui.after.assert_called_once_with(40, self.gui.poll_console_queue)

    def test_batch_limit_order_buffer_trimming_and_manual_followup(self):
        for index in range(350):
            self.gui.log_queue.put(("stdout", f"message-{index}\n"))
        self.gui.console_text.index.return_value = "3501.0"
        self.gui.poll_console_queue()
        self.gui.console_text.insert.assert_called_once_with(
            "end", "".join(f"message-{index}\n" for index in range(300)))
        self.gui.console_text.delete.assert_called_once_with("1.0", "1001.0")
        self.gui.console_text.see.assert_called_once_with("end")
        self.assertEqual(self.gui.log_queue.qsize(), 50)
        self.gui.poll_console_queue()
        self.gui.after_cancel.assert_called_once_with("poll-next")
        self.assertTrue(self.gui.log_queue.empty())
        self.assertEqual(self.gui.console_text.insert.call_args.args,
                         ("end", "".join(f"message-{index}\n" for index in range(300, 350))))

    def test_autoscroll_can_remain_disabled(self):
        self.gui.console_autoscroll_var.get.return_value = False
        self.gui.log_queue.put(("stderr", "message\n"))
        self.gui.poll_console_queue()
        self.gui.console_text.insert.assert_called_once_with("end", "message\n")
        self.gui.console_text.see.assert_not_called()

    def test_active_widget_tcl_error_is_visible(self):
        self.gui.log_queue.put(("stdout", "message\n"))
        self.gui.console_text.insert.side_effect = tkinter.TclError("active widget failed")
        with self.assertRaisesRegex(tkinter.TclError, "active widget failed"):
            self.gui.poll_console_queue()
        self.gui.after.assert_called_once_with(40, self.gui.poll_console_queue)

    def test_unexpected_insert_and_index_errors_are_visible(self):
        for operation in ("insert", "index"):
            with self.subTest(operation=operation):
                gui = console_fixture()
                gui.log_queue.put(("stdout", "message\n"))
                if operation == "insert":
                    gui.console_text.insert.side_effect = RuntimeError("insert failed")
                    expected = RuntimeError
                else:
                    gui.console_text.index.return_value = "invalid-index"
                    expected = ValueError
                with self.assertRaises(expected):
                    gui.poll_console_queue()
                gui.after.assert_called_once_with(40, gui.poll_console_queue)

    def test_widget_disappearing_during_close_does_not_restart_polling(self):
        self.gui.log_queue.put(("stdout", "message\n"))

        def close_during_insert(*args):
            AestimoGUI.on_closing(self.gui)
            raise tkinter.TclError("widget was destroyed")

        self.gui.console_text.insert.side_effect = close_during_insert
        self.gui.poll_console_queue()
        self.gui.destroy.assert_called_once_with()
        self.gui.after.assert_not_called()

    def test_poll_after_close_leaves_messages_and_schedules_nothing(self):
        self.gui._closing = True
        self.gui.log_queue.put(("stdout", "pending\n"))
        self.gui.poll_console_queue()
        self.assertEqual(self.gui.log_queue.get_nowait(), ("stdout", "pending\n"))
        self.gui.console_text.insert.assert_not_called()
        self.gui.after.assert_not_called()

    def test_real_tcl_timers_remain_single_and_are_cancelled_on_close(self):
        clock = tkinter.Tcl()
        clock.report_callback_exception = Mock()
        self.gui.after = clock.after
        self.gui.after_cancel = clock.after_cancel
        try:
            self.gui.poll_console_queue()
            self.gui.poll_console_queue()
            self.assertEqual(clock.tk.splitlist(clock.tk.call("after", "info")),
                             (self.gui._console_poll_after_id,))
            clock.after_cancel(self.gui._console_poll_after_id)
            self.gui._console_poll_after_id = clock.after(0, self.gui.poll_console_queue)
            clock.update()
            self.assertEqual(clock.tk.splitlist(clock.tk.call("after", "info")),
                             (self.gui._console_poll_after_id,))
            clock.report_callback_exception.assert_not_called()
            AestimoGUI.on_closing(self.gui)
            self.assertEqual(clock.tk.splitlist(clock.tk.call("after", "info")), ())
            self.gui.destroy.assert_called_once_with()
        finally:
            for identifier in clock.tk.splitlist(clock.tk.call("after", "info")):
                clock.after_cancel(identifier)


class TestGUIConsoleClosing(unittest.TestCase):
    def test_close_restores_streams_including_none_and_is_idempotent(self):
        for original_stdout, original_stderr in ((io.StringIO(), io.StringIO()), (None, None)):
            with self.subTest(absent_streams=original_stdout is None):
                gui = console_fixture()
                gui._original_stdout = original_stdout
                gui._original_stderr = original_stderr
                gui._console_poll_after_id = "pending-poll"
                with patch.object(sys, "stdout", io.StringIO()), patch.object(sys, "stderr", io.StringIO()):
                    AestimoGUI.on_closing(gui)
                    AestimoGUI.on_closing(gui)
                    self.assertIs(sys.stdout, original_stdout)
                    self.assertIs(sys.stderr, original_stderr)
                gui.after_cancel.assert_called_once_with("pending-poll")
                gui.destroy.assert_called_once_with()
                self.assertTrue(gui._closing)
                self.assertIsNone(gui._console_poll_after_id)

    def test_tcl_cancel_failure_is_reported_and_cleanup_continues(self):
        gui = console_fixture()
        gui._console_poll_after_id = "pending-poll"
        error = tkinter.TclError("timer cancellation failed")
        gui.after_cancel.side_effect = error
        with patch.object(sys, "platform", "win32"):
            AestimoGUI.on_closing(gui)
        gui.report_callback_exception.assert_called_once()
        self.assertIs(gui.report_callback_exception.call_args.args[1], error)
        gui.set_external_console_visible.assert_called_once_with(True)
        gui.destroy.assert_called_once_with()

    def test_unexpected_close_errors_propagate_after_cleanup_and_stream_restoration(self):
        for operation in ("after_cancel", "set_external_console_visible"):
            with self.subTest(operation=operation):
                gui = console_fixture()
                gui._console_poll_after_id = "pending-poll"
                gui._original_stdout = io.StringIO()
                gui._original_stderr = io.StringIO()
                getattr(gui, operation).side_effect = RuntimeError("unexpected close failure")
                with patch.object(sys, "platform", "win32"), patch.object(sys, "stdout", io.StringIO()), patch.object(sys, "stderr", io.StringIO()):
                    with self.assertRaisesRegex(RuntimeError, "unexpected close failure"):
                        AestimoGUI.on_closing(gui)
                    self.assertIs(sys.stdout, gui._original_stdout)
                    self.assertIs(sys.stderr, gui._original_stderr)
                gui.destroy.assert_called_once_with()

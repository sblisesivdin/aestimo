"""GUI console capture survives expected failures of the external echo stream."""
import io
from pathlib import Path
import queue
import sys
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aestimo_gui import QueueStream


class TestGUIConsoleStreams(unittest.TestCase):
    def setUp(self):
        self.messages = queue.Queue()

    def test_healthy_echo_preserves_original_text_and_stream_tag(self):
        echo = io.StringIO()
        stream = QueueStream(self.messages, "stderr", echo)
        self.assertIsNone(stream.write("Energy: 1 μeV\n"))
        stream.flush()
        self.assertEqual(echo.getvalue(), "Energy: 1 μeV\n")
        self.assertEqual(self.messages.get_nowait(), ("stderr", "Energy: 1 μeV\n"))
        self.assertTrue(self.messages.empty())
        self.assertFalse(stream.isatty())

    def test_capture_without_external_echo_and_empty_writes(self):
        stream = QueueStream(self.messages)
        stream.write("")
        stream.flush()
        self.assertTrue(self.messages.empty())
        stream.write("captured\n")
        self.assertEqual(self.messages.get_nowait(), ("stdout", "captured\n"))

    def test_ascii_echo_replaces_unicode_without_altering_gui_capture(self):
        buffer = io.BytesIO()
        echo = io.TextIOWrapper(buffer, encoding="ascii", newline="\n")
        self.addCleanup(echo.close)
        stream = QueueStream(self.messages, echo_stream=echo)
        stream.write("Energy: 1 μeV\n")
        stream.flush()
        self.assertEqual(buffer.getvalue(), b"Energy: 1 ?eV\n")
        self.assertEqual(self.messages.get_nowait(), ("stdout", "Energy: 1 μeV\n"))
        self.assertTrue(self.messages.empty())
        self.assertIs(stream.echo_stream, echo)

    def test_closed_echo_reports_once_and_capture_continues(self):
        echo = io.StringIO()
        echo.close()
        stream = QueueStream(self.messages, echo_stream=echo)
        stream.write("first\n")
        stream.flush()
        stream.write("second\n")
        self.assertIsNone(stream.echo_stream)
        self.assertEqual(self.messages.get_nowait(), ("stdout", "first\n"))
        tag, diagnostic = self.messages.get_nowait()
        self.assertEqual(tag, "stderr")
        self.assertIn("External stdout echo disabled", diagnostic)
        self.assertEqual(self.messages.get_nowait(), ("stdout", "second\n"))
        self.assertTrue(self.messages.empty())

    def test_broken_echo_is_not_retried_on_later_writes(self):
        for error in (BrokenPipeError("closed pipe"), OSError("write failed")):
            with self.subTest(error=type(error).__name__):
                messages = queue.Queue()
                echo = Mock()
                echo.write.side_effect = error
                stream = QueueStream(messages, echo_stream=echo)
                stream.write("first\n")
                stream.write("second\n")
                echo.write.assert_called_once_with("first\n")
                self.assertEqual(messages.get_nowait(), ("stdout", "first\n"))
                self.assertIn(str(error), messages.get_nowait()[1])
                self.assertEqual(messages.get_nowait(), ("stdout", "second\n"))
                self.assertTrue(messages.empty())

    def test_flush_failure_disables_echo_without_losing_later_messages(self):
        for error in (OSError("flush failed"), ValueError("closed stream")):
            with self.subTest(error=type(error).__name__):
                messages = queue.Queue()
                echo = Mock()
                echo.flush.side_effect = error
                stream = QueueStream(messages, echo_stream=echo)
                stream.flush()
                stream.flush()
                stream.write("still captured\n")
                echo.flush.assert_called_once_with()
                echo.write.assert_not_called()
                self.assertIn(str(error), messages.get_nowait()[1])
                self.assertEqual(messages.get_nowait(), ("stdout", "still captured\n"))
                self.assertTrue(messages.empty())

    def test_failed_unicode_recovery_preserves_original_message(self):
        for encoding in ("ascii", "unknown-aestimo-test-codec"):
            with self.subTest(encoding=encoding):
                messages = queue.Queue()
                echo = Mock()
                echo.encoding = encoding
                echo.write.side_effect = [
                    UnicodeEncodeError("ascii", "μ", 0, 1, "not representable"),
                    BrokenPipeError("closed during recovery"),
                ]
                stream = QueueStream(messages, echo_stream=echo)
                stream.write("μ")
                self.assertIsNone(stream.echo_stream)
                self.assertEqual(messages.get_nowait(), ("stdout", "μ"))
                self.assertIn("echo disabled", messages.get_nowait()[1])
                self.assertTrue(messages.empty())

    def test_unexpected_failures_and_interrupts_propagate(self):
        for operation in ("write", "flush"):
            for error_type in (RuntimeError, TypeError, KeyboardInterrupt, SystemExit):
                with self.subTest(operation=operation, error=error_type.__name__):
                    messages = queue.Queue()
                    echo = Mock()
                    error = error_type("unexpected stream failure")
                    getattr(echo, operation).side_effect = error
                    stream = QueueStream(messages, echo_stream=echo)
                    with self.assertRaises(error_type) as caught:
                        if operation == "write":
                            stream.write("captured before failure\n")
                        else:
                            stream.flush()
                    self.assertIs(caught.exception, error)
                    self.assertIs(stream.echo_stream, echo)
                    if operation == "write":
                        self.assertEqual(messages.get_nowait(), ("stdout", "captured before failure\n"))
                    self.assertTrue(messages.empty())

    def test_unexpected_unicode_recovery_failure_is_not_silenced(self):
        echo = Mock()
        echo.encoding = "ascii"
        echo.write.side_effect = [
            UnicodeEncodeError("ascii", "μ", 0, 1, "not representable"),
            RuntimeError("unexpected recovery failure"),
        ]
        stream = QueueStream(self.messages, echo_stream=echo)
        with self.assertRaisesRegex(RuntimeError, "unexpected recovery failure"):
            stream.write("μ")
        self.assertEqual(self.messages.get_nowait(), ("stdout", "μ"))
        self.assertTrue(self.messages.empty())

    def test_unicode_recovery_keeps_the_stream_reference_from_write_start(self):
        echo = Mock()
        echo.encoding = "ascii"
        writes = []

        def write(text):
            writes.append(text)
            if len(writes) == 1:
                stream.echo_stream = None
                raise UnicodeEncodeError("ascii", text, 0, 1, "not representable")

        echo.write.side_effect = write
        stream = QueueStream(self.messages, echo_stream=echo)
        stream.write("μ")
        self.assertEqual(writes, ["μ", "?"])
        self.assertEqual(self.messages.get_nowait(), ("stdout", "μ"))
        self.assertTrue(self.messages.empty())

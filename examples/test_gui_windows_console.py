"""Win32 console bindings preserve handles without changing a real OS window."""
import ctypes.wintypes
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aestimo
from aestimo_gui import AestimoGUI


class TestWindowsConsoleHelpers(unittest.TestCase):
    def setUp(self):
        self.handle = 0x12345678ABCDEF01 if ctypes.sizeof(ctypes.c_void_p) == 8 else 0x1234
        self.get_window = Mock(return_value=self.handle)
        self.show_window = Mock(return_value=0)
        self.is_visible = Mock(return_value=1)
        self.loader = SimpleNamespace(
            kernel32=SimpleNamespace(GetConsoleWindow=self.get_window),
            user32=SimpleNamespace(ShowWindow=self.show_window, IsWindowVisible=self.is_visible),
        )
        self.gui = SimpleNamespace(toggle_console_btn=Mock())
        self.gui.set_external_console_visible = MethodType(AestimoGUI.set_external_console_visible, self.gui)
        self.gui.is_external_console_visible = MethodType(AestimoGUI.is_external_console_visible, self.gui)
        platform_patch = patch.object(sys, "platform", "win32")
        platform_patch.start()
        self.addCleanup(platform_patch.stop)
        loader_patch = patch.object(ctypes, "windll", self.loader, create=True)
        loader_patch.start()
        self.addCleanup(loader_patch.stop)
        warning_patch = patch.object(aestimo.logger, "warning")
        self.warning = warning_patch.start()
        self.addCleanup(warning_patch.stop)

    def test_non_windows_platforms_do_not_call_console_apis(self):
        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                self.assertFalse(self.gui.set_external_console_visible(True))
                self.assertFalse(self.gui.is_external_console_visible())
        self.get_window.assert_not_called()
        self.show_window.assert_not_called()
        self.is_visible.assert_not_called()
        self.warning.assert_not_called()

    def test_missing_console_is_a_normal_result_without_warnings(self):
        for handle in (None, 0):
            with self.subTest(handle=handle):
                self.get_window.return_value = handle
                self.assertFalse(self.gui.set_external_console_visible(True))
                self.assertFalse(self.gui.is_external_console_visible())
        self.show_window.assert_not_called()
        self.is_visible.assert_not_called()
        self.gui.toggle_console_btn.configure.assert_not_called()
        self.warning.assert_not_called()

    def test_show_hide_use_pointer_types_and_preserve_previous_visibility_semantics(self):
        for previous_visibility in (0, 1):
            self.show_window.return_value = previous_visibility
            for visible, command, label in (
                (True, 5, "🖥️ Hide Outside Console"),
                (False, 0, "🖥️ Show Outside Console"),
            ):
                with self.subTest(previous=previous_visibility, visible=visible):
                    self.assertTrue(self.gui.set_external_console_visible(visible))
                    self.show_window.assert_called_with(self.handle, command)
                    self.gui.toggle_console_btn.configure.assert_called_with(text=label)
        self.assertEqual(self.get_window.argtypes, [])
        self.assertIs(self.get_window.restype, ctypes.wintypes.HWND)
        self.assertEqual(self.show_window.argtypes, [ctypes.wintypes.HWND, ctypes.wintypes.INT])
        self.assertIs(self.show_window.restype, ctypes.wintypes.BOOL)
        self.warning.assert_not_called()

    def test_visibility_query_uses_bool_and_pointer_types(self):
        for value in (0, 1, -1, 128):
            with self.subTest(value=value):
                self.is_visible.return_value = value
                self.assertIs(self.gui.is_external_console_visible(), bool(value))
                self.is_visible.assert_called_with(self.handle)
        self.assertEqual(self.get_window.argtypes, [])
        self.assertIs(self.get_window.restype, ctypes.wintypes.HWND)
        self.assertEqual(self.is_visible.argtypes, [ctypes.wintypes.HWND])
        self.assertIs(self.is_visible.restype, ctypes.wintypes.BOOL)

    def test_unavailable_apis_warn_and_return_false(self):
        for error in (OSError("DLL unavailable"), AttributeError("API unavailable")):
            with self.subTest(error=type(error).__name__):
                self.warning.reset_mock()
                self.get_window.side_effect = error
                self.assertFalse(self.gui.set_external_console_visible(True))
                self.assertFalse(self.gui.is_external_console_visible())
                self.assertEqual(self.warning.call_count, 2)
                for call in self.warning.call_args_list:
                    self.assertIs(call.args[1], error)
        self.gui.toggle_console_btn.configure.assert_not_called()

    def test_missing_user32_exports_do_not_update_the_button(self):
        self.loader.user32 = SimpleNamespace()
        self.assertFalse(self.gui.set_external_console_visible(True))
        self.assertFalse(self.gui.is_external_console_visible())
        self.assertEqual(self.warning.call_count, 2)
        self.gui.toggle_console_btn.configure.assert_not_called()

    def test_button_errors_are_not_misclassified_as_unavailable_apis(self):
        for error_type in (AttributeError, RuntimeError, TypeError):
            with self.subTest(error=error_type.__name__):
                error = error_type("button update failed")
                self.gui.toggle_console_btn.configure.side_effect = error
                with self.assertRaises(error_type) as caught:
                    self.gui.set_external_console_visible(True)
                self.assertIs(caught.exception, error)
        self.warning.assert_not_called()

    def test_unexpected_api_errors_and_interrupts_propagate(self):
        for error_type in (RuntimeError, ctypes.ArgumentError, KeyboardInterrupt, SystemExit):
            for operation in ("set", "query"):
                with self.subTest(error=error_type.__name__, operation=operation):
                    error = error_type("unexpected API failure")
                    self.get_window.side_effect = error
                    with self.assertRaises(error_type) as caught:
                        if operation == "set":
                            self.gui.set_external_console_visible(True)
                        else:
                            self.gui.is_external_console_visible()
                    self.assertIs(caught.exception, error)
        self.warning.assert_not_called()

    def test_toggle_keeps_the_existing_show_hide_behavior(self):
        self.is_visible.return_value = 0
        AestimoGUI.toggle_external_console(self.gui)
        self.show_window.assert_called_with(self.handle, 5)
        self.is_visible.return_value = 1
        AestimoGUI.toggle_external_console(self.gui)
        self.show_window.assert_called_with(self.handle, 0)

    def test_real_ctypes_marshalling_preserves_a_pointer_sized_handle(self):
        # ctypes callbacks exercise native argument/result conversion without
        # calling ShowWindow on the CI runner's actual console.
        observed = []

        def show(handle, command):
            observed.append(("show", handle, command))
            return 0

        def visible(handle):
            observed.append(("visible", handle))
            return 1

        get_window = ctypes.CFUNCTYPE(ctypes.wintypes.HWND)(lambda: self.handle)
        show_window = ctypes.CFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.INT)(show)
        is_visible = ctypes.CFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND)(visible)
        # Model ctypes' default C-int return/argument conversion before binding.
        get_window.restype = ctypes.c_int
        show_window.argtypes = None
        is_visible.argtypes = None
        self.loader.kernel32.GetConsoleWindow = get_window
        self.loader.user32.ShowWindow = show_window
        self.loader.user32.IsWindowVisible = is_visible
        self.assertTrue(self.gui.set_external_console_visible(True))
        get_window.restype = ctypes.c_int
        self.assertTrue(self.gui.is_external_console_visible())
        self.assertEqual(observed, [("show", self.handle, 5), ("visible", self.handle)])

"""Structure-diagram refreshes coalesce and stop cleanly when the GUI closes."""
from pathlib import Path
import sys
import tkinter
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch, sentinel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aestimo_gui
from aestimo_gui import AestimoGUI


def diagram_fixture():
    gui = SimpleNamespace(
        _closing=False, _suppress_diagram_updates=False, _diagram_update_after_id=None,
        after=Mock(return_value="diagram-next"), after_cancel=Mock(),
        update_structure_diagram=Mock(), destroy=Mock(),
        report_callback_exception=Mock(), set_external_console_visible=Mock(),
        struct_fig=sentinel.figure, struct_canvas=Mock(), layer_widgets=[],
        selected_struct_layer_idx=None, update_inspector_card=Mock(),
    )
    gui.schedule_diagram_update = MethodType(AestimoGUI.schedule_diagram_update, gui)
    gui._run_scheduled_diagram_update = MethodType(AestimoGUI._run_scheduled_diagram_update, gui)
    return gui


class TestGUIDiagramTimers(unittest.TestCase):
    def setUp(self):
        self.gui = diagram_fixture()
        validation_patch = patch.object(aestimo_gui.structure_diagram, "parse_and_validate_structure",
                                        return_value=(True, [], [], []))
        self.validate = validation_patch.start()
        self.addCleanup(validation_patch.stop)
        render_patch = patch.object(aestimo_gui.structure_diagram, "render_device_diagram",
                                    return_value=sentinel.geometry)
        self.render = render_patch.start()
        self.addCleanup(render_patch.stop)

    def test_default_request_tracks_its_timer(self):
        self.gui.schedule_diagram_update()
        self.gui.after.assert_called_once_with(150, self.gui._run_scheduled_diagram_update)
        self.gui.after_cancel.assert_not_called()
        self.assertEqual(self.gui._diagram_update_after_id, "diagram-next")

    def test_later_request_replaces_the_pending_initial_refresh(self):
        self.gui.schedule_diagram_update(200)
        self.gui.schedule_diagram_update(20)
        self.gui.after_cancel.assert_called_once_with("diagram-next")
        self.gui.after.assert_called_with(20, self.gui._run_scheduled_diagram_update)
        self.assertEqual(self.gui.after.call_count, 2)
        self.gui.update_structure_diagram.assert_not_called()

    def test_dispatch_clears_the_timer_and_refreshes_once(self):
        self.gui._diagram_update_after_id = "completed-timer"
        self.gui._run_scheduled_diagram_update()
        self.assertIsNone(self.gui._diagram_update_after_id)
        self.gui.update_structure_diagram.assert_called_once_with()

    def test_dispatch_errors_are_visible_and_do_not_leave_a_stale_timer(self):
        self.gui._diagram_update_after_id = "completed-timer"
        self.gui.update_structure_diagram.side_effect = RuntimeError("refresh failed")
        with self.assertRaisesRegex(RuntimeError, "refresh failed"):
            self.gui._run_scheduled_diagram_update()
        self.assertIsNone(self.gui._diagram_update_after_id)

    def test_suppressed_or_closing_requests_do_not_schedule_or_render(self):
        for flag in ("_suppress_diagram_updates", "_closing"):
            with self.subTest(flag=flag):
                gui = diagram_fixture()
                setattr(gui, flag, True)
                gui.schedule_diagram_update()
                gui._run_scheduled_diagram_update()
                AestimoGUI.update_structure_diagram(gui)
                gui.after.assert_not_called()
                gui.after_cancel.assert_not_called()
                gui.update_structure_diagram.assert_not_called()
                gui.struct_canvas.draw_idle.assert_not_called()
        self.render.assert_not_called()

    def test_manual_refresh_cancels_pending_work_and_updates_canvas_and_inspector(self):
        self.gui._diagram_update_after_id = "pending-diagram"
        AestimoGUI.update_structure_diagram(self.gui)
        self.gui.after_cancel.assert_called_once_with("pending-diagram")
        self.assertIsNone(self.gui._diagram_update_after_id)
        self.validate.assert_called_once_with([], mat_system="Zincblende", temp_k=300.0, provenance_dict=None)
        self.assertEqual(self.render.call_args.args, (sentinel.figure, []))
        self.assertIs(self.gui.struct_geom, sentinel.geometry)
        self.gui.struct_canvas.draw_idle.assert_called_once_with()
        self.gui.update_inspector_card.assert_called_once_with([], [])
        self.gui.after.assert_not_called()

    def test_cancel_failures_propagate_without_losing_the_pending_timer_reference(self):
        for operation in ("schedule", "refresh"):
            for error_type in (tkinter.TclError, RuntimeError, KeyboardInterrupt, SystemExit):
                with self.subTest(operation=operation, error=error_type.__name__):
                    gui = diagram_fixture()
                    gui._diagram_update_after_id = "pending-diagram"
                    error = error_type("cancellation failed")
                    gui.after_cancel.side_effect = error
                    with self.assertRaises(error_type) as caught:
                        if operation == "schedule":
                            gui.schedule_diagram_update()
                        else:
                            AestimoGUI.update_structure_diagram(gui)
                    self.assertIs(caught.exception, error)
                    self.assertEqual(gui._diagram_update_after_id, "pending-diagram")
                    gui.after.assert_not_called()
                    gui.struct_canvas.draw_idle.assert_not_called()

    def test_active_canvas_errors_are_not_silenced(self):
        for error_type in (tkinter.TclError, RuntimeError):
            with self.subTest(error=error_type.__name__):
                gui = diagram_fixture()
                error = error_type("canvas failed")
                gui.struct_canvas.draw_idle.side_effect = error
                with self.assertRaises(error_type) as caught:
                    AestimoGUI.update_structure_diagram(gui)
                self.assertIs(caught.exception, error)
                gui.update_inspector_card.assert_not_called()

    def test_canvas_destroyed_during_close_does_not_update_the_inspector(self):
        def close_during_draw():
            AestimoGUI.on_closing(self.gui)
            raise tkinter.TclError("canvas was destroyed")

        self.gui.struct_canvas.draw_idle.side_effect = close_during_draw
        AestimoGUI.update_structure_diagram(self.gui)
        self.gui.destroy.assert_called_once_with()
        self.gui.update_inspector_card.assert_not_called()

    def test_close_cancels_both_console_and_diagram_timers(self):
        self.gui._console_poll_after_id = "console-poll"
        self.gui._diagram_update_after_id = "pending-diagram"
        AestimoGUI.on_closing(self.gui)
        self.assertEqual(self.gui.after_cancel.call_args_list,
                         [call("console-poll"), call("pending-diagram")])
        self.assertIsNone(self.gui._console_poll_after_id)
        self.assertIsNone(self.gui._diagram_update_after_id)
        self.gui.destroy.assert_called_once_with()
        self.gui.schedule_diagram_update()
        self.gui.after.assert_not_called()

    def test_close_continues_cancelling_diagram_work_after_a_console_tcl_error(self):
        self.gui._console_poll_after_id = "console-poll"
        self.gui._diagram_update_after_id = "pending-diagram"
        self.gui.after_cancel.side_effect = [tkinter.TclError("console timer unavailable"), None]
        AestimoGUI.on_closing(self.gui)
        self.assertEqual(self.gui.after_cancel.call_args_list,
                         [call("console-poll"), call("pending-diagram")])
        self.gui.report_callback_exception.assert_called_once()
        self.gui.destroy.assert_called_once_with()

    def test_real_tcl_timers_coalesce_bursts_and_cancel_on_close(self):
        clock = tkinter.Tcl()
        clock.report_callback_exception = Mock()
        self.gui.after = clock.after
        self.gui.after_cancel = clock.after_cancel
        try:
            for _ in range(5):
                self.gui.schedule_diagram_update(0)
            self.assertEqual(clock.tk.splitlist(clock.tk.call("after", "info")),
                             (self.gui._diagram_update_after_id,))
            clock.update()
            self.gui.update_structure_diagram.assert_called_once_with()
            self.assertIsNone(self.gui._diagram_update_after_id)
            self.assertEqual(clock.tk.splitlist(clock.tk.call("after", "info")), ())
            self.gui.schedule_diagram_update(1000)
            AestimoGUI.on_closing(self.gui)
            self.assertEqual(clock.tk.splitlist(clock.tk.call("after", "info")), ())
            clock.report_callback_exception.assert_not_called()
        finally:
            for identifier in clock.tk.splitlist(clock.tk.call("after", "info")):
                clock.after_cancel(identifier)

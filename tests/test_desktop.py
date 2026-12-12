import unittest
from unittest.mock import Mock, patch
import local_runtime as runtime
import server
import sku_model


class DesktopTests(unittest.TestCase):
    def test_status_does_not_load_model(self):
        with patch.object(runtime, "managed", True), patch.object(runtime, "RUNNER"), \
                patch.object(runtime, "WEIGHTS"), patch.object(runtime.subprocess, "Popen") as spawn:
            self.assertTrue(sku_model.can_infer())
            spawn.assert_not_called()

    def test_waits_until_health_check_passes(self):
        with patch.object(sku_model, "_request", return_value={"status": "loading model"}) as request:
            self.assertFalse(sku_model.available())
            request.assert_called_once_with("GET", "/health")

    def test_launch_uses_relative_weights_cpu_and_stops_after_idle(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(runtime, "installed", return_value=True), patch.object(runtime, "_process", None), \
                patch.object(runtime, "_timer", None), patch.object(runtime, "listening", side_effect=[False, True]), \
                patch.object(runtime.threading, "Timer") as timer, patch.object(runtime.subprocess, "Popen", return_value=proc) as spawn:
            with runtime.inference(lambda: True):
                argv = spawn.call_args.args[0]
                self.assertEqual(argv[argv.index("-m")+1], runtime.WEIGHTS.name)
                self.assertEqual(spawn.call_args.kwargs["cwd"], runtime.MODEL_DIR)
                self.assertEqual(argv[argv.index("-ngl")+1], "0")
                self.assertLessEqual(int(argv[argv.index("-t")+1]), 6)
                timer.assert_not_called()
            timer.assert_called_once_with(600, runtime._expire)
            with patch.object(runtime.threading, "current_thread", return_value=timer.return_value):
                runtime._expire()
            proc.terminate.assert_called_once()

    def test_does_not_stop_other_sessions(self):
        with patch.object(runtime, "installed", return_value=True), patch.object(runtime, "_process", None), \
                patch.object(runtime, "listening", return_value=True), patch.object(runtime.subprocess, "Popen") as spawn:
            with runtime.inference(lambda: True):
                pass
            runtime.stop()
            spawn.assert_not_called()

    def test_repeated_launch_reopens_same_url(self):
        with patch("sys.argv", ["server.py", "--desktop"]), patch.object(runtime, "managed", False), \
                patch.object(server, "DesktopServer", side_effect=OSError), \
                patch.object(server, "existing_desktop", side_effect=[False, True]), \
                patch.object(server.webbrowser, "open") as browser:
            server.main()
            browser.assert_called_once_with("http://127.0.0.1:8001/")

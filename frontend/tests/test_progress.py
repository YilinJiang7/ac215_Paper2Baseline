import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from streamlit.testing.v1 import AppTest

# unittest discovery also supports running this module without the other UI tests.
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from progress_ui import pipeline_events


def response(code=200, events=()):
    result = MagicMock(status_code=code)
    result.__enter__.return_value = result
    result.iter_lines.return_value = [json.dumps(e).encode() for e in events]
    result.json.return_value = {"papers": [], "purpose_matches": []}
    return result


class StreamClientTests(TestCase):
    def test_reads_progress_then_result(self):
        events = [{"type": "progress", "stage": "papers", "state": "running", "message": "Reading"},
                  {"type": "result", "result": {"papers": []}}]
        with patch("progress_ui.requests.post", return_value=response(events=events)) as post:
            self.assertEqual(list(pipeline_events("http://backend", "test", [], 60)), events)
            post.assert_called_once()

    def test_legacy_fallback_only_when_route_does_not_exist(self):
        with patch("progress_ui.requests.post", side_effect=[response(404), response()]) as post:
            events = list(pipeline_events("http://backend", "test", [], 60))
            self.assertEqual(events[0]["type"], "legacy")
            self.assertEqual(events[1]["type"], "result")
            self.assertEqual(post.call_count, 2)

    def test_truncated_stream_is_not_retried(self):
        with patch("progress_ui.requests.post", return_value=response()) as post:
            with self.assertRaisesRegex(ValueError, "before a result"):
                list(pipeline_events("http://backend", "test", [], 60))
            post.assert_called_once()

    def test_terminal_error_is_not_retried(self):
        with patch("progress_ui.requests.post", return_value=response(events=[{
            "type": "error", "message": "Paper processing failed"}])) as post:
            with self.assertRaisesRegex(ValueError, "Paper processing failed"):
                list(pipeline_events("http://backend", "test", [], 60))
            post.assert_called_once()

    def test_repair_and_final_result_render(self):
        def screen():
            import streamlit as st
            from progress_ui import run_with_progress
            st.session_state["output"] = run_with_progress("http://backend", "test", [], 60)

        events = [
            {"type": "progress", "stage": "papers", "state": "done", "message": "Papers read"},
            {"type": "progress", "stage": "repair", "state": "running", "message": "Repairing code"},
            {"type": "heartbeat"},
            {"type": "result", "result": {"code_result": {"validation": {"status": "suspicious"}}}},
        ]
        with patch("progress_ui.pipeline_events", return_value=iter(events)):
            app = AppTest.from_function(screen).run(timeout=15)
        self.assertFalse(app.exception)
        self.assertTrue(any("Processing finished" in notice.value for notice in app.success))
        self.assertEqual(app.progress[0].value, 100)
        self.assertEqual(app.session_state["output"]["code_result"]["validation"]["status"], "suspicious")
        self.assertTrue(any("Repairing code" in text.value for text in app.text))

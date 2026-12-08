"""Unit tests for cobalto.suggest: the changes it makes to a suite without a
model (fill_expected) and the check of its lines (lint_suite), with text
outside ASCII, which the generated COBOL counts in bytes; and where the api
backend sends its requests (api_endpoint, call_api), against a server on
this machine only: no test reaches Anthropic's API or any other host."""
import http.server
import json
import os
import threading
import unittest
import urllib.error
from unittest import mock

import support  # noqa: F401  (puts src/ on sys.path)

from cobalto import suggest
from cobalto.cobolgen import cut, width
from cobalto.suggest import SYSTEM, fill_expected, lint_suite

MESSAGE = "EXPECT WS-NAME TO BE 'MUÑOS'"


def suite(case):
    return ("       TESTSUITE TSTENC 'Outside ASCII'\n"
            "       PROGRAM ENCNAME\n\n"
            f"       TESTCASE '{case}'\n"
            "           RUN\n"
            f"           {MESSAGE}\n")


def run_with(case, actual):
    """The model of a run where the EXPECT of the case failed, with the
    name of the case as the results file gives it back (60 bytes at most)."""
    failed = {"status": "failed", "kind": "EQUALS", "expected": "MUÑOS", "actual": actual, "message": MESSAGE}
    return {"suites": [{"cases": [{"name": cut(case, 60), "asserts": [failed]}]}]}


class FillExpectedTest(unittest.TestCase):
    def test_a_failed_expect_takes_the_actual_value(self):
        text, n = fill_expected(suite("same name"), run_with("same name", "MUÑOZ"))
        self.assertEqual(n, 1)
        self.assertIn("           EXPECT WS-NAME TO BE 'MUÑOZ'", text.splitlines())

    def test_a_case_whose_name_was_cut_in_bytes_is_found(self):
        # 59 characters and 70 bytes: the results give back its first 60 bytes
        case = "señal, ñandú, über, çà, Ωμέγα: a long name " + "A" * 16
        self.assertGreater(width(case), 60)
        self.assertLessEqual(len(case), 60)
        self.assertEqual(fill_expected(suite(case), run_with(case, "MUÑOZ"))[1], 1)

    def test_a_value_that_only_fits_in_characters_is_not_used(self):
        # EXPECT WS-NAME TO BE '...' would take 64 characters and 94 bytes
        text, n = fill_expected(suite("same name"), run_with("same name", "Ñ" * 30))
        self.assertEqual((n, text), (0, suite("same name")))


class SystemPromptTest(unittest.TestCase):
    def test_it_gives_the_rule_on_stops_in_a_suite_with_its_exception(self):
        # the parser rejects every stop in a suite (#80) but the STOP RUN that
        # ends a MOCK CALL or MOCK PARAGRAPH of a routine that does not return (#81)
        text = " ".join(SYSTEM.split())
        self.assertIn("no GOBACK, EXIT PROGRAM or STOP RUN in the suite (except the one in a MOCK below)", text)
        self.assertIn("a STOP RUN alone on its line in the block, or in a MOCK PARAGRAPH, ends the program", text)

    def test_it_gives_the_mock_and_the_verify_of_a_call_by_condition(self):
        # one MOCK CALL per activity of a dispatcher (#79)
        text = " ".join(SYSTEM.split())
        self.assertIn("MOCK CALL 'PROG' WHEN cond ... END-MOCK only the CALLs in which the COBOL condition holds",
                      text)
        self.assertIn("with no such MOCK an unmatched CALL fails the case", text)
        self.assertIn("VERIFY CALL 'PROG' WHEN cond NEVER HAPPENED counts the CALLs where cond holds", text)


class LintSuiteTest(unittest.TestCase):
    def test_a_line_of_72_characters_and_more_bytes_goes_past_column_72(self):
        line = "           MOVE 'ÑÑ" + "B" * 41 + "' TO WS-NAME"
        self.assertEqual((len(line), width(line)), (72, 74))
        self.assertIn("1 line(s) go past column 72", lint_suite(line + "\n"))

    def test_a_line_of_72_bytes_is_fine(self):
        line = "           MOVE 'Ñ" + "B" * 41 + "' TO WS-NAME"
        self.assertEqual(width(line), 72)
        self.assertEqual(lint_suite(line + "\n"), "")


class ApiEndpointTest(unittest.TestCase):
    """ANTHROPIC_BASE_URL, read as Anthropic's SDKs read it (#84). The
    environment of a Claude Code session may set it, so each test sets it
    or removes it."""

    def endpoint(self, value):
        with mock.patch.dict(os.environ):
            os.environ.pop("ANTHROPIC_BASE_URL", None)
            if value is not None:
                os.environ["ANTHROPIC_BASE_URL"] = value
            return suggest.api_endpoint()

    def refused(self, value):
        with self.assertRaises(suggest.SuggestError) as caught:
            self.endpoint(value)
        self.assertEqual(caught.exception.code, "E601")
        return caught.exception.message

    def test_unset_or_empty_it_is_anthropics_api(self):
        for value in (None, "", "   "):
            with self.subTest(value=value):
                self.assertEqual(self.endpoint(value), ("https://api.anthropic.com/v1/messages", "default"))

    def test_the_variable_is_the_base_and_the_path_of_the_api_goes_after_it(self):
        for value, url in (("https://gateway.example", "https://gateway.example/v1/messages"),
                           ("https://gateway.example/", "https://gateway.example/v1/messages"),
                           (" https://gateway.example/llm/anthropic ", "https://gateway.example/llm/anthropic/v1/messages"),
                           ("http://127.0.0.1:8080", "http://127.0.0.1:8080/v1/messages"),
                           ("https://gateway.example/llm?", "https://gateway.example/llm/v1/messages")):
            with self.subTest(value=value):
                self.assertEqual(self.endpoint(value), (url, "ANTHROPIC_BASE_URL"))

    def test_a_value_that_is_not_an_http_url_is_refused_before_any_request(self):
        for value in ("gateway.example:8080", "gateway.example", "ftp://gateway.example", "https://"):
            with self.subTest(value=value):
                self.assertIn("is not an http:// or https:// URL", self.refused(value))

    def test_a_secret_in_the_url_is_refused_and_never_shown(self):
        for value in ("https://someone:SECRET1@gateway.example", "https://gateway.example/?token=SECRET1",
                      "https://gateway.example/#SECRET1"):
            with self.subTest(value=value):
                message = self.refused(value)
                self.assertIn("a user, a password, a query or a fragment", message)
                self.assertNotIn("SECRET1", message)

    def test_a_port_that_is_not_a_number_is_refused(self):
        self.assertIn("port that is not a number", self.refused("https://gateway.example:abc"))


class StubGateway(http.server.BaseHTTPRequestHandler):
    """A gateway on 127.0.0.1 that keeps the request and gives back the
    answer the test chose."""
    answer = (200, "application/json", b"{}")
    seen = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        StubGateway.seen.append((self.path, dict(self.headers), json.loads(body)))
        status, kind, data = StubGateway.answer
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class CallApiTest(unittest.TestCase):
    """call_api against a stub gateway on this machine, with a made-up key."""
    KEY = "sk-test-not-a-real-key"
    TEXT = {"content": [{"type": "text", "text": "the suite"}], "stop_reason": "end_turn"}

    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), StubGateway)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}/llm"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, status, kind, data):
        StubGateway.answer, StubGateway.seen = (status, kind, data), []
        with mock.patch.dict(os.environ, {"ANTHROPIC_BASE_URL": self.base, "ANTHROPIC_API_KEY": self.KEY}):
            return suggest.call_api({"model": "a-model", "timeout": 10}, "the system", "the prompt", False)

    def failed(self, status, kind, data):
        with self.assertRaises(suggest.SuggestError) as caught:
            self.call(status, kind, data)
        self.assertEqual(caught.exception.code, "E601")
        return caught.exception.message

    def test_the_request_goes_to_the_gateway_with_the_same_headers_and_body(self):
        self.assertEqual(self.call(200, "application/json", json.dumps(self.TEXT).encode()), "the suite")
        [(path, headers, body)] = StubGateway.seen
        self.assertEqual(path, "/llm/v1/messages")
        headers = {k.lower(): v for k, v in headers.items()}
        self.assertEqual(headers["x-api-key"], self.KEY)
        self.assertEqual(headers["anthropic-version"], suggest.API_VERSION)
        self.assertEqual(headers["anthropic-beta"], suggest.API_BETA)
        self.assertEqual(body["model"], "a-model")
        self.assertEqual(body["system"], "the system")
        self.assertEqual(body["messages"], [{"role": "user", "content": "the prompt"}])
        self.assertEqual((body["fallbacks"], body["output_config"]), ("default", {"effort": "high"}))

    def test_a_gateway_that_rejects_a_field_gives_its_status_and_message(self):
        error = {"type": "error", "error": {"type": "invalid_request_error",
                                            "message": "fallbacks: Extra inputs are not permitted"}}
        message = self.failed(400, "application/json", json.dumps(error).encode())
        self.assertIn("HTTP 400 invalid_request_error: fallbacks: Extra inputs are not permitted", message)

    def test_an_answer_that_is_not_json_is_a_failure_of_the_backend(self):
        message = self.failed(200, "text/html", b"<html>Sign in</html>")
        self.assertIn("/llm/v1/messages is not JSON", message)

    def test_json_that_is_not_a_messages_response_is_a_failure_of_the_backend(self):
        self.assertIn("not a response of the Messages API", self.failed(200, "application/json", b'{"ok": true}'))

    def test_without_the_variable_the_request_goes_to_anthropics_api(self):
        # urlopen is replaced, so that nothing leaves this machine
        sent = []

        def refuse(req, timeout):
            sent.append(req.full_url)
            raise urllib.error.URLError("not sent in a test")

        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.KEY}), \
                mock.patch.object(suggest.urllib.request, "urlopen", refuse):
            os.environ.pop("ANTHROPIC_BASE_URL", None)
            with self.assertRaises(suggest.SuggestError):
                suggest.call_api({}, "the system", "the prompt", False)
        self.assertEqual(sent, ["https://api.anthropic.com/v1/messages"])


if __name__ == "__main__":
    unittest.main()

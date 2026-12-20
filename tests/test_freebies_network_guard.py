"""The claim and payment guard against a real local HTTP server.

tests/test_freebies_flow.py serves the store through page.route, where the
guard hands requests on with route.fallback(). Here no other route exists,
so this proves a matching claim really reaches the network, and that every
other claim or payment request is aborted before it leaves the browser.
The store's API host suffix is pointed at localhost for the test.
"""

from __future__ import annotations

import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import freebies  # noqa: E402

BACKPACK = "com.activision.callofduty.webstore2_a_0_0"


class Recorder(BaseHTTPRequestHandler):
    received: list[tuple[str, str]] = []

    def _reply(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        self._reply(b"<p>store</p>", "text/html")

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8")
        Recorder.received.append((self.path, body))
        self._reply(b'{"RESULT_CODE":0,"errorCode":"","errorMsg":""}', "application/json")

    def log_message(self, *args):
        return


class NetworkGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://localhost:{cls.server.server_address[1]}"
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Recorder.received = []
        patcher = patch.object(freebies, "API_HOST_SUFFIX", "localhost")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.capture = freebies.Capture()
        freebies.attach(self.page, self.capture)
        self.page.goto(self.base + "/")

    def post(self, path: str, body: str) -> str:
        return self.page.evaluate(
            """async ([url, body]) => {
                try {
                    const r = await fetch(url, {method: "POST",
                        headers: {"Content-Type": "application/x-www-form-urlencoded"}, body});
                    return "status " + r.status;
                } catch (e) { return "blocked"; }
            }""",
            [self.base + path, body],
        )

    def claim_paths(self) -> list[str]:
        return [path for path, _ in Recorder.received if path.endswith("/claim-freebie-reward")]

    def test_one_matching_claim_reaches_the_store(self):
        self.capture.expected_sku = BACKPACK
        body = f"user.userId=SHORT1&skuId={BACKPACK}&pricingScheme=FREEBIE"
        self.assertEqual(self.post("/claim-freebie-reward", body), "status 200")
        self.assertEqual(self.claim_paths(), ["/claim-freebie-reward"])
        self.assertEqual(Recorder.received[0][1], body)
        self.assertEqual(self.capture.claim_requests, 1)
        self.page.wait_for_timeout(300)
        self.assertEqual(self.capture.claim_results, [(200, 0, "")])
        # A second request for the same item is a double submit: aborted.
        self.assertEqual(self.post("/claim-freebie-reward", body), "blocked")
        self.assertEqual(len(self.claim_paths()), 1)
        self.assertEqual(self.capture.claim_blocked, 1)

    def test_a_claim_with_no_item_expected_is_aborted(self):
        body = f"skuId={BACKPACK}&pricingScheme=FREEBIE"
        self.assertEqual(self.post("/claim-freebie-reward", body), "blocked")
        self.assertEqual(Recorder.received, [])

    def test_a_claim_for_another_item_or_scheme_is_aborted(self):
        self.capture.expected_sku = BACKPACK
        for body in (
            "skuId=com.activision.callofduty.webstore_24_0_0&pricingScheme=FREEBIE",
            f"skuId={BACKPACK}&pricingScheme=PAID_CURRENCY",
            f"skuId={BACKPACK}",
        ):
            with self.subTest(body=body):
                self.assertEqual(self.post("/claim-freebie-reward", body), "blocked")
        self.assertEqual(Recorder.received, [])

    def test_payment_requests_are_always_aborted(self):
        self.capture.expected_sku = BACKPACK
        for path in ("/initPayment.action", "/v2/checkout", "/payment/start", "/pay"):
            with self.subTest(path=path):
                self.assertEqual(self.post(path, "sku=x"), "blocked")
        self.assertEqual(Recorder.received, [])
        self.assertEqual(self.capture.payment_blocked, 4)

    def test_other_store_requests_pass_untouched(self):
        self.assertEqual(self.post("/productPage/dynamicSkuInfo", "{}"), "status 200")
        self.assertEqual([path for path, _ in Recorder.received], ["/productPage/dynamicSkuInfo"])


if __name__ == "__main__":
    unittest.main()

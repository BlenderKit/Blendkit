import unittest
from unittest.mock import Mock, patch

from .. import search_price


def price(uuid):
    return {"versionUuid": uuid, "discountedPrice": 5.0}


def refused():
    return Mock(
        status_code=400,
        text="At most 100 version UUIDs per request.",
        json=Mock(return_value={"detail": {}, "statusCode": 400}),
    )


class TestQueryUserPrice(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(search_price._PRICE_CACHE, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.requested = []

    def query(self, uuids, unpriced=(), fail_from=None):
        def respond(url, method, headers, json_data, timeout):
            batch = json_data["version_uuids"]
            self.requested.append(batch)
            if fail_from is not None and len(self.requested) > fail_from:
                return refused()
            entries = [price(uuid) for uuid in batch if uuid not in unpriced]
            return Mock(status_code=200, json=Mock(return_value=entries))

        with patch.object(search_price.client_lib, "blocking_request", respond):
            result = search_price.query_user_price(uuids, page_size=len(uuids))
        return [entry["versionUuid"] for entry in result]

    def test_long_lists_are_split_to_the_server_limit(self):
        uuids = [f"v{i}" for i in range(250)]
        self.assertEqual(self.query(uuids), uuids)
        self.assertEqual([len(batch) for batch in self.requested], [100, 100, 50])

    def test_versions_without_a_price_are_not_requested_again(self):
        self.assertEqual(self.query(["a", "hidden"], unpriced=["hidden"]), ["a"])
        self.assertEqual(self.query(["a", "hidden", "b"]), ["a", "b"])
        self.assertEqual(self.requested, [["a", "hidden"], ["b"]])

    def test_refused_lookup_is_logged_and_retried(self):
        with self.assertLogs(search_price.bk_logger, level="WARNING") as logs:
            self.assertEqual(self.query(["a"], fail_from=0), [])
        self.assertIn("At most 100", logs.output[0])
        self.assertEqual(self.query(["a"]), ["a"])

    def test_failed_batch_keeps_earlier_prices(self):
        uuids = [f"v{i}" for i in range(150)]
        with self.assertLogs(search_price.bk_logger, level="WARNING"):
            self.assertEqual(self.query(uuids, fail_from=1), uuids[:100])

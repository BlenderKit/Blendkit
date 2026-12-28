import unittest
import uuid
from unittest.mock import Mock, patch

from .. import search_price


def price(version_uuid):
    return {"versionUuid": version_uuid, "discountedPrice": 5.0}


def uid(n):
    return str(uuid.UUID(int=n))


A, B, HIDDEN = uid(1), uid(2), uid(3)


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
            entries = [price(vu) for vu in batch if vu not in unpriced]
            return Mock(status_code=200, json=Mock(return_value=entries))

        with patch.object(search_price.client_lib, "blocking_request", respond):
            result = search_price.query_user_price(uuids, page_size=len(uuids))
        return [entry["versionUuid"] for entry in result]

    def test_long_lists_are_split_to_the_server_limit(self):
        uuids = [uid(i) for i in range(250)]
        self.assertEqual(self.query(uuids), uuids)
        self.assertEqual([len(batch) for batch in self.requested], [100, 100, 50])

    def test_versions_without_a_price_are_not_requested_again(self):
        self.assertEqual(self.query([A, HIDDEN], unpriced=[HIDDEN]), [A])
        self.assertEqual(self.query([A, HIDDEN, B]), [A, B])
        self.assertEqual(self.requested, [[A, HIDDEN], [B]])

    def test_refused_lookup_is_logged_and_retried(self):
        with self.assertLogs(search_price.bk_logger, level="WARNING") as logs:
            self.assertEqual(self.query([A], fail_from=0), [])
        self.assertIn("At most 100", logs.output[0])
        self.assertEqual(self.query([A]), [A])

    def test_failed_batch_keeps_earlier_prices(self):
        uuids = [uid(i) for i in range(150)]
        with self.assertLogs(search_price.bk_logger, level="WARNING"):
            self.assertEqual(self.query(uuids, fail_from=1), uuids[:100])

    def test_values_that_are_not_version_uuids_are_never_sent(self):
        # One non-UUID (e.g. an author's numeric id among search results)
        # makes the server refuse the whole lookup with 400.
        self.assertEqual(self.query(["123456", A, "", "not-a-uuid"]), [A])
        self.assertEqual(self.requested, [[A]])

    def test_no_request_when_no_value_is_a_version_uuid(self):
        self.assertEqual(self.query(["123456"]), [])
        self.assertEqual(self.requested, [])

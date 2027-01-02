import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from scripts.pages_publish import (
    RetryableError,
    VerificationError,
    api_get,
    check_artifact,
    validate_site,
    verify_main,
    wait_visible,
)

SHA = "a" * 40
NAME = "github-pages-123-1"
ID = 99
RUN = 123


def artifact(**updates):
    item = {"id": ID, "name": NAME, "expired": False, "size_in_bytes": 1024,
            "workflow_run": {"id": RUN}}
    item.update(updates)
    return item


def payload(*entries):
    return {"total_count": len(entries), "artifacts": list(entries)}


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.docs = Path(self.tmp.name)
        (self.docs / "index.html").write_text('<a href="rtms-2027-01-02.html">report</a>')
        (self.docs / "rtms-2027-01-02.html").write_text("<html>report</html>")

    def test_exact_commit_and_report(self):
        validate_site(self.docs, SHA, "2027-01-02", SHA)

    def test_manual_deploy_all_committed_docs(self):
        validate_site(self.docs, SHA, "", SHA)

    def test_wrong_source_sha(self):
        with self.assertRaises(VerificationError):
            validate_site(self.docs, SHA, "2027-01-02", "b" * 40)

    def test_missing_report(self):
        with self.assertRaises(VerificationError):
            validate_site(self.docs, SHA, "2027-01-03", SHA)

    def test_unlinked_report(self):
        (self.docs / "index.html").write_text("<html>index</html>")
        with self.assertRaises(VerificationError):
            validate_site(self.docs, SHA, "2027-01-02", SHA)

    def test_invalid_date(self):
        for date in ("../../index", "2027-02-30", "20270102"):
            with self.subTest(date=date), self.assertRaises(VerificationError):
                validate_site(self.docs, SHA, date, SHA)

    def test_empty_index(self):
        (self.docs / "index.html").write_text("")
        with self.assertRaises(VerificationError):
            validate_site(self.docs, SHA, "", SHA)


class ArtifactTests(unittest.TestCase):
    def test_exact_artifact(self):
        self.assertTrue(check_artifact(payload(artifact()), NAME, ID, RUN))

    def test_absent_and_other_names(self):
        self.assertFalse(check_artifact(payload(), NAME, ID, RUN))
        self.assertFalse(check_artifact(payload(artifact(name=NAME + "-other")), NAME, ID, RUN))

    def test_fail_closed_wrong_artifact(self):
        cases = (
            payload(artifact(id=ID + 1)),
            payload(artifact(expired=True)),
            payload(artifact(size_in_bytes=0)),
            payload(artifact(workflow_run={"id": RUN + 1})),
            payload(artifact(), artifact(id=ID + 1)),
            {"total_count": 2, "artifacts": [artifact()]},
            {"total_count": 0, "artifacts": None},
        )
        for example in cases:
            with self.subTest(example=example), self.assertRaises(VerificationError):
                check_artifact(example, NAME, ID, RUN)

    def test_missing_workflow_field_run_scoped_list(self):
        self.assertTrue(check_artifact(payload(artifact(workflow_run=None)), NAME, ID, RUN))

    def test_upload_then_empty_then_exact_and_settle(self):
        fetch = Mock(side_effect=[payload(), payload(artifact()), payload(artifact())])
        sleep = Mock()
        wait_visible(fetch, NAME, ID, RUN, sleep=sleep)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual([call.args for call in sleep.call_args_list], [(10,), (60,)])

    def test_visibility_disappears_requires_new_settle(self):
        fetch = Mock(side_effect=[payload(artifact()), payload(), payload(artifact()), payload(artifact())])
        sleep = Mock()
        wait_visible(fetch, NAME, ID, RUN, sleep=sleep)
        self.assertEqual([call.args for call in sleep.call_args_list], [(60,), (10,), (60,)])

    def test_transient_api_error_recovers(self):
        fetch = Mock(side_effect=[RetryableError("HTTP 503"), payload(artifact()), payload(artifact())])
        wait_visible(fetch, NAME, ID, RUN, sleep=Mock())
        self.assertEqual(fetch.call_count, 3)

    def test_bounded_absence_fails(self):
        fetch = Mock(return_value=payload())
        with self.assertRaises(VerificationError):
            wait_visible(fetch, NAME, ID, RUN, attempts=3, sleep=Mock())
        self.assertEqual(fetch.call_count, 3)

    def test_wrong_id_has_no_retry(self):
        fetch = Mock(return_value=payload(artifact(id=ID + 1)))
        with self.assertRaises(VerificationError):
            wait_visible(fetch, NAME, ID, RUN, sleep=Mock())
        self.assertEqual(fetch.call_count, 1)

    def test_main_head_matches(self):
        verify_main({"ref": "refs/heads/main", "object": {"sha": SHA}}, SHA)
        with self.assertRaises(VerificationError):
            verify_main({"ref": "refs/heads/main", "object": {"sha": "b" * 40}}, SHA)


class ApiTests(unittest.TestCase):
    @patch("scripts.pages_publish.urlopen")
    def test_read_only_json(self, open_url):
        open_url.return_value.__enter__.return_value = io.BytesIO(b'{"total_count":0,"artifacts":[]}')
        self.assertEqual(api_get("https://api.github.com/repos/owner/repo/actions/runs/123/artifacts", "test"), payload())
        request = open_url.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer test")

    @patch("scripts.pages_publish.urlopen")
    def test_http_errors(self, open_url):
        for status in (429, 500, 503):
            open_url.side_effect = HTTPError("url", status, "", {}, None)
            with self.assertRaises(RetryableError):
                api_get("https://api.github.com/", "test")
        for status in (401, 403, 404):
            open_url.side_effect = HTTPError("url", status, "", {}, None)
            with self.assertRaises(VerificationError):
                api_get("https://api.github.com/", "test")
        open_url.side_effect = URLError("temporary")
        with self.assertRaises(RetryableError):
            api_get("https://api.github.com/", "test")


if __name__ == "__main__":
    unittest.main()

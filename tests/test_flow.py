"""Offline checks: python -m unittest discover tests"""

import dataclasses
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jobbot import applications as app  # noqa: E402
from jobbot import apply, cli, judge  # noqa: E402
from jobbot.config import load_config  # noqa: E402
from jobbot.mailer import MailError  # noqa: E402
from jobbot.models import Classification, Job  # noqa: E402

ARGS = SimpleNamespace(dry_run=False, max=None, show_llm=False)


def config(**changes):
    return dataclasses.replace(load_config(), **changes)


class FakeSender:
    sent = []
    fail = False

    def __init__(self, *args):
        pass

    def __enter__(self):
        if self.fail:
            raise MailError("bad login")
        return self

    def __exit__(self, *exc):
        pass

    def send(self, recipient, **kwargs):
        self.sent.append(recipient)
        return "<id>"


class Sending(unittest.TestCase):
    def setUp(self):
        FakeSender.sent, FakeSender.fail = [], False
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.workspace = apply.Workspace(
            config(
                data_repo="", data_repo_token="", local_data_dir=folder.name,
                gmail_address="a@example.com", gmail_app_password="x", apply_max_per_run=5,
            )
        )
        record = app.record_from_job(Job("1", "Role", "Co", "", apply_email="hr@example.com"))
        record.update(status=app.QUEUED, subject="s", body="b")
        self.workspace.applications.write([record])

    def status(self):
        return self.workspace.applications.read()[0][0]["status"]

    def send(self):
        with mock.patch.object(apply, "GmailSender", FakeSender):
            return apply.send_queued(self.workspace, log=lambda *_: None)

    def test_sends_once(self):
        self.send()
        self.send()
        self.assertEqual(FakeSender.sent, ["hr@example.com"])
        self.assertEqual(self.status(), app.SENT)

    def test_crash_after_sending_never_resends(self):
        real, calls = apply.mutate, []

        def flaky(*args):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError("store down")
            return real(*args)

        with mock.patch.object(apply, "mutate", flaky), self.assertRaises(RuntimeError):
            self.send()
        self.send()
        self.assertEqual(len(FakeSender.sent), 1)
        self.assertEqual(self.status(), app.SENDING)

    def test_gmail_down_is_reported_as_failed(self):
        FakeSender.fail = True
        self.send()
        self.assertEqual(self.status(), app.FAILED)


class Judging(unittest.TestCase):
    def test_next_model_answers_when_quota_is_gone(self):
        ok = mock.Mock(status_code=200)
        ok.json.return_value = {"candidates": [{"content": {"parts": [{"text": "[]"}]}}]}
        answers = [mock.Mock(status_code=429), ok]
        with mock.patch.object(judge.requests, "post", side_effect=answers) as post:
            text = judge._post_with_retries(
                config(gemini_model="a", gemini_fallback_models=("b",), gemini_api_key="KEY"),
                {}, lambda *_: None, 1,
            )
        self.assertEqual(text, "[]")
        self.assertNotIn("KEY", post.call_args.args[0])

    def run_az(self, verdicts):
        job = Job("n1", "Robotics teacher", "Co", "u", description="Teach robotics and python")
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(
            cli, enrich_job=lambda j, session: j, judge_az=lambda *a, **k: verdicts,
            send_matches=mock.DEFAULT, run_apply_cycle=mock.DEFAULT,
        ) as fakes:
            cfg = config(apply_enabled=True, seen_db_path=os.path.join(folder, "s.json"), openai_api_key="")
            cli.run_legacy(cfg, [job], None, ARGS)
            applied = fakes["run_apply_cycle"].call_args
            return fakes["send_matches"].called, applied.args[1] if applied else []

    def test_llm_yes_is_sent_and_applied(self):
        sent, applied = self.run_az({"n1": Classification("HIGH_MATCH", 90, "", source="llm")})
        self.assertTrue(sent)
        self.assertEqual(len(applied), 1)

    def test_keyword_fallback_alerts_but_never_applies(self):
        sent, applied = self.run_az({})
        self.assertTrue(sent)
        self.assertEqual(applied, [])


class Outage(unittest.TestCase):
    def test_empty_scrape_alerts_and_fails(self):
        cfg = config(supabase_url="", remote_track_enabled=False)
        with mock.patch.multiple(
            cli, load_config=lambda: cfg, fetch_all_jobs=lambda session: [],
            run_legacy=mock.DEFAULT, send_text=mock.DEFAULT,
        ) as fakes, mock.patch.object(sys, "argv", ["jobbot"]):
            with self.assertRaises(SystemExit) as stop:
                cli.main()
        self.assertEqual(stop.exception.code, 1)
        self.assertTrue(fakes["send_text"].called)


if __name__ == "__main__":
    unittest.main()

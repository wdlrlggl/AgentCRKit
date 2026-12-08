"""Unit tests for the RC1.1 guarded model switch (no network, no real Magpie)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "core"))
import model_switch as ms  # noqa: E402

DS = "commandcode/deepseek/deepseek-v4.1-flash-fast"
GPT = "codex/gpt-6.2-sol"

BASE_CONFIG = """model = "{model}"
model_catalog_json = "magpie-desktop-models.json"
model_reasoning_effort = "high"

openai_base_url = "http://127.0.0.1:3425/backend-api/codex"

[model_providers.magpie]
name = "magpie"
base_url = "http://127.0.0.1:3425/v1"
wire_api = "responses"
requires_openai_auth = true
"""


def valid(_home, _text, _catalog):
    return {"ok": True, "parse": "ok", "provider": "test"}


def catalog_file(home: Path):
    (home / "magpie-desktop-models.json").write_text(json.dumps({
        "models": [{"slug": DS}, {"slug": GPT}]
    }), encoding="utf-8")


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentcrkit-switch-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        catalog_file(self.home)

    def write_config(self, model=DS, provider=True, catalog=True):
        text = BASE_CONFIG.format(model=model)
        if not provider:
            text = "\n".join(l for l in text.splitlines() if not l.startswith("model_provider"))
        if not catalog:
            text = "\n".join(l for l in text.splitlines() if not l.startswith("model_catalog_json"))
        if provider:
            text = text.replace(f'model = "{model}"',
                                f'model = "{model}"\nmodel_provider = "openai"')
        (self.home / "config.toml").write_text(text + "\n", encoding="utf-8")

    def lines(self):
        return (self.home / "config.toml").read_text(encoding="utf-8").splitlines()

    def test_resolve_target(self):
        self.assertEqual(ms.resolve_target("gpt"), GPT)
        self.assertEqual(ms.resolve_target("deepseek"), DS)
        self.assertEqual(ms.resolve_target("x/y"), "x/y")
        with self.assertRaises(ms.SwitchError):
            ms.resolve_target("nope")

    def test_provider_helpers(self):
        self.assertEqual(ms.provider_for_model(DS), "commandcode")
        self.assertEqual(ms.served_for_model(GPT), "gpt-6.2-sol")
        self.assertIsNone(ms.provider_for_model("bare-model"))

    def test_probe_requires_exact_correlated_gateway_evidence(self):
        now = time.time()
        row = {"agent": "codex", "session": "example-session",
               "response_id": "resp_example", "route_id": 1796650605304,
               "t": datetime.fromtimestamp(now, timezone.utc).isoformat(), "status": 200,
               "provider": "codex", "req": GPT, "served": "gpt-6.2-sol"}

        def verify(record, response_ok=True):
            return ms.probe_route(GPT, response_ok=response_ok, session_id="example-session",
                                  response_id="resp_example", started=now - 1, usage=record)

        positive = verify(row)
        self.assertTrue(positive["routeVerified"])
        self.assertEqual(positive["requestedModel"], GPT)
        self.assertEqual(positive["reportedModel"], "gpt-6.2-sol")
        self.assertEqual(positive["gateway"], "Magpie")
        self.assertEqual(verify(row, response_ok=False)["status"], "FAILED")
        self.assertEqual(positive["evidenceRecord"]["routeId"], 1796650605304)

        cases = ({"served": "gpt-6.2-sol-other"}, {"served": "prefix/gpt-6.2-sol"},
                 {"served": "codex/gpt-6.2"}, {"served": "gpt-6.2"}, {"served": None},
                 {"provider": "commandcode"}, {"session": "another-session"},
                 {"response_id": None}, {"response_id": "resp_other"},
                 {"req": "codex/gpt-6.2"}, {"status": 429}, {"t": "2000-01-01T00:00:00Z"})
        for override in cases:
            with self.subTest(override=override):
                result = verify(dict(row, **override))
                self.assertTrue(result["responseVerified"])
                self.assertFalse(result["routeVerified"])
                self.assertEqual(result["status"], "RESPONSE_VERIFIED_ROUTE_UNVERIFIED")

    def test_full_slug_and_provider_stripped_served_are_both_exact(self):
        now = time.time()
        row = {"agent": "codex", "session": "s-1", "response_id": "resp_1", "route_id": 1,
               "t": datetime.fromtimestamp(now, timezone.utc).isoformat(), "status": 200,
               "provider": "commandcode", "req": DS, "served": "deepseek/deepseek-v4.1-flash-fast"}
        result = ms.probe_route(DS, response_ok=True, session_id="s-1",
                                response_id="resp_1", started=now - 1, usage=row)
        self.assertTrue(result["routeVerified"], result)
        self.assertEqual(result["reportedModel"], "deepseek/deepseek-v4.1-flash-fast")
        self.assertTrue(ms.served_matches(DS, DS))
        self.assertFalse(ms.served_matches(DS, GPT))

    def test_served_matching_never_crosses_provider_or_uses_substrings(self):
        self.assertTrue(ms.served_matches("gpt-6.2-sol", GPT))
        self.assertTrue(ms.served_matches(GPT, GPT))
        for bad in ("gpt-6.2", "gpt-6.2-sol-extra", "x/gpt-6.2-sol", "gpt", "", None, "GPT-6.2-SOL"):
            with self.subTest(bad=bad):
                self.assertFalse(ms.served_matches(bad, GPT))
        # A provider prefix in served is only accepted when it is the full slug.
        self.assertFalse(ms.served_matches("commandcode/gpt-6.2-sol", GPT))
        # DeepSeek has an inner slash; stripping the provider must keep it intact.
        self.assertTrue(ms.served_matches("deepseek/deepseek-v4.1-flash-fast", DS))
        self.assertFalse(ms.served_matches("deepseek-v4.1-flash-fast", DS))

    def test_authorized_probe_without_hard_budget_blocks_before_apply(self):
        self.write_config()
        baseline = {path.name: path.read_bytes() for path in self.home.iterdir()}
        with mock.patch.object(ms, "gateway_listening") as gateway, \
                mock.patch.object(ms.subprocess, "run") as launch, \
                mock.patch.object(ms, "normalize_config") as apply:
            result = ms.perform_switch(self.home, "gpt", probe=True)
        gateway.assert_not_called()
        launch.assert_not_called()
        apply.assert_not_called()
        self.assertEqual(result["upstreamRouteStatus"], "BLOCKED")
        self.assertFalse(result["modelRequestSent"])
        self.assertFalse(result["configApplied"])
        self.assertEqual(baseline, {path.name: path.read_bytes() for path in self.home.iterdir()})

    def test_catalog_model_match(self):
        self.assertTrue(ms.catalog_has_model([DS, GPT], GPT))
        self.assertFalse(ms.catalog_has_model([DS], GPT))

    def test_preview_requires_exact_catalog_slug_and_never_probes_model(self):
        self.write_config()
        catalog = self.home / ms.txn.CATALOG_NAME
        catalog.write_text(json.dumps({"models": [{"slug": DS, "name": "nonexistent/model"}]}),
                           encoding="utf-8")
        baseline = {path.name: path.read_bytes() for path in self.home.iterdir()}
        with mock.patch.object(ms, "probe_route") as probe:
            result = ms.perform_switch(self.home, "nonexistent/model", dry_run=True)
        probe.assert_not_called()
        self.assertTrue(result["previewCompleted"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["catalogTargetVerified"])
        self.assertFalse(result["readyToApplyLocally"])
        self.assertEqual(result["upstreamRouteStatus"], "NOT_VERIFIED")
        self.assertEqual(baseline, {path.name: path.read_bytes() for path in self.home.iterdir()})

    def test_successful_preview_distinguishes_local_readiness_and_upstream_route(self):
        self.write_config()
        for reachable in (False, True):
            with self.subTest(reachable=reachable), \
                    mock.patch.object(ms, "gateway_listening", return_value=reachable):
                result = ms.perform_switch(self.home, "gpt", dry_run=True, validator=valid)
            self.assertTrue(result["ok"])
            self.assertTrue(result["catalogTargetVerified"])
            self.assertEqual(result["readyToApplyLocally"], reachable)
            self.assertEqual(result["upstreamRouteStatus"], "NOT_VERIFIED")

    def test_normalize_adds_dropped_keys(self):
        self.write_config(provider=False, catalog=False)
        result = ms.normalize_config(self.home, "openai", DS, validator=valid)
        self.assertTrue(result["parse"]["ok"])
        lines = self.lines()
        self.assertIn('model_provider = "openai"', lines)
        self.assertIn('model_catalog_json = "magpie-desktop-models.json"', lines)
        self.assertIn("set model_provider", result["changes"])
        self.assertIn("add model_catalog_json", result["changes"])

    def test_normalize_magpie_adds_unsupported(self):
        self.write_config(provider=False)
        result = ms.normalize_config(self.home, "magpie", DS, validator=valid)
        lines = self.lines()
        self.assertIn('model_provider = "magpie"', lines)
        self.assertIn('remote_compaction = "unsupported"', lines)
        self.assertTrue(any("remote_compaction" in c for c in result["changes"]))

    def test_normalize_rejects_catalog_without_model(self):
        self.write_config()
        (self.home / "magpie-desktop-models.json").write_text(
            json.dumps({"models": [{"slug": "other/model"}]}), encoding="utf-8")
        with self.assertRaises(ms.SwitchError):
            ms.normalize_config(self.home, "openai", DS, validator=valid)

    def test_switch_restores_config_after_runner_failure(self):
        self.write_config(provider=False, catalog=False)
        before = (self.home / "config.toml").read_bytes()
        with mock.patch.object(ms, "gateway_listening", return_value=True):
            result = ms.perform_switch(self.home, "deepseek", runner=lambda _m: (_ for _ in ()).throw(
                ms.SwitchError("magpie down")))
        self.assertFalse(result["ok"])
        self.assertEqual(before, (self.home / "config.toml").read_bytes())
        self.assertTrue((self.home / "model-switch-ledger.jsonl").is_file())

    def test_switch_success_restores_keys_and_ledger(self):
        self.write_config(model=GPT, catalog=False)
        before_sha = (self.home / "config.toml").read_text(encoding="utf-8")

        with mock.patch.object(ms, "gateway_listening", return_value=True), \
             mock.patch.object(ms, "ensure_lkg", return_value="lkg-test"):
            result = ms.perform_switch(self.home, "deepseek", validator=valid)
        self.assertTrue(result["ok"], result)
        lines = self.lines()
        self.assertIn(f'model = "{DS}"', lines)
        self.assertIn('model_provider = "openai"', lines)
        self.assertIn('model_catalog_json = "magpie-desktop-models.json"', lines)
        ledger = (self.home / "model-switch-ledger.jsonl").read_text(encoding="utf-8")
        self.assertEqual(len(ledger.strip().splitlines()), 1)
        self.assertNotEqual(before_sha, "\n".join(lines))


    def test_find_usage_requires_session_and_fresh_timestamp(self):
        data = self.tmp / "magpie"
        data.mkdir()
        now = time.time()
        old = datetime.fromtimestamp(now - 30, timezone.utc).isoformat()
        fresh = datetime.fromtimestamp(now + 1, timezone.utc).isoformat()
        records = [
            {"t": old, "agent": "codex", "session": "s1", "response_id": "resp_old",
             "provider": "codex", "status": 200},
            {"t": old, "agent": "codex", "session": "s2", "response_id": "resp_s2",
             "provider": "codex", "status": 200},
            {"t": fresh, "agent": "codex", "session": "s1", "response_id": "resp_new",
             "provider": "commandcode", "status": 200},
        ]
        (data / "usage.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        with mock.patch.object(ms, "magpie_data_dir", return_value=data):
            hit = ms.find_usage("s1", now, timeout=0.05)
            self.assertIsNotNone(hit)
            self.assertEqual(hit["provider"], "commandcode")
            self.assertIsNone(ms.find_usage("s1", now + 10, timeout=0.05))
            self.assertIsNone(ms.find_usage(None, now - 100, timeout=0.05))
            self.assertIsNone(ms.find_usage("other", now, timeout=0.05))
            exact = ms.find_usage("s1", now, timeout=0.05, response_id="resp_new")
            self.assertEqual(exact["response_id"], "resp_new")
            self.assertIsNone(ms.find_usage("s1", now, timeout=0.05, response_id="resp_old"))

    def test_find_usage_refuses_ambiguous_session_evidence(self):
        data = self.tmp / "magpie"
        data.mkdir()
        now = time.time()
        fresh = datetime.fromtimestamp(now + 1, timezone.utc).isoformat()
        records = [
            {"t": fresh, "agent": "codex", "session": "s1", "response_id": "resp_a",
             "provider": "codex", "req": GPT, "served": "gpt-6.2-sol", "status": 200},
            {"t": fresh, "agent": "codex", "session": "s1", "response_id": "resp_b",
             "provider": "codex", "req": GPT, "served": "gpt-6.2-sol", "status": 200},
        ]
        (data / "usage.jsonl").write_text(
            "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
        with mock.patch.object(ms, "magpie_data_dir", return_value=data):
            self.assertIsNone(ms.find_usage("s1", now, timeout=0.05))
            self.assertEqual(ms.find_usage("s1", now, timeout=0.05,
                                           response_id="resp_b")["response_id"], "resp_b")

    def test_record_from_another_client_or_older_run_is_rejected(self):
        now = time.time()
        base = {"agent": "codex", "session": "s1", "response_id": "resp_1", "route_id": 9,
                "t": datetime.fromtimestamp(now, timezone.utc).isoformat(), "status": 200,
                "provider": "codex", "req": GPT, "served": "gpt-6.2-sol"}
        # Another client (different agent) writing the same session id.
        other = dict(base, agent="claude")
        result = ms.probe_route(GPT, response_ok=True, session_id="s1",
                                response_id="resp_1", started=now - 1, usage=other)
        self.assertFalse(result["routeVerified"])
        # A historical row created before this request started.
        old = dict(base, t=datetime.fromtimestamp(now - 600, timezone.utc).isoformat())
        result = ms.probe_route(GPT, response_ok=True, session_id="s1",
                                response_id="resp_1", started=now - 1, usage=old)
        self.assertFalse(result["routeVerified"])
        self.assertEqual(result["status"], "RESPONSE_VERIFIED_ROUTE_UNVERIFIED")

    def test_idempotent_preview_reports_no_changes(self):
        self.write_config(model=GPT, provider=True)
        current = (self.home / "config.toml").read_text(encoding="utf-8")
        current = current.replace('model_provider = "openai"', 'model_provider = "magpie"')
        current += '\n[model_providers.magpie.capabilities]\nremote_compaction = "unsupported"\n'
        (self.home / "config.toml").write_text(current, encoding="utf-8")
        catalog = self.home / ms.txn.CATALOG_NAME
        catalog.write_text(json.dumps({"models": [{"slug": GPT}, {"slug": DS}]}),
                           encoding="utf-8")
        baseline = {path.name: path.read_bytes() for path in self.home.iterdir()}
        with mock.patch.object(ms, "gateway_listening", return_value=True):
            result = ms.perform_switch(self.home, "gpt", provider_mode="magpie",
                                       dry_run=True, validator=valid)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["changes"], [])
        self.assertTrue(result["readyToApplyLocally"])
        self.assertEqual(baseline, {path.name: path.read_bytes() for path in self.home.iterdir()})

    def test_write_checked_rejects_concurrent_change(self):
        path = self.home / "config.toml"
        path.write_text("model = \"a\"\n", encoding="utf-8")
        expected = ms.file_sha_opt(path)
        path.write_text("model = \"b\"\n", encoding="utf-8")
        with self.assertRaises(ms.ConcurrentWriteError):
            ms.write_checked(path, b"model = \"c\"\n", expected)
        self.assertEqual(path.read_text(encoding="utf-8"), "model = \"b\"\n")

    def test_normalize_aborts_when_config_changed(self):
        self.write_config()
        before = (self.home / "config.toml").read_bytes()
        with self.assertRaises(ms.ConcurrentWriteError):
            ms.normalize_config(self.home, "openai", DS, validator=valid,
                                expected_sha="0" * 64)
        self.assertEqual(before, (self.home / "config.toml").read_bytes())

    def test_rollback_failure_is_reported(self):
        self.write_config(provider=False, catalog=False)
        original = (self.home / "config.toml").read_bytes()

        real_write = ms.vault._write_atomic

        def writer(path, payload):
            if path.name == "config.toml" and payload == original:
                raise OSError("disk full")
            return real_write(path, payload)

        with mock.patch.object(ms, "gateway_listening", return_value=True), \
             mock.patch.object(ms.vault, "_write_atomic", side_effect=writer), \
             mock.patch.object(ms, "ensure_lkg", side_effect=OSError("LKG creation failed")):
            result = ms.perform_switch(self.home, "deepseek", validator=valid)
        self.assertFalse(result["ok"])
        self.assertFalse(result["rollbackOk"])
        self.assertIn("disk full", json.dumps(result["rollbackErrors"]))
        self.assertNotEqual(original, (self.home / "config.toml").read_bytes())

    def test_concurrent_writer_prevents_rollback_overwrite(self):
        self.write_config(model=GPT)

        def racing_validator(_home, _text, _catalog):
            (self.home / "config.toml").write_text('model = "external-writer"\n', encoding="utf-8")
            return {"ok": True, "parse": "ok", "provider": "test"}

        with mock.patch.object(ms, "gateway_listening", return_value=True):
            result = ms.perform_switch(self.home, "deepseek", validator=racing_validator)
        self.assertFalse(result["ok"])
        self.assertTrue(result["concurrentWriteSuspected"])
        self.assertFalse(result["rollbackOk"])
        self.assertIn("external-writer",
                      (self.home / "config.toml").read_text(encoding="utf-8"))
        self.assertTrue(result["rollbackErrors"])

    def test_thread_snapshot_and_migration_detection(self):
        db = self.home / "state_5.sqlite"
        con = sqlite3.connect(db)
        con.execute("create table threads (id text, model_provider text)")
        con.executemany("insert into threads values (?,?)",
                        [("a", "openai"), ("b", "openai")])
        con.commit()
        con.close()
        before = ms.thread_snapshot(self.home)
        self.assertEqual(before["counts"], {"openai": 2})
        con = sqlite3.connect(db)
        con.execute("update threads set model_provider='magpie' where id='b'")
        con.commit()
        con.close()
        after = ms.thread_snapshot(self.home)
        self.assertEqual(ms.thread_migrations(before, after),
                         [{"id": "b", "from": "openai", "to": "magpie"}])


if __name__ == "__main__":
    unittest.main(verbosity=2)

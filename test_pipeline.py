import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import pipeline


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(temp.name)
        pipeline.git("init", "-q")
        pipeline.git("config", "user.email", "ci@example.org")
        pipeline.git("config", "user.name", "CI test")
        self.write("api-proxies/hello/apiproxy/hello.xml")
        self.write("api-proxies/other/apiproxy/other.xml")
        self.write("apiproducts/basic.json", '{"name":"basic"}')
        for env in ("test", "prod"):
            for kind in ("targetservers", "caches", "keyvaluemaps"):
                self.write(f"environments/{env}/{kind}/settings.json", '{"name":"settings","entry":[]}')
        Path("sharedflows").mkdir()
        with ZipFile("sharedflows/auth.zip", "w") as archive:
            archive.writestr("sharedflowbundle/auth.xml", "<SharedFlowBundle/>")
        self.commit()

    def write(self, name, data="<APIProxy/>"):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    def commit(self):
        pipeline.git("add", "-A")
        pipeline.git("commit", "-qm", "test")

    def test_root_commit_and_defaults(self):
        jobs = pipeline.generate({})
        self.assertEqual(set(jobs), {"default", "stages", "lint hello", "lint other",
                                     "apis hello (test)", "apis other (test)"})

    def test_last_commit_only_and_nested_changes(self):
        self.write("api-proxies/other/apiproxy/other.xml", "previous")
        self.commit()
        self.write("api-proxies/hello/apiproxy/policies/one.xml")
        self.write("api-proxies/hello/apiproxy/policies/two.xml")
        self.write("api-proxies/other/README.md")
        self.write("environments/prod/caches/settings.json", '{"name":"settings","expiry":30}')
        self.commit()
        jobs = pipeline.generate({"RESOURCES": "all", "ENVIRONMENTS": "test,prod"})
        self.assertEqual(set(jobs) - {"default", "stages"}, {
            "lint hello", "apis hello (prod)", "apis hello (test)", "caches settings (prod)"})

    def test_deleted_resource_and_docs_are_noop(self):
        Path("api-proxies/hello/apiproxy/hello.xml").unlink()
        self.write("README.md")
        self.commit()
        self.assertIn("No matching resources", pipeline.generate({}))

    def test_deleted_policy_redeploys_remaining_bundle(self):
        path = "api-proxies/hello/apiproxy/policies/sample.xml"
        self.write(path)
        self.commit()
        Path(path).unlink()
        self.commit()
        self.assertIn("apis hello (test)", pipeline.generate({}))

    def test_selection_and_full_sync(self):
        self.write("README.md")
        self.commit()
        options = dict(SYNC_MODE="selected", RESOURCES="apis,sharedflows", NAMES="auth,hello",
                       ENVIRONMENTS="test,prod", LINT_PROXIES="false")
        jobs = pipeline.generate(options)
        self.assertEqual(set(jobs) - {"default", "stages"}, {
            "apis hello (test)", "apis hello (prod)", "sharedflows auth (test)", "sharedflows auth (prod)"})
        full = pipeline.generate(dict(SYNC_MODE="full", RESOURCES="all", ENVIRONMENTS="test,prod"))
        self.assertEqual(len([key for key in full if key.startswith("apiproducts ")]), 1)
        self.assertIn("apis other (prod)", full)
        self.assertIn("environments/prod/caches/settings.json", full["caches settings (prod)"]["script"][-1])

    def test_invalid_input(self):
        for options in [dict(SYNC_MODE="selected"), dict(SYNC_MODE="typo"), dict(RESOURCES="unknown"),
                        dict(ENVIRONMENTS="test;id"), dict(SYNC_MODE="selected", NAMES="missing")]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                pipeline.generate(options)

    def test_mismatched_name_fails(self):
        self.write("apiproducts/basic.json", '{"name":"wrong"}')
        with self.assertRaisesRegex(ValueError, "filename"):
            pipeline.generate(dict(RESOURCES="apiproducts"))

    def test_invalid_bundle_and_incomplete_kvm(self):
        Path("sharedflows/auth.zip").write_bytes(b"not a bundle")
        with self.assertRaises(pipeline.BadZipFile):
            pipeline.generate(dict(RESOURCES="sharedflows"))
        self.write("environments/test/keyvaluemaps/settings.json", '{"name":"settings"}')
        with self.assertRaisesRegex(ValueError, "entry array"):
            pipeline.generate(dict(RESOURCES="keyvaluemaps"))

    def test_filters_still_apply_in_changed_mode(self):
        jobs = pipeline.generate(dict(RESOURCES="apis,caches", NAMES="settings", ENVIRONMENTS="prod"))
        self.assertEqual(set(jobs) - {"default", "stages"}, {"caches settings (prod)"})

    def test_commands_parse_in_ci_image(self):
        try:
            from apigee import __main__ as cli
        except ImportError:
            self.skipTest("Install apigeecli or run in the CI image to check command arguments")
        jobs = pipeline.generate(dict(RESOURCES="all", APIGEE_PASSWORD="never-include-this"))
        self.assertNotIn("never-include-this", json.dumps(jobs))
        checked = set()
        for job in jobs.values():
            if not isinstance(job, dict) or "resource_group" not in job:
                continue
            _, executable, kind, action, *args = shlex.split(job["script"][-1])
            self.assertEqual(executable, "apigee")
            command = getattr(cli, kind).commands[action]
            with command.make_context(action, args + ["-u", "tester", "-p", "dummy", "-o", "org"]):
                checked.add(kind)
        self.assertEqual(checked, set(pipeline.STAGES))

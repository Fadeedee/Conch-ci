import contextlib
import importlib.util
import io
import pathlib
import subprocess
import sys
import unittest
from unittest import mock


SCRIPT_PATH = pathlib.Path(__file__).with_name("cri_image_e2e.py")


def load_module():
    spec = importlib.util.spec_from_file_location("cri_image_e2e", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class CriImageE2ETest(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.image_ref = "localhost:5000/conch/e2b:ci"
        self.alias_ref = "localhost/conch/e2b:local"
        self.repo_digest = "localhost:5000/conch/e2b@sha256:abc123"
        self.alias_digest = "localhost/conch/e2b@sha256:abc123"
        self.image = {
            "id": "sha256:abc123",
            "repoTags": [self.image_ref, self.alias_ref],
            "repoDigests": [self.repo_digest, self.alias_digest],
            "size": "4096",
            "spec": {"image": self.image_ref},
        }

    def test_find_image_matches_exact_tag_or_digest(self):
        document = {"images": [self.image]}

        self.assertEqual(self.module.find_image(document, self.image_ref), self.image)
        self.assertEqual(self.module.find_image(document, self.repo_digest), self.image)
        self.assertIsNone(self.module.find_image(document, "localhost:5000/conch/e2b"))

    def test_validate_image_requires_identity_and_positive_size(self):
        repo_digest = self.module.validate_image(self.image, self.image_ref)

        self.assertEqual(repo_digest, self.repo_digest)

        invalid = dict(self.image, size="0")
        with self.assertRaisesRegex(AssertionError, "positive size"):
            self.module.validate_image(invalid, self.image_ref)

    def test_validate_inspect_requires_kind_and_components(self):
        inspect = {
            "status": self.image,
            "info": {
                "conch": {
                    "kind": "sandbox-base",
                    "components": ["rootfs", "sandbox"],
                }
            },
        }

        self.module.validate_inspect(
            inspect,
            self.image_ref,
            expected_kind="sandbox-base",
            expected_components={"rootfs", "sandbox"},
        )

        inspect["info"]["conch"] = {"kind": "sandbox-snapshot"}
        with self.assertRaisesRegex(AssertionError, "kind"):
            self.module.validate_inspect(
                inspect,
                self.image_ref,
                expected_kind="sandbox-base",
                expected_components={"rootfs", "sandbox"},
            )

    def test_validate_version_uses_crictl_text_output(self):
        output = """Version:  v1
RuntimeName:  conch
RuntimeVersion:  0.1.0
RuntimeApiVersion:  v1
"""

        self.module.validate_version(output)

        with self.assertRaisesRegex(AssertionError, "runtime name"):
            self.module.validate_version(output.replace("conch", "containerd"))

    def test_parse_pull_image_ref_requires_digest(self):
        output = "Image is up to date for sha256:abc123\n"

        self.assertEqual(self.module.parse_pull_image_ref(output), "sha256:abc123")

        with self.assertRaisesRegex(AssertionError, "imageRef"):
            self.module.parse_pull_image_ref("Image pulled successfully\n")

    def test_run_test_exercises_image_service_lifecycle(self):
        inspect = {
            "status": self.image,
            "info": {
                "conch": {
                    "kind": "sandbox-base",
                    "components": ["rootfs", "sandbox"],
                }
            },
        }

        class FakeCrictl:
            def __init__(fake_self, endpoint, timeout):
                fake_self.calls = []
                fake_self.removed = False

            def run(fake_self, *args, check=True):
                fake_self.calls.append(args)
                if args == ("version",):
                    stdout = "RuntimeName: conch\nRuntimeApiVersion: v1\n"
                    return subprocess.CompletedProcess(args, 0, stdout, "")
                if args[0] == "pull":
                    stdout = "Image is up to date for sha256:abc123\n"
                    return subprocess.CompletedProcess(args, 0, stdout, "")
                if args[0] == "rmi":
                    fake_self.removed = True
                    return subprocess.CompletedProcess(args, 0, "", "")
                if args[0] == "inspecti" and fake_self.removed:
                    return subprocess.CompletedProcess(args, 1, "", "no such image")
                return subprocess.CompletedProcess(args, 0, "", "")

            def json(fake_self, *args):
                fake_self.calls.append(args)
                if args[0] == "images":
                    return {"images": [] if fake_self.removed else [self.image]}
                if args[0] == "inspecti":
                    return inspect
                raise AssertionError(f"unexpected JSON command: {args!r}")

        fake = FakeCrictl("unused", "unused")
        with mock.patch.object(self.module, "Crictl", return_value=fake):
            with contextlib.redirect_stdout(io.StringIO()):
                self.module.run_test(
                    "unix:///tmp/conch-cri.sock",
                    self.image_ref,
                    "sandbox-base",
                    "15m",
                )

        self.assertEqual(
            [call[0] for call in fake.calls],
            [
                "version",
                "pull",
                "images",
                "inspecti",
                "inspecti",
                "inspecti",
                "rmi",
                "images",
                "inspecti",
                "inspecti",
                "inspecti",
                "inspecti",
                "inspecti",
            ],
        )


if __name__ == "__main__":
    unittest.main()

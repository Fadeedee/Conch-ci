import pathlib
import unittest


class E2EWorkflowCriTest(unittest.TestCase):
    def test_image_job_enables_and_exercises_cri(self):
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        workflow = repo_root.joinpath(".github/workflows/e2e-ci.yml").read_text()

        self.assertIn("uses: ./.github/actions/setup-crictl", workflow)
        self.assertIn('echo "CONCH_CRI_SOCKET=$cri_socket"', workflow)
        self.assertIn("cri:\n            enabled: true", workflow)
        self.assertIn("test -S \"$CONCH_CRI_SOCKET\"", workflow)
        self.assertIn(".github/scripts/cri_image_e2e.py", workflow)
        self.assertIn('--image "$CONCH_E2B_REMOTE_BOOT_IMAGE"', workflow)
        self.assertIn("--expected-kind sandbox-base", workflow)


if __name__ == "__main__":
    unittest.main()

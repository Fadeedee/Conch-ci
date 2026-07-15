import pathlib
import unittest


class SetupCrictlActionTest(unittest.TestCase):
    def test_pins_matching_crictl_release_and_verifies_checksum(self):
        repo_root = pathlib.Path(__file__).resolve().parents[2]
        action = repo_root.joinpath(".github/actions/setup-crictl/action.yml").read_text()

        self.assertIn("default: v1.36.0", action)
        self.assertIn("sha256sum -c", action)
        self.assertIn("crictl-${VERSION}-linux-${ARCH}.tar.gz.sha256", action)
        self.assertIn('echo "$INSTALL_DIR" >> "$GITHUB_PATH"', action)


if __name__ == "__main__":
    unittest.main()

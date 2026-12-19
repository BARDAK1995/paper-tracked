"""pt.py finds the plugin folder and reads the home_dir setting, and it refuses a home folder it cannot use."""
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
REPO = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))

import pt  # noqa: E402


def run(*argv):
    return subprocess.run([sys.executable, str(SCRIPTS / "pt.py"), *argv],
                          capture_output=True, text=True)


class HomeDir(unittest.TestCase):
    def test_default_value_resolves_under_the_user_home(self):
        self.assertEqual(pt.home_dir("~/papertracked"), Path.home() / "papertracked")

    def test_tilde_alone_is_the_user_home(self):
        self.assertEqual(pt.home_dir("~"), Path.home())

    def test_absolute_path_is_kept(self):
        absolute = Path.home() / "elsewhere"
        self.assertEqual(pt.home_dir(str(absolute)), absolute)

    def test_unfilled_placeholder_is_refused(self):
        with self.assertRaisesRegex(pt.UsageError, "did not reach"):
            pt.home_dir("${user_config.home_dir}")

    def test_empty_value_is_refused(self):
        with self.assertRaisesRegex(pt.UsageError, "did not reach"):
            pt.home_dir("")

    def test_refusal_names_a_configure_command_that_works(self):
        # `claude plugin configure` needs the plugin's id, which joins its name and its marketplace.
        with self.assertRaises(pt.UsageError) as caught:
            pt.home_dir("${user_config.home_dir}")
        self.assertIn("claude plugin configure paper-tracked@paper-tracked", str(caught.exception))

    def test_relative_path_is_refused(self):
        with self.assertRaisesRegex(pt.UsageError, "neither"):
            pt.home_dir("papertracked")


class InfoCommand(unittest.TestCase):
    def test_plugin_folder_is_the_folder_that_holds_the_script(self):
        self.assertEqual(pt.PLUGIN_ROOT, REPO)

    def test_info_prints_the_resolved_paths(self):
        result = run("info", "--home", "~/papertracked")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], f"PaperTracked {pt.plugin_version()}")
        self.assertEqual(lines[1], f"plugin folder  {REPO}")
        self.assertTrue(lines[2].startswith(f"home folder    {Path.home() / 'papertracked'} ("))

    def test_info_refuses_an_unfilled_setting_with_exit_2(self):
        result = run("info", "--home", "${user_config.home_dir}")
        self.assertEqual(result.returncode, 2)
        self.assertIn("home_dir setting did not reach", result.stderr)


if __name__ == "__main__":
    unittest.main()

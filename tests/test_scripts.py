import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "scripts" / "install.sh"
UNINSTALL = ROOT / "scripts" / "uninstall.sh"
APT = ("sudo apt-get install -y ydotool wl-clipboard libportaudio2 "
       "python3-venv python3-dev build-essential")
ROOT_GUARD = ('if [ "$(id -u)" -eq 0 ]; then echo "Run as your normal user, without sudo; '
              'the script calls sudo itself where needed." >&2; exit 1; fi')
REBOOT = ("Reboot once (or log out, wait 15 seconds, and log back in) so the new input group "
          "applies to your session and to the ydotoold service.")


def run_script(script, *args, home):
    env = dict(os.environ, HOME=home)
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("XDG_DATA_HOME", None)
    env.pop("XDG_STATE_HOME", None)
    return subprocess.run(["bash", str(script), *args], env=env, capture_output=True,
                          text=True, timeout=60)


class ScriptFilesTest(unittest.TestCase):
    def test_bash_syntax(self):
        for s in (INSTALL, UNINSTALL, ROOT / "bin" / "vtt"):
            r = subprocess.run(["bash", "-n", str(s)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_udev_rule(self):
        text = (ROOT / "packaging" / "80-vtt-uinput.rules").read_text()
        self.assertIn('GROUP="input"', text)
        self.assertIn('MODE="0660"', text)
        self.assertIn('KERNEL=="uinput"', text)

    def test_service_unit(self):
        text = (ROOT / "packaging" / "vtt-ydotoold.service").read_text()
        self.assertIn("--socket-path=%t/vtt-ydotool.sock", text)
        self.assertIn("--socket-own=%U:%G", text)
        self.assertIn("Restart=on-failure", text)
        self.assertIn("RestartSec=2", text)
        self.assertIn("WantedBy=default.target", text)

    def test_desktop_template(self):
        text = (ROOT / "packaging" / "vtt.desktop.in").read_text()
        for needle in ("Name=VTT", "GenericName=Speech to text", "Icon=vtt",
                       "Categories=Utility;Accessibility;", "StartupWMClass=vtt"):
            self.assertIn(needle, text)

    def test_scripts_refuse_root_right_after_argument_parsing(self):
        for script in (INSTALL, UNINSTALL):
            text = script.read_text()
            self.assertIn(ROOT_GUARD, text, script.name)
            # the guard follows the argument loop and precedes any real work
            self.assertLess(text.index("done\n"), text.index(ROOT_GUARD), script.name)
            self.assertLess(text.index(ROOT_GUARD), text.index("ok()"), script.name)

    def test_readme_install_and_troubleshooting(self):
        text = (ROOT / "README.md").read_text()
        self.assertIn("without sudo", text)
        self.assertIn(REBOOT, text)
        self.assertIn("systemctl --user restart vtt-ydotoold", text)
        self.assertIn("systemctl --user list-unit-files | grep ydotool", text)
        self.assertIn("python3-venv", text)
        self.assertIn("ydotool cannot type", text)

    def test_launcher_executable(self):
        self.assertTrue(os.access(ROOT / "bin" / "vtt", os.X_OK))
        self.assertTrue(os.access(INSTALL, os.X_OK))
        self.assertTrue(os.access(UNINSTALL, os.X_OK))

    def test_license(self):
        text = (ROOT / "LICENSE").read_text()
        self.assertIn("MIT License", text)
        self.assertIn("2026 cam", text)


class DryRunTest(unittest.TestCase):
    def test_install_dry_run(self):
        with tempfile.TemporaryDirectory() as home:
            r = run_script(INSTALL, "--dry-run", home=home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn(APT, r.stdout)
            # Either the step is planned or the machine already has it (installed before).
            self.assertTrue("usermod -aG input" in r.stdout or "is in the input group" in r.stdout)
            self.assertIn("80-vtt-uinput.rules", r.stdout)
            self.assertIn(REBOOT, r.stdout)
            self.assertEqual(list(Path(home).rglob("*")), [])

    def test_install_dry_run_no_sudo(self):
        with tempfile.TemporaryDirectory() as home:
            r = run_script(INSTALL, "--dry-run", "--no-sudo", home=home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(list(Path(home).rglob("*")), [])

    def test_uninstall_dry_run(self):
        with tempfile.TemporaryDirectory() as home:
            r = run_script(UNINSTALL, "--dry-run", home=home)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("sudo gpasswd -d", r.stdout)
            self.assertIn("80-vtt-uinput.rules", r.stdout)
            self.assertEqual(list(Path(home).rglob("*")), [])


if __name__ == "__main__":
    unittest.main()

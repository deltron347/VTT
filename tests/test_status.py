import unittest

from vtt import status


def ok_import(name):
    return object()


class StatusTests(unittest.TestCase):
    def run_check(self, which=lambda n: "/usr/bin/" + n, access=lambda p, m: True,
                  groups=lambda: [], importer=ok_import, exists=lambda p: True):
        return {c.name: c for c in status.check(
            env={"XDG_RUNTIME_DIR": "/r"}, which=which, access=access, groups=groups,
            importer=importer, exists=exists)}

    def test_names(self):
        self.assertEqual(list(self.run_check()), [
            "ydotool installed", "ydotoold socket", "/dev/uinput writable",
            "input group", "wl-copy installed", "PortAudio"])

    def test_ydotool_missing(self):
        c = self.run_check(which=lambda n: None if n == "ydotool" else "/x")["ydotool installed"]
        self.assertFalse(c.ok)
        self.assertTrue(c.fix)
        self.assertIn("scripts/install.sh", c.fix)

    def test_all_ok_and_input_group(self):
        import grp
        try:
            gid = grp.getgrnam("input").gr_gid
        except KeyError:
            self.skipTest("no input group")
        res = self.run_check(groups=lambda: [gid])
        self.assertTrue(all(c.ok for c in res.values()))
        self.assertFalse(self.run_check(groups=lambda: [])["input group"].ok)

    def test_socket_and_uinput(self):
        seen = []
        res = self.run_check(exists=lambda p: seen.append(p) or False,
                             access=lambda p, m: False)
        self.assertEqual(seen, ["/r/vtt-ydotool.sock"])
        self.assertFalse(res["ydotoold socket"].ok)
        self.assertFalse(res["/dev/uinput writable"].ok)

    def test_portaudio(self):
        def bad(name):
            raise OSError("PortAudio library not found")
        c = self.run_check(importer=bad)["PortAudio"]
        self.assertFalse(c.ok)
        self.assertIn("log out, wait 15 seconds, and log back in", c.fix)

    def test_wlcopy_missing(self):
        c = self.run_check(which=lambda n: None if n == "wl-copy" else "/x")["wl-copy installed"]
        self.assertFalse(c.ok)


if __name__ == "__main__":
    unittest.main()

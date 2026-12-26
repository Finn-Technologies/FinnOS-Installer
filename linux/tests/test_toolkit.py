import unittest

from finnos_installer import toolkit
from finnos_installer.toolkit import GTK, OVERRIDE, QT


class Preferred(unittest.TestCase):
    def test_desktops(self):
        for name, expected in {
            "KDE": QT,
            "LXQt": QT,
            "Lubuntu:LXQt": QT,
            "DDE": QT,
            "GNOME": GTK,
            "ubuntu:GNOME": GTK,
            "XFCE": GTK,
            "X-Cinnamon": GTK,
            "COSMIC": GTK,
            "sway": GTK,
            "something-new": GTK,
        }.items():
            with self.subTest(name):
                self.assertEqual(toolkit.preferred({"XDG_CURRENT_DESKTOP": name}), expected)

    def test_fallback_variables(self):
        self.assertEqual(toolkit.preferred({}), GTK)
        self.assertEqual(toolkit.preferred({"DESKTOP_SESSION": "plasma"}), QT)
        self.assertEqual(toolkit.preferred({"KDE_FULL_SESSION": "true"}), QT)
        self.assertEqual(toolkit.preferred({"XDG_CURRENT_DESKTOP": "GNOME", "KDE_FULL_SESSION": "true"}), GTK)


class Choose(unittest.TestCase):
    KDE = {"XDG_CURRENT_DESKTOP": "KDE"}

    def test_override_order(self):
        def every(_):
            return True

        self.assertEqual(toolkit.choose(None, self.KDE, every), QT)
        self.assertEqual(toolkit.choose(None, {**self.KDE, OVERRIDE: "gtk"}, every), GTK)
        self.assertEqual(toolkit.choose(QT, {OVERRIDE: "gtk"}, every), QT)
        self.assertEqual(toolkit.choose(None, {**self.KDE, OVERRIDE: "motif"}, every), QT)

    def test_missing_toolkit(self):
        self.assertEqual(toolkit.choose(None, self.KDE, lambda name: name == GTK), GTK)
        self.assertEqual(toolkit.choose(None, {}, lambda name: name == QT), QT)
        with self.assertRaises(toolkit.ToolkitMissing):
            toolkit.choose(None, {}, lambda _: False)


if __name__ == "__main__":
    unittest.main()

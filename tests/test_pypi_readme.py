import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
from pypi_readme import absolutize  # noqa: E402

RAW = "https://raw.githubusercontent.com/workingBen/host-headroom/v1.1.0/"


class Absolutize(unittest.TestCase):
    def test_relative_src_and_srcset_point_at_the_tag(self):
        out = absolutize('<source srcset="assets/a.svg"><img src="docs/b.gif">', "v1.1.0")
        self.assertEqual(out, '<source srcset="%sassets/a.svg"><img src="%sdocs/b.gif">'
                         % (RAW, RAW))

    def test_absolute_and_anchor_links_are_left_alone(self):
        text = ('<img src="https://img.shields.io/x"><a href="#config">'
                '<a href="mailto:x@example.com"><a href="/abs">')
        self.assertEqual(absolutize(text, "v1.1.0"), text)

    def test_the_real_readme_has_no_relative_paths_left(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "README.md"), encoding="utf-8") as f:
            out = absolutize(f.read(), "v1.1.0")
        self.assertIn(RAW + "assets/banner-light.svg", out)
        self.assertNotRegex(out, r'(src|srcset)="(assets|docs)/')


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Point the README's relative pictures at GitHub, for the PyPI page.

    python3 scripts/pypi_readme.py README.md v1.1.0

PyPI shows the README as the project page but can't resolve repo-relative
paths, so the banner and hero GIF would be broken there. The release workflow
runs this on its own checkout just before building; the committed README keeps
its relative paths, which GitHub resolves.
"""
import re
import sys

RAW = "https://raw.githubusercontent.com/workingBen/host-headroom/%s/"
_REL = re.compile(r'\b(src|srcset|href)="(?![a-z][a-z0-9+.-]*:|#|/)([^"]+)"')


def absolutize(text, ref):
    return _REL.sub(lambda m: '%s="%s%s"' % (m.group(1), RAW % ref, m.group(2)), text)


def main(argv):
    if len(argv) != 2:
        print("usage: pypi_readme.py README.md REF", file=sys.stderr)
        return 2
    path, ref = argv
    with open(path, encoding="utf-8") as f:
        text = f.read()
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(absolutize(text, ref))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

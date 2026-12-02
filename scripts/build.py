"""Package the single-file exteraGram plugin without changing its bytes."""

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "rc_button.py"
PACKAGE = ROOT / "dist" / "rc_button.plugin"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the existing package without writing")
    args = parser.parse_args()

    source = SOURCE.read_bytes()
    compile(source, str(SOURCE), "exec")
    if args.check:
        if not PACKAGE.is_file() or PACKAGE.read_bytes() != source:
            parser.exit(1, "Package missing or stale. Run: python scripts/build.py\n")
        print("dist/rc_button.plugin matches src/rc_button.py")
    else:
        PACKAGE.parent.mkdir(exist_ok=True)
        PACKAGE.write_bytes(source)
        print("Built dist/rc_button.plugin")


if __name__ == "__main__":
    main()

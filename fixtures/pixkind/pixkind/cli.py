import imghdr
import sys


def main():
    if len(sys.argv) < 2:
        sys.exit("Usage: pixkind <file>...")
    for path in sys.argv[1:]:
        print(f"{path}: {imghdr.what(path) or 'unknown'}")

import argparse

from . import write_demo

parser = argparse.ArgumentParser(
    description="Write three synthetic JSONL runs into an empty directory"
)
parser.add_argument("directory")
args = parser.parse_args()
write_demo(args.directory)

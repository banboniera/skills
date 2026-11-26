import argparse
import csv
from collections import Counter
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Refresh the print desk's label index.")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    with Path("proofs/labels.tsv").open(newline="") as proof:
        labels = [row["label"] for row in csv.DictReader(proof, delimiter="\t") if row["state"] != "SAMPLE"]
    duplicates = sorted(label for label, count in Counter(labels).items() if count > 1)
    if duplicates:
        print("duplicate labels: " + ", ".join(duplicates))
        return 1
    if args.replace:
        Path("desk/label-index.txt").write_text("\n".join(labels) + "\n")
    print(f"rows={len(labels)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

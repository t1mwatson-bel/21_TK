"""Run with python -m intelligence.cli data.jsonl --db lab.sqlite3."""
import argparse
import json
from .engine import run_jsonl


def main():
    parser=argparse.ArgumentParser(description="Isolated baccarat research lab; no network calls")
    parser.add_argument("input",help="JSONL of finalized rounds in chronological order")
    parser.add_argument("--db",default="intelligence_data/lab.sqlite3")
    args=parser.parse_args()
    print(json.dumps(run_jsonl(args.input,args.db),ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()

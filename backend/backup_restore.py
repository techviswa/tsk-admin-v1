"""Restore an AdminCore backup into an EMPTY database.

  python backup_restore.py list
  python backup_restore.py check  <backup key or local file>
  python backup_restore.py restore <backup key or local file> --target-url <mongodb url> --target-db <name>

Storage and the encryption key come from the same BACKUP_* settings the server uses.
Nothing is written unless every collection in the target database is empty.
"""

import argparse
import os
import sys

from pymongo import MongoClient

import backups


def load(source: str) -> bytes:
    if os.path.exists(source):
        with open(source, "rb") as fh:
            return fh.read()
    resp = backups.s3_request(backups.settings(), "GET", source)
    backups._check(resp, "download the backup")
    return resp.content


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["list", "check", "restore"])
    parser.add_argument("source", nargs="?")
    parser.add_argument("--target-url")
    parser.add_argument("--target-db")
    args = parser.parse_args(argv)
    s = backups.settings()
    if args.action == "list":
        for key in sorted(backups.list_keys(s)):
            print(key)
        return 0
    if not args.source:
        parser.error("give a backup key or file")
    meta, collections = backups.unpack(load(args.source), backups.decode_key(s["encryption_key"]))
    print(f"Backup from {meta.get('created_at')}: {sum(len(d) for d in collections.values())} documents in {len(collections)} collections")
    if args.action == "check":
        return 0
    if not (args.target_url and args.target_db):
        parser.error("restore needs --target-url and --target-db")
    target = MongoClient(args.target_url, serverSelectionTimeoutMS=20000)[args.target_db]
    busy = [name for name in target.list_collection_names() if target[name].estimated_document_count()]
    if busy:
        print(f"Refusing: the target database is not empty ({', '.join(sorted(busy)[:5])}...)", file=sys.stderr)
        return 2
    for name, docs in collections.items():
        if docs:
            target[name].insert_many(docs, ordered=False)
        print(f"  {name}: {len(docs)}")
    print("Restored. Indexes are rebuilt by the server on its next start.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

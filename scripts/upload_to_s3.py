"""
Upload the IPCC PDFs from ./data to S3.

- Creates the bucket if it doesn't exist (versioning + EventBridge notifications on).
- Sorts each PDF into raw/ipcc/ar6/<wg1|wg2|wg3|syr>/ based on its file name.
- Skips files already uploaded with the same content (SHA-256 stored as object metadata),
  so you can rerun it safely.

Usage (from the project root):
    python scripts/upload_to_s3.py
"""

import hashlib
import os
import sys
from pathlib import Path

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.exceptions import ClientError

# ---- Settings -------------------------------------------------------------
PROFILE = os.environ.get("AWS_PROFILE", "ipcc-rag")
REGION = os.environ.get("AWS_REGION", "eu-north-1")
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
RAW_PREFIX = "raw/ipcc/ar6"
# ---------------------------------------------------------------------------

session = boto3.Session(profile_name=PROFILE, region_name=REGION)
s3 = session.client("s3")
account = session.client("sts").get_caller_identity()["Account"]
BUCKET = os.environ.get("IPCC_BUCKET", f"ipcc-rag-{account}-{REGION}")


def ensure_bucket() -> None:
    try:
        s3.head_bucket(Bucket=BUCKET)
        print(f"Bucket exists: {BUCKET}")
        return
    except ClientError as e:
        if e.response["Error"]["Code"] not in ("404", "NoSuchBucket"):
            raise

    print(f"Creating bucket: {BUCKET}")
    if REGION == "us-east-1":
        s3.create_bucket(Bucket=BUCKET)
    else:
        s3.create_bucket(
            Bucket=BUCKET,
            CreateBucketConfiguration={"LocationConstraint": REGION},
        )
    s3.put_bucket_versioning(
        Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"}
    )
    s3.put_bucket_notification_configuration(
        Bucket=BUCKET,
        NotificationConfiguration={"EventBridgeConfiguration": {}},
    )
    # Block Public Access and SSE-S3 encryption are on by default for new buckets.


def report_folder(filename: str) -> str:
    """Map a file name to its report folder. Check WGIII before WGII before WGI."""
    name = filename.upper()
    for tag, folder in (("WGIII", "wg3"), ("WGII", "wg2"), ("WGI", "wg1"), ("SYR", "syr")):
        if tag in name:
            return folder
    return "other"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def already_uploaded(key: str, digest: str) -> bool:
    try:
        head = s3.head_object(Bucket=BUCKET, Key=key)
        return head.get("Metadata", {}).get("sha256") == digest
    except ClientError:
        return False


class Progress:
    def __init__(self, path: Path):
        self.name, self.total, self.done = path.name, path.stat().st_size, 0

    def __call__(self, n: int) -> None:
        self.done += n
        pct = self.done * 100 / self.total
        sys.stdout.write(f"\r  {self.name}: {pct:5.1f}%")
        sys.stdout.flush()


def main() -> None:
    pdfs = sorted(DATA_DIR.glob("*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found in {DATA_DIR}")

    ensure_bucket()
    config = TransferConfig(multipart_chunksize=16 * 1024 * 1024, max_concurrency=8)

    for pdf in pdfs:
        key = f"{RAW_PREFIX}/{report_folder(pdf.name)}/{pdf.name}"
        digest = sha256(pdf)
        if already_uploaded(key, digest):
            print(f"Skip (unchanged): s3://{BUCKET}/{key}")
            continue

        print(f"Uploading -> s3://{BUCKET}/{key}")
        s3.upload_file(
            str(pdf),
            BUCKET,
            key,
            ExtraArgs={
                "ContentType": "application/pdf",
                "Metadata": {"sha256": digest, "source": "ipcc.ch"},
            },
            Config=config,
            Callback=Progress(pdf),
        )
        print()

    print("\nDone. Objects under raw/:")
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix="raw/"):
        for obj in page.get("Contents", []):
            print(f"  {obj['Size'] / 1e6:8.1f} MB  {obj['Key']}")


if __name__ == "__main__":
    main()
import hashlib
import os

import boto3
import psycopg
from botocore.config import Config
from psycopg.rows import dict_row


def connect(*, autocommit=False):
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "db"),
        dbname=os.environ.get("POSTGRES_DB", "search_quality"),
        user="search_quality",
        password=os.environ["POSTGRES_PASSWORD"],
        row_factory=dict_row,
        autocommit=autocommit,
    )


def s3_client():
    return boto3.client(
        "s3",
        endpoint_url="https://storage.yandexcloud.net",
        region_name="ru-central1",
        config=Config(
            signature_version="s3v4",
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def save_media(client, body, *, directory="history", extension="png", content_type="image/png", checksum=None):
    checksum = checksum or hashlib.sha256(body).hexdigest()
    bucket = os.environ["S3_BUCKET"]
    key = f"performer-search/{directory}/{checksum}.{extension}"
    client.put_object(
        Bucket=bucket, Key=key, Body=body, ContentType=content_type,
        Metadata={"sha256": checksum},
    )
    saved = client.head_object(Bucket=bucket, Key=key)
    metadata = {name.casefold(): value for name, value in saved["Metadata"].items()}
    if saved["ContentLength"] != len(body) or metadata.get("sha256") != checksum:
        raise ValueError(f"S3 verification failed for {key}")
    return bucket, key, checksum, len(body)


def inventory(connection):
    return connection.execute(
        """
        SELECT
            (SELECT count(*) FROM scenarios) AS scenarios,
            (SELECT count(*) FROM crawl_batches WHERE source = 'archive') AS history_batches,
            (SELECT count(*) FROM crawl_batches WHERE source = 'parser') AS parser_batches,
            (SELECT count(*) FROM search_runs WHERE ingest_digest IS NOT NULL) AS parser_captures,
            (SELECT count(*) FROM search_results WHERE legacy_row_id IS NULL AND snapshot_id IS NOT NULL)
                AS parser_cards,
            (SELECT count(*) FROM search_results WHERE legacy_row_id IS NOT NULL AND url IS NOT NULL)
                AS history_cards,
            (SELECT count(*) FROM search_results WHERE legacy_row_id IS NOT NULL AND url IS NULL)
                AS unfilled_history_rows,
            (SELECT count(*) FROM search_runs) AS search_runs,
            (SELECT count(*) FROM raw_documents WHERE kind = 'html') AS html_documents,
            (SELECT count(*) FROM raw_documents WHERE kind = 'parser_json') AS parser_json_documents,
            (SELECT count(*) FROM media_assets WHERE status = 'ready') AS s3_assets,
            (SELECT count(*) FROM media_assets WHERE status = 'pending') AS pending_assets
        """
    ).fetchone()

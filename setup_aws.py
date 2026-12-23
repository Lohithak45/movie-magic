from __future__ import annotations

import logging
import sys
from typing import Any, Dict, List

import boto3
from botocore.exceptions import ClientError

from config import Config

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def table_definitions() -> List[Dict[str, Any]]:
    return [
        {
            "TableName": Config.USERS_TABLE,
            "AttributeDefinitions": [
                {"AttributeName": "email", "AttributeType": "S"},
            ],
            "KeySchema": [
                {"AttributeName": "email", "KeyType": "HASH"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.MOVIES_TABLE,
            "AttributeDefinitions": [
                {"AttributeName": "movie_id", "AttributeType": "S"},
            ],
            "KeySchema": [
                {"AttributeName": "movie_id", "KeyType": "HASH"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.SHOWS_TABLE,
            "AttributeDefinitions": [
                {"AttributeName": "show_id", "AttributeType": "S"},
                {"AttributeName": "movie_id", "AttributeType": "S"},
                {"AttributeName": "show_datetime", "AttributeType": "S"},
            ],
            "KeySchema": [
                {"AttributeName": "show_id", "KeyType": "HASH"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "movie_id-index",
                    "KeySchema": [
                        {"AttributeName": "movie_id", "KeyType": "HASH"},
                        {"AttributeName": "show_datetime", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.BOOKINGS_TABLE,
            "AttributeDefinitions": [
                {"AttributeName": "booking_id", "AttributeType": "S"},
                {"AttributeName": "user_email", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            "KeySchema": [
                {"AttributeName": "booking_id", "KeyType": "HASH"},
            ],
            "GlobalSecondaryIndexes": [
                {
                    "IndexName": "user_email-index",
                    "KeySchema": [
                        {"AttributeName": "user_email", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": Config.SEATS_TABLE,
            "AttributeDefinitions": [
                {"AttributeName": "show_id", "AttributeType": "S"},
                {"AttributeName": "seat_id", "AttributeType": "S"},
            ],
            "KeySchema": [
                {"AttributeName": "show_id", "KeyType": "HASH"},
                {"AttributeName": "seat_id", "KeyType": "RANGE"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
    ]


def ensure_tables(dynamodb_client: Any) -> None:
    waiter = dynamodb_client.get_waiter("table_exists")
    for definition in table_definitions():
        name = definition["TableName"]
        try:
            dynamodb_client.describe_table(TableName=name)
            logger.info("DynamoDB table already exists: %s", name)
            continue
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
                raise

        logger.info("Creating DynamoDB table: %s", name)
        dynamodb_client.create_table(**definition)
        waiter.wait(TableName=name)
        logger.info("Table active: %s", name)


def ensure_sns_topic(sns_client: Any, topic_name: str = "movie-magic-bookings") -> str:
    response = sns_client.create_topic(
        Name=topic_name,
        Attributes={"DisplayName": "MovieMagic"},
    )
    topic_arn = response["TopicArn"]
    logger.info("SNS topic ready: %s", topic_arn)
    return topic_arn


def main() -> int:
    region = Config.AWS_REGION
    topic_name = "movie-magic-bookings"
    if Config.SNS_TOPIC_ARN:
        topic_name = Config.SNS_TOPIC_ARN.split(":")[-1] or topic_name

    # No hardcoded AWS keys: uses IAM role / configured AWS CLI profile.
    dynamodb_client = boto3.client("dynamodb", region_name=region)
    sns_client = boto3.client("sns", region_name=region)

    ensure_tables(dynamodb_client)
    topic_arn = ensure_sns_topic(sns_client, topic_name=topic_name)

    print(f"AWS_REGION={region}")
    print(f"SNS_TOPIC_ARN={topic_arn}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

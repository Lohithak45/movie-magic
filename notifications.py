from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

import boto3
from botocore.exceptions import ClientError

from config import Config

logger = logging.getLogger(__name__)


class NotificationService:
    """Amazon SNS email notification service with per-user filter policies."""

    def __init__(
        self,
        region_name: str = Config.AWS_REGION,
        topic_arn: str = Config.SNS_TOPIC_ARN,
        sns_client: Any = None,
    ):
        self.region_name = region_name
        self.topic_arn = (topic_arn or "").strip()
        # No hardcoded credentials: boto3 uses the EC2 IAM role / default credential chain.
        self._client = sns_client or boto3.client("sns", region_name=region_name)

    @property
    def configured(self) -> bool:
        return bool(self.topic_arn)

    @staticmethod
    def build_filter_policy(email: str) -> str:
        normalized = email.strip().lower()
        return json.dumps({"user_email": [normalized]})

    def _find_subscription(self, email: str) -> Optional[Dict[str, str]]:
        normalized = email.strip().lower()
        if not self.configured:
            return None
        paginator = self._client.get_paginator("list_subscriptions_by_topic")
        for page in paginator.paginate(TopicArn=self.topic_arn):
            for sub in page.get("Subscriptions", []):
                if (
                    sub.get("Protocol") == "email"
                    and (sub.get("Endpoint") or "").strip().lower() == normalized
                ):
                    return sub
        return None

    def get_subscription_status(self, email: str) -> Dict[str, Any]:
        """Return {'status': 'confirmed'|'pending'|'unsubscribed'|'not_configured'|'error', 'subscription_arn': str}."""
        normalized = email.strip().lower()
        if not self.configured:
            return {
                "status": "not_configured",
                "subscription_arn": "",
                "message": "SNS_TOPIC_ARN is not configured.",
            }
        try:
            sub = self._find_subscription(normalized)
            if not sub:
                return {
                    "status": "unsubscribed",
                    "subscription_arn": "",
                    "message": "No email subscription found for this address.",
                }
            arn = sub.get("SubscriptionArn", "")
            if not arn or arn == "PendingConfirmation" or "pending confirmation" in arn.lower():
                return {
                    "status": "pending",
                    "subscription_arn": "pending",
                    "message": "Confirmation email sent. Please confirm via the link in your inbox.",
                }
            # Ensure filter policy is always restricted to this user's own email.
            self._ensure_filter_policy(arn, normalized)
            return {
                "status": "confirmed",
                "subscription_arn": arn,
                "message": "Email notifications are confirmed and active.",
            }
        except ClientError as exc:
            logger.exception("Failed to check SNS subscription status for %s", normalized)
            return {
                "status": "error",
                "subscription_arn": "",
                "message": exc.response.get("Error", {}).get("Message", "Unable to check notification status."),
            }

    def _ensure_filter_policy(self, subscription_arn: str, email: str) -> None:
        desired_policy = self.build_filter_policy(email)
        try:
            attrs = self._client.get_subscription_attributes(SubscriptionArn=subscription_arn).get(
                "Attributes", {}
            )
            current_raw = attrs.get("FilterPolicy")
            if current_raw:
                try:
                    current = json.loads(current_raw)
                except json.JSONDecodeError:
                    current = None
                if current == {"user_email": [email]}:
                    return
            self._client.set_subscription_attributes(
                SubscriptionArn=subscription_arn,
                AttributeName="FilterPolicy",
                AttributeValue=desired_policy,
            )
        except ClientError:
            logger.warning("Could not verify/update filter policy for %s", subscription_arn)

    def subscribe_user(self, email: str) -> Dict[str, Any]:
        """Subscribe the user's email to the SNS topic with a strict user_email FilterPolicy."""
        normalized = email.strip().lower()
        if not self.configured:
            logger.warning("SNS_TOPIC_ARN not set; skipping subscription for %s", normalized)
            return {
                "status": "not_configured",
                "subscription_arn": "",
                "message": "Email notifications are not configured yet.",
            }
        try:
            existing = self.get_subscription_status(normalized)
            if existing["status"] == "confirmed":
                return existing

            response = self._client.subscribe(
                TopicArn=self.topic_arn,
                Protocol="email",
                Endpoint=normalized,
                Attributes={"FilterPolicy": self.build_filter_policy(normalized)},
            )
            arn = response.get("SubscriptionArn", "")
            if arn and arn != "PendingConfirmation" and "pending confirmation" not in arn.lower():
                self._ensure_filter_policy(arn, normalized)
                return {
                    "status": "confirmed",
                    "subscription_arn": arn,
                    "message": "Email notifications are confirmed and active.",
                }
            return {
                "status": "pending",
                "subscription_arn": "pending",
                "message": "Confirmation email sent. Click the link in your inbox to receive booking emails.",
            }
        except ClientError as exc:
            logger.exception("Failed to subscribe %s to SNS topic", normalized)
            return {
                "status": "error",
                "subscription_arn": "",
                "message": exc.response.get("Error", {}).get("Message", "Unable to subscribe email."),
            }

    def send_booking_confirmation(self, booking: Dict[str, Any]) -> Dict[str, Any]:
        """Publish booking confirmation to SNS with user_email attribute so only the owner receives it."""
        user_email = booking["user_email"].strip().lower()
        if not self.configured:
            return {"sent": False, "status": "not_configured", "message": "SNS_TOPIC_ARN is not configured."}

        sub_status = self.get_subscription_status(user_email)
        if sub_status["status"] == "unsubscribed":
            sub_status = self.subscribe_user(user_email)
        if sub_status["status"] != "confirmed":
            return {
                "sent": False,
                "status": sub_status["status"],
                "message": sub_status["message"],
            }

        seats_display = ", ".join(booking["seats"])
        subject = f"Movie Magic Booking Confirmed - {booking['booking_id']}"
        body = (
            f"Hi {booking.get('user_name', 'Movie Fan')},\n\n"
            f"Your booking on Movie Magic is confirmed!\n\n"
            f"Booking ID: {booking['booking_id']}\n"
            f"Movie: {booking['movie_title']}\n"
            f"City: {booking['city']}\n"
            f"Theater: {booking['theater']} ({booking['screen']})\n"
            f"Showtime: {booking['show_datetime'].replace('T', ' ')}\n"
            f"Seats: {seats_display}\n"
            f"Tickets: {booking['seat_count']} x ${float(booking['price_per_seat']):.2f}\n"
            f"Total Paid: ${float(booking['total_amount']):.2f}\n"
            f"Status: {booking['status']}\n\n"
            f"Enjoy the show!\n"
            f"Movie Magic"
        )
        return self._publish(
            user_email=user_email,
            event_type="BOOKING_CONFIRMED",
            subject=subject[:100],
            message=body,
        )

    def send_booking_cancellation(self, booking: Dict[str, Any]) -> Dict[str, Any]:
        """Publish booking cancellation notice to SNS scoped strictly to the booking owner."""
        user_email = booking["user_email"].strip().lower()
        if not self.configured:
            return {"sent": False, "status": "not_configured", "message": "SNS_TOPIC_ARN is not configured."}

        sub_status = self.get_subscription_status(user_email)
        if sub_status["status"] != "confirmed":
            return {
                "sent": False,
                "status": sub_status["status"],
                "message": sub_status["message"],
            }

        seats_display = ", ".join(booking["seats"])
        subject = f"Movie Magic Booking Cancelled - {booking['booking_id']}"
        body = (
            f"Hi {booking.get('user_name', 'Movie Fan')},\n\n"
            f"Your Movie Magic booking has been cancelled.\n\n"
            f"Booking ID: {booking['booking_id']}\n"
            f"Movie: {booking['movie_title']}\n"
            f"Theater: {booking['theater']} ({booking['screen']})\n"
            f"Showtime: {booking['show_datetime'].replace('T', ' ')}\n"
            f"Released Seats: {seats_display}\n"
            f"Refundable Amount: ${float(booking['total_amount']):.2f}\n"
            f"Status: CANCELLED\n\n"
            f"Movie Magic"
        )
        return self._publish(
            user_email=user_email,
            event_type="BOOKING_CANCELLED",
            subject=subject[:100],
            message=body,
        )

    def _publish(self, user_email: str, event_type: str, subject: str, message: str) -> Dict[str, Any]:
        try:
            response = self._client.publish(
                TopicArn=self.topic_arn,
                Subject=subject,
                Message=message,
                MessageAttributes={
                    "user_email": {"DataType": "String", "StringValue": user_email},
                    "event_type": {"DataType": "String", "StringValue": event_type},
                },
            )
            return {
                "sent": True,
                "status": "sent",
                "message_id": response.get("MessageId", ""),
                "message": "Confirmation email sent.",
            }
        except ClientError as exc:
            logger.exception("Failed to publish SNS message for %s", user_email)
            return {
                "sent": False,
                "status": "error",
                "message": exc.response.get("Error", {}).get("Message", "Unable to send email notification."),
            }

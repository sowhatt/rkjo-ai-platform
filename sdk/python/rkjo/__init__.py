"""Python client for the RKJO public API.

    from rkjo import Rkjo

    rkjo = Rkjo()  # reads RKJO_API_KEY and RKJO_BASE_URL
    answer = rkjo.ask("Quels sont nos délais de livraison ?")
    print(answer.answer, [s.document_id for s in answer.sources])
"""

from rkjo.client import Answer, App, ApiKey, Document, Rkjo, Run, Source, Webhook
from rkjo.errors import (
    ApprovalRequired,
    AuthenticationError,
    NotFound,
    PermissionDenied,
    RateLimited,
    RkjoError,
    RunFailed,
    ServiceUnavailable,
)
from rkjo.webhooks import InvalidSignature, verify_webhook

__version__ = "1.0.0"
__all__ = [
    "Answer", "App", "ApiKey", "ApprovalRequired", "AuthenticationError", "Document", "InvalidSignature",
    "NotFound", "PermissionDenied", "RateLimited", "Rkjo", "RkjoError", "Run", "RunFailed",
    "ServiceUnavailable", "Source", "Webhook", "verify_webhook",
]

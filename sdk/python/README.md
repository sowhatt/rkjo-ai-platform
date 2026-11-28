# rkjo (Python)

Client for the RKJO public API (`/v1`). Requires Python 3.10+ and `httpx`.

```bash
pip install ./sdk/python
export RKJO_API_KEY=rk_...  RKJO_BASE_URL=https://rkjo.example
```

```python
from rkjo import Rkjo, ApprovalRequired, verify_webhook

rkjo = Rkjo()
answer = rkjo.ask("Quels sont nos délais ?")
print(answer.answer, [s.document_id for s in answer.sources])

rkjo.chat([{"role": "user", "content": "Bonjour"}])
doc = rkjo.upload_document("contrat.pdf", metadata={"type": "contrat"})
for d in rkjo.iter_documents():
    print(d.document_id, d.filename)

run = rkjo.run_workflow("onboarding", {"student_id": "s-1"})       # returns at once
run = rkjo.wait_for_run(run.id, timeout=600)                        # or wait=True above

hook = rkjo.create_webhook("https://my.app/hooks/rkjo", ["workflow.run.completed"])
# store hook.secret, then in your web handler:
event = verify_webhook(hook.secret, raw_body, request_headers)
```

Errors are typed: `AuthenticationError` (401), `PermissionDenied` (403),
`NotFound` (404), `ApprovalRequired` (409, with `approval_id`), `RateLimited`
(429), `ServiceUnavailable` (503), all subclasses of `RkjoError`. GET requests
are retried on 429/502/503/504.

Admin helpers (admin key): `create_app`, `list_apps`, `create_key`,
`revoke_key`, `put_workflow`.

# @rkjo/sdk (TypeScript)

Client for the RKJO public API (`/v1`). No dependencies: uses `fetch`,
`FormData` and Web Crypto (Node 18+, Deno, Bun, edge runtimes).
Keep application keys on the server side.

```bash
cd sdk/typescript && npm run build   # or: npm install /path/to/sdk/typescript
```

```ts
import { Rkjo, RkjoError, verifyWebhook } from "@rkjo/sdk";

const rkjo = new Rkjo({ apiKey: process.env.RKJO_API_KEY!, baseUrl: process.env.RKJO_BASE_URL });
const { answer, sources } = await rkjo.ask("Quels sont nos délais ?");
await rkjo.uploadDocument(new Blob([pdfBytes]), { filename: "contrat.pdf", metadata: { type: "contrat" } });
const run = await rkjo.runWorkflow("onboarding", { student_id: "s-1" }, { wait: true });

// Webhook handler (raw body!)
const event = await verifyWebhook(process.env.RKJO_WEBHOOK_SECRET!, rawBody, request.headers);
```

Errors are `RkjoError` with `status` and `detail`; `error.approval` is set when
an agent waits for a human approval (409). Admin helpers live under
`rkjo.admin` (`createApp`, `createKey`, `revokeKey`, `putWorkflow`, ...).

Tests: `npm test`.

# Redwood Clearance frontend (Next.js 16, App Router, Tailwind 4)

```bash
cd frontend
npm install
npm run dev                       # http://localhost:3000, talks to the FastAPI backend on :8000
```

- Other API address: set `NEXT_PUBLIC_API_URL` (see `.env.example`).
- No backend yet? `NEXT_PUBLIC_MOCK=1 npm run dev` (PowerShell: `$env:NEXT_PUBLIC_MOCK="1"; npm run dev`) serves
  fixture data shaped like `docs/05_api_spec.md`, including a streamed `/ask`. Demo password in mock mode: `redwood-demo`.
- Checks: `npm run lint`, `npm run build`, `npm run check` (SSE parser self-test).

Where things live: `src/lib/api.ts` (every endpoint + token), `src/lib/askStream.ts` (`/ask` stream + `useAskStream`),
`src/lib/exampleQuestions.ts` (chat chips per persona), `src/components/` (top bar, trace rows, answer card, Mermaid),
`src/app/<page>/page.tsx` (one folder per page).

// Self-check for src/lib/sse.ts (the SSE parser). Run: npm run check   (Node 22 strips the TypeScript types itself)
import assert from "node:assert/strict";
import { splitFrames, parseFrame } from "../src/lib/sse.ts";

// two frames with Windows line endings, and a third that has only half arrived
const chunk1 = 'event: stage\r\ndata: {"stage": "filter", "ms": 1}\r\n\r\nevent: done\r';
const chunk2 = "\ndata: {}\r\n\r\nevent: ans";

let buffer = chunk1;
let out = splitFrames(buffer);
assert.equal(out.frames.length, 1);
assert.deepEqual(parseFrame(out.frames[0]), { event: "stage", data: { stage: "filter", ms: 1 } });

// the \r at the end of chunk1 and the \n at the start of chunk2 must join into one line break
buffer = out.rest + chunk2;
out = splitFrames(buffer);
assert.equal(out.frames.length, 1);
assert.deepEqual(parseFrame(out.frames[0]), { event: "done", data: {} });
assert.equal(out.rest, "event: ans");

// multi-line data and comment frames
assert.deepEqual(parseFrame('event: answer\ndata: {"a":\ndata: 1}'), { event: "answer", data: { a: 1 } });
assert.equal(parseFrame(": keep-alive"), null);

console.log("sse parser: all checks passed");

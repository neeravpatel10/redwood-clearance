// SSE frame parser for the POST /ask stream (no imports, so scripts/check-sse.mjs can run it with plain Node).
//
// A server-sent-events stream is text. Each event is a "frame" of lines, and frames are separated by a blank line:
//
//   event: stage
//   data: {"stage": "dense", "ms": 180, "data": {"count": 30}}
//
//   event: done
//   data: {}
//
// EXAMPLE: splitFrames("event: done\ndata: {}\n\nevent: st") -> { frames: ["event: done\ndata: {}"], rest: "event: st" }

export type SseMessage = { event: string; data: unknown };

/** Cut every complete frame off the front of the buffer; return them plus the unfinished rest. */
export function splitFrames(buffer: string): { frames: string[]; rest: string } {
  // ⚠️ Python servers (sse-starlette) end lines with \r\n. Normalise first, or "\n\n" is never found.
  let rest = buffer.replace(/\r\n/g, "\n");
  const frames: string[] = [];
  let end = rest.indexOf("\n\n");
  while (end !== -1) {
    frames.push(rest.slice(0, end));
    rest = rest.slice(end + 2);
    end = rest.indexOf("\n\n");
  }
  return { frames, rest };
}

/** Turn one frame into {event, data}. Returns null for frames without data (e.g. ": keep-alive" comments). */
export function parseFrame(frame: string): SseMessage | null {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) {
      event = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      // one optional space after the colon belongs to the protocol, not the data
      dataLines.push(line.slice(5).replace(/^ /, ""));
    }
  }
  if (dataLines.length === 0) {
    return null;
  }
  // ⚠️ a JSON payload may be split over several data: lines; they join with "\n"
  return { event, data: JSON.parse(dataLines.join("\n")) };
}

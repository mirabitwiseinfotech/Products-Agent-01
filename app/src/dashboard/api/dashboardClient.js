// Talks to the Python backend only. Live data arrives over Server-Sent Events (no page refresh).

export async function openSnapshotStream({ backendUrl, token, range, signal, onSnapshot, onProblem, onOpen }) {
  const res = await fetch(`${backendUrl}/api/dashboard/stream?range=${range}`, {
    headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
    signal,
  });
  if (!res.ok) throw new Error(`Backend returned ${res.status}`);
  onOpen?.();

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      const event = /^event: (.+)$/m.exec(block)?.[1];
      const data = /^data: (.+)$/m.exec(block)?.[1];
      if (!data) continue;
      if (event === "snapshot") onSnapshot(JSON.parse(data));
      else if (event === "problem") onProblem?.(JSON.parse(data).message);
    }
  }
}

export async function downloadReport({ backendUrl, token, range }) {
  const res = await fetch(`${backendUrl}/api/dashboard/export.csv?range=${range}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error(`Export failed (${res.status})`);
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = "growth-report.csv";
  a.click();
  URL.revokeObjectURL(url);
}

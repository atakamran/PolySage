// Cron runner: periodically hits the scan endpoint so the bot trades on a schedule.
// Usage: npm run bot   (the Next.js server must be running — npm start / npm run dev)
import cron from "node-cron";

const URL = process.env.BOT_URL || "http://localhost:3000/api/scan";
const SCHEDULE = process.env.BOT_CRON || "*/15 * * * *";

async function scan() {
  const ts = new Date().toLocaleTimeString();
  try {
    const res = await fetch(URL, { method: "POST" });
    const data = await res.json();
    if (data.error) {
      console.error(`[${ts}] scan error: ${data.error}`);
      return;
    }
    console.log(
      `[${ts}] scanned ${data.marketsScanned} markets · executed ${data.executed} trade(s)`
    );
    for (const s of data.signals || []) {
      if (s.status === "executed") console.log(`         ↳ ${s.side} ${s.question} — ${s.detail}`);
    }
  } catch (err) {
    console.error(`[${ts}] could not reach ${URL} — is the dashboard running? (${err.message})`);
  }
}

console.log(`PolySage bot started. Schedule "${SCHEDULE}" → POST ${URL}`);
console.log("Running an initial scan now…");
scan();
cron.schedule(SCHEDULE, scan);

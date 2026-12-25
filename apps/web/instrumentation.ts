// Next.js calls this one time, when the server starts.
export async function register() {
  if (process.env.NEXT_RUNTIME === 'nodejs') {
    const { start } = await import('./lib/core/start');
    await start();
  }
}

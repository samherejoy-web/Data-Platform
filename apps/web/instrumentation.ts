// Next.js calls this one time, when the server starts.
export async function register() {
  if (process.env.NEXT_RUNTIME === 'nodejs') {
    const { installPathGuard } = await import('./lib/core/path-guard');
    installPathGuard();
  }
}
